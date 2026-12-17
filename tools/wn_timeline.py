# -*- coding: utf-8 -*-
"""长测事件回溯：从落盘的 weaknet.log 导出全量时间线。

GUI 只看最近 60 条，`/api/status` 的 events 也是窗口；日志文件才是全量。
本工具只读日志、按会话分段并过滤，不修改引擎状态，也不联网。
"""
import argparse
import json
import re
import sys

LINE_RE = re.compile(r"^(\d{2}:\d{2}:\d{2})\s+\[([^\]]+)\]\s+(.*)$")
SESSION_RE = re.compile(r"测试会话\s*#(\d+)\s*开始")


class TimelineError(Exception):
    pass


def parse_log(lines):
    out = []
    session = None
    for raw in lines:
        text = raw.rstrip("\r\n")
        m = LINE_RE.match(text)
        if not m:
            continue
        stamp, etype, msg = m.groups()
        sm = SESSION_RE.search(msg)
        if sm:
            session = int(sm.group(1))
        out.append({"time": stamp, "type": etype, "msg": msg, "session": session})
    return out


def filter_events(events, types=None, session=None, since=None, grep=None, limit=None):
    result = []
    for e in events:
        if types and e["type"] not in types:
            continue
        if session is not None and e["session"] != session:
            continue
        if since and e["time"] < since:
            continue
        if grep and grep not in e["msg"]:
            continue
        result.append(e)
    if limit:
        result = result[-limit:]
    return result


def render(events, as_json=False):
    if as_json:
        return json.dumps(events, ensure_ascii=False, indent=2)
    return "\n".join("%s [#%s] [%s] %s"
                     % (e["time"], e["session"] if e["session"] is not None else "-",
                        e["type"], e["msg"]) for e in events)


def summary(events):
    counts = {}
    for e in events:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    sessions = sorted(set(e["session"] for e in events if e["session"] is not None))
    return {"events": len(events), "types": counts, "sessions": sessions,
            "first": events[0]["time"] if events else None,
            "last": events[-1]["time"] if events else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description="从 weaknet.log 导出全量事件时间线")
    ap.add_argument("--log", default="weaknet.log")
    ap.add_argument("--type", action="append", help="只保留该类型，可重复")
    ap.add_argument("--session", type=int)
    ap.add_argument("--since", help="起始时间 HH:MM:SS（含）")
    ap.add_argument("--grep", help="消息包含该子串")
    ap.add_argument("--limit", type=int, help="只保留末尾 N 条")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--summary", action="store_true", help="只输出统计摘要")
    ap.add_argument("--out", help="输出文件；不写则打印到 stdout")
    args = ap.parse_args(argv)
    try:
        with open(args.log, "r", encoding="utf-8", errors="replace") as f:
            events = parse_log(f)
        events = filter_events(events, set(args.type or []), args.session,
                               args.since, args.grep, args.limit)
        text = (json.dumps(summary(events), ensure_ascii=False, indent=2)
                if args.summary else render(events, args.json))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print("时间线已写入 " + args.out)
        else:
            print(text)
    except OSError as e:
        print("时间线错误：" + str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
