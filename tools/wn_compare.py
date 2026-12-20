# -*- coding: utf-8 -*-
"""跨会话对比：两份状态快照（可附外部测量）→ A/B 差异表 + 可断言指标。

对比不是「看谁的字节多」：同一场景不同时长的流量天然不同。这里同时给
绝对增量与相对变化，并把 delta_* 写成可喂给 `weaknet_check --measure` 的
JSON，让「回归幅度」也能进 CI 判定。

只读文件、不联网、不修改任何引擎状态。
"""
import argparse
import json
import math
import sys

KEYS = ("session.total", "session.up", "session.down", "session.elapsed",
        "session.participants", "stats.total", "limit_on")
FAULTS = ("disconnect", "dns", "timeout", "reject", "flap")


class CompareError(Exception):
    pass


def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, UnicodeDecodeError) as e:
        raise CompareError("读取 %s 失败：%s" % (path, e))
    if not isinstance(data, dict):
        raise CompareError("%s 不是 JSON 对象" % path)
    return data


def _dig(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) else None


def normalize(snapshot, measures=None):
    if measures is not None and not isinstance(measures, dict):
        raise CompareError("外部测量必须是 JSON 对象")
    out = {}
    for key in KEYS:
        val = _num(_dig(snapshot, key))
        if val is not None:
            out[key] = val
    faults = _dig(snapshot, "session.faults")
    if isinstance(faults, dict):
        for k in FAULTS:
            out["faults." + k] = _num(faults.get(k)) or 0.0
    for k, v in (measures or {}).items():
        n = _num(v)
        if n is not None:
            out[k] = n
    return out


def compare(a, b):
    keys = sorted(set(a) | set(b))
    rows = []
    for k in keys:
        av, bv = a.get(k), b.get(k)
        if av is None or bv is None:
            rows.append({"key": k, "a": av, "b": bv, "delta": None, "pct": None})
            continue
        delta = bv - av
        pct = (delta / av * 100.0) if av else (0.0 if delta == 0 else None)
        rows.append({"key": k, "a": av, "b": bv, "delta": delta, "pct": pct})
    return rows


def measure_delta(rows):
    out = {}
    for r in rows:
        if r["delta"] is None:
            continue
        out["delta_" + r["key"]] = round(r["delta"], 4)
        if r["pct"] is not None:
            out["pct_" + r["key"]] = round(r["pct"], 4)
    return out


def markdown(rows, label_a="A", label_b="B"):
    lines = ["| 指标 | %s | %s | 增量 | 变化 |" % (label_a, label_b),
             "|---|---:|---:|---:|---:|"]
    for r in rows:
        pct = "—" if r["pct"] is None else "%+.1f%%" % r["pct"]
        delta = "—" if r["delta"] is None else "%+.2f" % r["delta"]
        lines.append("| %s | %s | %s | %s | %s |"
                     % (r["key"], _fmt(r["a"]), _fmt(r["b"]), delta, pct))
    return "\n".join(lines)


def _fmt(v):
    return "—" if v is None else ("%.2f" % v)


def main(argv=None):
    ap = argparse.ArgumentParser(description="两份弱网会话快照的 A/B 对比")
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--measure-a")
    ap.add_argument("--measure-b")
    ap.add_argument("--label-a", default="A")
    ap.add_argument("--label-b", default="B")
    ap.add_argument("--out", help="Markdown 输出文件；不写则打印")
    ap.add_argument("--emit-measures", help="把 delta_*/pct_* 写成可给 weaknet_check 的 JSON")
    args = ap.parse_args(argv)
    try:
        a = normalize(_load(args.a), _load(args.measure_a) if args.measure_a else None)
        b = normalize(_load(args.b), _load(args.measure_b) if args.measure_b else None)
        rows = compare(a, b)
        text = markdown(rows, args.label_a, args.label_b)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text + "\n")
        else:
            print(text)
        if args.emit_measures:
            with open(args.emit_measures, "w", encoding="utf-8") as f:
                json.dump(measure_delta(rows), f, ensure_ascii=False, indent=2)
    except (OSError, CompareError) as e:
        print("对比错误：" + str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
