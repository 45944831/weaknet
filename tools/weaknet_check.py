# -*- coding: utf-8 -*-
"""弱网测试断言式验收：把状态快照 + 外部测量转成明确的 PASS/FAIL。

设计边界
--------
* 只做判定，不开启/停止弱网，不改产品状态，也不碰注册表。被测流程仍由
  GUI、控制 API 或 CI 脚本驱动；本工具在测完后读快照给结论。
* 指标有两类来源：`snapshot.*` 来自 WeakNet 的 `/api/status`（或导出的状态
  JSON），`--measure` 里的键来自被测 App / 自动化脚本（例如 Playwright 测出的
  首屏时间）。引擎本身没有「首屏耗时」，不能凭连接数猜。
* 不引入鉴权：只有显式传 `--url` 时才访问该地址，默认完全离线读文件。

输出格式：默认人类可读文本；`--json` 结构化 JSON；`--junit` JUnit XML（CI 直接
消费，一条断言一个 testcase，失败为 <failure>）。三者退出码一致。

退出码：0 全部通过；1 至少一条失败；2 输入/配置错误（缺指标、坏规则、读不到
快照——这类不是「测试失败」，不能被 CI 当成 PASS）。

用法示例
--------
    py -3 tools/weaknet_check.py --url http://127.0.0.1:8899/api/status \
        --assert 'session.total>=1' --assert 'data_valid==1'

    py -3 tools/weaknet_check.py --snapshot status.json --measure app.json \
        --assert 'first_paint_ms<=3000' --assert 'session.faults.reject<=1' --json

规则文件是 `[{"metric": "...", "op": "<=", "value": 3000, "label": "首屏"}]`，
也可包成 `{"asserts": [...]}`。
"""
import argparse
import json
import math
import re
import sys
import urllib.request
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

RULE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_.]*)\s*(<=|>=|==|!=|<|>)\s*"
    r"(-?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$")
OPS = {
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}
FAULT_TYPES = ("disconnect", "dns", "timeout", "reject", "flap")
DERIVED = ("data_valid", "fault_rate", "limit_on")
# 尚未开始测试时 /api/status 的 session 是 null；这些数值指标按 0 处理，
# 让 CI 得到明确的 FAIL 而不是「输入错误」。未知的子键仍然报错。
SESSION_NUMERIC = ("total", "active", "up", "down", "bypass", "elapsed",
                   "participants", "seq", "faults", "metrics")


class CheckError(Exception):
    """输入或配置问题：退出码 2，不能混同于断言失败。"""


def _number(value, path):
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise CheckError("指标 %s 不是有限数值：%r" % (path, value))
        return value
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        raise CheckError("指标 %s 不是数值：%r" % (path, value))
    if not math.isfinite(n):
        raise CheckError("指标 %s 不是有限数值：%r" % (path, value))
    return n


def _dig(obj, path, default=None):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def resolve_metric(name, snapshot, measures):
    """按外部测量 → 派生指标 → 快照的优先级取值，缺失一律报配置错误。"""
    if name in measures:
        return _number(measures[name], name)
    nested = _dig(measures, name)
    if nested is not None:
        return _number(nested, name)

    session = snapshot.get("session") or {}
    if not isinstance(session, dict):
        session = {}
    if name == "limit_on":
        return 1 if snapshot.get("limit_on") else 0
    if name == "data_valid":
        # 与 report_gen._interp_validity 的有效口径对齐：本次有接管连接，
        # 且确实开了弱网或注入过故障。只有历史连接不算本次样本。
        total = _number(session.get("total", 0), "session.total")
        faults = session.get("faults")
        if not isinstance(faults, dict):
            faults = {}
        injected = any(_number(faults.get(k, 0), "faults." + k) for k in FAULT_TYPES)
        weaknet = bool(snapshot.get("limit_on")) or injected or bool(session.get("scenes"))
        return 1 if total > 0 and weaknet else 0
    if name == "fault_rate":
        # 注意：这是引擎注入的故障次数 / 本次连接数，不是 App 的业务错误率。
        total = _number(session.get("total", 0), "session.total")
        faults = session.get("faults")
        if not isinstance(faults, dict):
            faults = {}
        n = sum(_number(faults.get(k, 0), "faults." + k) for k in FAULT_TYPES)
        return n / float(max(1, total))

    found = _dig(snapshot, name)
    if found is None:
        parts = name.split(".")
        if (len(parts) >= 2 and parts[0] == "session"
                and parts[1] in SESSION_NUMERIC):
            return 0
        raise CheckError("指标 %s 不在快照/测量里（派生指标仅 %s）"
                         % (name, ", ".join(DERIVED)))
    return _number(found, name)


def parse_rule(text):
    m = RULE_RE.match(text)
    if not m:
        raise CheckError("规则格式错误：%s（应如 'session.total>=1'）" % text)
    metric, op, value = m.groups()
    value = float(value)
    if not math.isfinite(value):
        raise CheckError("规则数值不是有限数：%s" % text)
    return {"metric": metric, "op": op, "value": value, "label": metric}


def load_rules(path, inline):
    rules = []
    if path:
        data = load_json(path, "规则文件")
        if isinstance(data, dict):
            data = data.get("asserts")
        if not isinstance(data, list):
            raise CheckError("规则文件必须是数组或含 asserts 数组的对象：%s" % path)
        for i, item in enumerate(data):
            if not isinstance(item, dict):
                raise CheckError("规则文件第 %d 项不是对象" % (i + 1))
            metric, op, value = item.get("metric"), item.get("op"), item.get("value")
            if not isinstance(metric, str) or op not in OPS:
                raise CheckError("规则文件第 %d 项 metric/op 非法" % (i + 1))
            try:
                value = _number(value, "rule[%d].value" % (i + 1))
            except CheckError:
                raise
            rules.append({"metric": metric, "op": op, "value": value,
                          "label": item.get("label") or metric})
    for text in inline or []:
        rules.append(parse_rule(text))
    if not rules:
        raise CheckError("至少给一条 --assert 或 --rules")
    return rules


