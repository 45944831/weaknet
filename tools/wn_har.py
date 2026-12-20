# -*- coding: utf-8 -*-
"""HAR 导入：逐请求瀑布视图 + 可喂给断言验收的业务指标。

WeakNet 自身只知道「代理转发了多少字节、注入了什么故障」，不知道 App 的
首屏/请求耗时；这些数字由浏览器或 App 的 HAR 提供。本工具只读 HAR，
输出开发可读的瀑布文本与 `weaknet_check --measure` 可直接使用的指标 JSON。

URL 默认脱敏（复用 report_gen 的 IPv4/IPv6 掩码），避免把访问画像贴进报告。
"""
import argparse
import json
import math
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import report_gen as RG  # noqa: E402


class HarError(Exception):
    pass


def _num(v, default=0.0):
    if isinstance(v, bool):
        return default
    try:
        n = float(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return n if math.isfinite(n) else default


def parse_har(path, redact=True):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise HarError("读取 HAR 失败：%s" % e)
    log_obj = data.get("log") if isinstance(data, dict) else None
    entries = log_obj.get("entries") if isinstance(log_obj, dict) else None
    if not isinstance(entries, list) or not entries:
        raise HarError("HAR 里没有 entries")
    out = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        # HAR 是对端/第三方工具产出的外部文件：request/response/timings 都可能是
        # 字符串或数组。直接 .get 会 AttributeError 崩掉整个导入，按空对象处理。
        req = e.get("request") if isinstance(e.get("request"), dict) else {}
        resp = e.get("response") if isinstance(e.get("response"), dict) else {}
        timings = e.get("timings") if isinstance(e.get("timings"), dict) else {}
        url = str(req.get("url") or "")
        out.append({
            "started": str(e.get("startedDateTime") or ""),
            "url": RG.redact_text(url) if redact else url,
            "method": str(req.get("method") or ""),
            "status": int(_num(resp.get("status"), 0)),
            "total_ms": _num(e.get("time")),
            "dns_ms": _num(timings.get("dns")),
            "connect_ms": _num(timings.get("connect")),
            "send_ms": _num(timings.get("send")),
            "wait_ms": _num(timings.get("wait")),
            "receive_ms": _num(timings.get("receive")),
        })
    if not out:
        raise HarError("HAR 的 entries 里没有可解析的请求")
    return out


def _quantile(values, q):
    ordered = sorted(values)
    n = len(ordered)
    if q == 0.5 and n % 2 == 0:            # 偶数样本的中位数取中间两数均值
        return (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0
    i = max(0, min(n - 1, int(n * q)))
    return ordered[i]


def metrics(entries):
    totals = [e["total_ms"] for e in entries]
    waits = [e["wait_ms"] for e in entries]
    return {
        "har_requests": len(entries),
        "har_first_byte_ms": round(_quantile(waits, 0.5), 2),
        "har_total_p50_ms": round(_quantile(totals, 0.5), 2),
        "har_total_p95_ms": round(_quantile(totals, 0.95), 2),
        "har_error_rate": round(sum(1 for e in entries if e["status"] >= 400) / float(len(entries)), 6),
        "har_error_rate_pct": round(100.0 * sum(1 for e in entries if e["status"] >= 400)
                                    / float(len(entries)), 2),
        "har_max_total_ms": round(max(totals), 2),
    }


def waterfall(entries, width=48):
    starts = []
    for e in entries:
        try:
            starts.append(datetime.fromisoformat(e["started"].replace("Z", "+00:00")).timestamp())
        except (ValueError, OSError, OverflowError):
            starts.append(None)
    base = min((s for s in starts if s is not None), default=0.0)
    span = max([(s - base) + e["total_ms"] / 1000.0
                for s, e in zip(starts, entries) if s is not None] or [1.0])
    span = max(span, 0.001)
    lines = ["逐请求瀑布（横轴 %.2fs，宽 %d 格）" % (span, width)]
    for s, e in zip(starts, entries):
        off = 0.0 if s is None else s - base
        dur = e["total_ms"] / 1000.0
        left = int(width * off / span)
        size = max(1, int(width * dur / span))
        bar = " " * left + "#" * min(size, width - left)
        lines.append("  %-6s %3d  %-48s %8.1fms  %s"
                     % (e["method"][:6], e["status"], bar, e["total_ms"], e["url"][:60]))
    return "\n".join(lines)


def report(entries):
    m = metrics(entries)
    lines = [
        "# 请求侧诊断（HAR）",
        "",
        "请求数 **%(har_requests)d**，首字节中位数 **%(har_first_byte_ms).2f ms**，"
        "总耗时 P50 **%(har_total_p50_ms).2f ms** / P95 **%(har_total_p95_ms).2f ms**，"
        "HTTP 错误率 **%(har_error_rate_pct).2f%%**。" % m,
        "",
        "> 这些是**请求侧**数字，与 WeakNet 报告的「故障注入次数」不是同一口径："
        "前者是 App/浏览器观察到的结果，后者是引擎施加的损伤。两者一起看才能定位问题。",
        "",
        waterfall(entries),
    ]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="HAR 导入：瀑布报告 + 验收指标")
    ap.add_argument("mode", choices=("report", "metrics"))
    ap.add_argument("--har", required=True)
    ap.add_argument("--out", help="不写则打印到 stdout")
    ap.add_argument("--no-redact", action="store_true")
    args = ap.parse_args(argv)
    try:
        entries = parse_har(args.har, redact=not args.no_redact)
        text = (report(entries) if args.mode == "report"
                else json.dumps(metrics(entries), ensure_ascii=False, indent=2))
    except HarError as e:
        print("HAR 错误：" + str(e), file=sys.stderr)
        return 2
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写入 " + args.out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