def load_json(path, label):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise CheckError("读取%s %s 失败：%s" % (label, path, e))
    return data


def fetch_snapshot(url, timeout):
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise CheckError("读取快照 %s 失败：%s" % (url, e))
    if not isinstance(data, dict):
        raise CheckError("快照不是 JSON 对象：%s" % url)
    return data


def evaluate(snapshot, measures, rules):
    out = []
    for rule in rules:
        name = rule["metric"]
        actual = resolve_metric(name, snapshot, measures)
        ok = bool(OPS[rule["op"]](actual, rule["value"]))
        out.append({"metric": name, "op": rule["op"], "expected": rule["value"],
                    "actual": actual, "ok": ok, "label": rule.get("label") or name})
    return out


def provenance(snapshot, source):
    session = snapshot.get("session") or {}
    return {
        "source": source,
        "snapshot_id": snapshot.get("snapshot_id"),
        "captured_at": snapshot.get("captured_at"),
        "session_seq": session.get("seq") if isinstance(session, dict) else None,
        "spec_hash": snapshot.get("spec_hash"),
        "version": snapshot.get("version"),
        "build": snapshot.get("build"),
    }


def render_junit(results, meta):
    """JUnit XML（CI 通用格式）：一条断言一个 testcase，失败带 message。

    不引入第三方库；所有外部值（label / 指标名 / source）都经 XML 转义，
    避免快照里的文本破坏 XML 结构。suite 名固定，便于 CI 按名字过滤。
    """
    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    attrs = 'tests="%d" failures="%d" errors="0" skipped="0"' % (
        len(results), failed)
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<testsuites>',
             '<testsuite name="weaknet.acceptance" %s>' % attrs]
    for r in results:
        case = ('<testcase name=%s classname="weaknet.acceptance">'
                % quoteattr(str(r.get("label") or r["metric"])))
        if r["ok"]:
            parts.append(case + "</testcase>")
        else:
            msg = "%s %s %s（实际 %s）" % (
                r["metric"], r["op"], r["expected"], r["actual"])
            parts.append(case + '<failure message=' + quoteattr(msg)
                         + ' type="assertion">' + escape(msg)
                         + "</failure></testcase>")
    parts.append("</testsuite>")
    parts.append("</testsuites>")
    return "\n".join(parts)


def render(results, meta, as_json, as_junit=False):
    passed = sum(1 for r in results if r["ok"])
    summary = {"result": "PASS" if passed == len(results) else "FAIL",
               "passed": passed, "total": len(results), "source": meta,
               "checks": results}
    if as_junit:
        return render_junit(results, meta)
    if as_json:
        return json.dumps(summary, ensure_ascii=False, indent=2)
    stamp = meta.get("captured_at")
    try:
        stamp = datetime.fromtimestamp(float(stamp)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        stamp = str(stamp)
    lines = ["弱网验收：%s %d/%d（来源 %s，快照 #%s，%s，会话 #%s，规格 %s）"
             % (summary["result"], passed, len(results), meta.get("source"),
                meta.get("snapshot_id"), stamp, meta.get("session_seq"),
                meta.get("spec_hash"))]
    for r in results:
        lines.append("  %s  %s %s %s（实际 %s）"
                     % ("PASS" if r["ok"] else "FAIL", r["label"], r["op"],
                        r["expected"], r["actual"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="弱网测试断言式验收（PASS/FAIL + CI 退出码）")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--snapshot", help="状态快照 JSON 文件（GUI 导出或 /api/status 落盘）")
    src.add_argument("--url", help="实时控制接口地址，如 http://127.0.0.1:8899/api/status")
    ap.add_argument("--measure", help="外部测量 JSON 文件（被测 App / CI 喂的首屏时间等）")
    ap.add_argument("--rules", help="规则 JSON 文件")
    ap.add_argument("--assert", dest="asserts", action="append", default=[],
                    help="规则字符串，可重复，如 'session.total>=1'")
    fmt = ap.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="输出结构化 JSON 而非文本")
    fmt.add_argument("--junit", action="store_true",
                     help="输出 JUnit XML（CI 通用格式；失败为 <failure>，退出码不变）")
    ap.add_argument("--timeout", type=float, default=5.0, help="--url 读取超时秒数")
    args = ap.parse_args(argv)

    try:
        if args.snapshot:
            snapshot = load_json(args.snapshot, "快照")
            source = args.snapshot
        else:
            snapshot = fetch_snapshot(args.url, args.timeout)
            source = args.url
        if not isinstance(snapshot, dict):
            raise CheckError("快照必须是 JSON 对象")
        measures = load_json(args.measure, "测量文件") if args.measure else {}
        if not isinstance(measures, dict):
            raise CheckError("测量文件必须是 JSON 对象：%s" % args.measure)
        rules = load_rules(args.rules, args.asserts)
        results = evaluate(snapshot, measures, rules)
        meta = provenance(snapshot, source)
    except CheckError as e:
        print("输入错误：" + str(e), file=sys.stderr)
        return 2

    print(render(results, meta, args.json, as_junit=args.junit))
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
