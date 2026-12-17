# -*- coding: utf-8 -*-
"""长测事件回溯：从落盘的 weaknet.log 导出全量时间线。

GUI 只看最近 60 条，`/api/status` 的 events 也是窗口；日志文件才是全量。
本工具只读日志、按会话分段并过滤，不修改引擎状态，也不联网。
"""
import argparse
from collections import Counter
import json
import re
import sys
from xml.sax.saxutils import escape

LINE_RE = re.compile(r"^(\d{2}:\d{2}:\d{2})\s+\[([^\]]+)\]\s+(.*)$")
SESSION_RE = re.compile(r"测试会话\s*#(\d+)\s*开始")

# 甘特图配色：固定调色板，按事件类型循环取，保证同类型同色。
_GANTT_COLORS = ("#4C78A8", "#F58518", "#54A24B", "#E45756", "#72B7B2",
                 "#B279A2", "#FF9DA6", "#9D755D", "#BAB0AC")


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


def _seconds(stamp):
    """HH:MM:SS → 秒；非法时间返回 None。"""
    m = re.match(r"^(\d{2}):(\d{2}):(\d{2})$", stamp or "")
    if not m:
        return None
    h, mi, s = (int(x) for x in m.groups())
    if mi > 59 or s > 59:
        return None
    return h * 3600 + mi * 60 + s


def render_gantt(events, width=1000):
    """把事件时间线渲染成 SVG 甘特图（纯标准库，不依赖绘图包）。

    每条事件是时间轴上的一个标记；按类型分泳道，同一时刻的多条事件用不同
    纵向偏移错开，避免叠成一个点看不清。样式内联，浏览器 / 报告直接可看。
    时间统一按当天的秒数定位（长测跨零点时会回绕，属已知边界）。
    """
    timed = [(e, _seconds(e["time"])) for e in events]
    timed = [(e, s) for e, s in timed if s is not None]
    n = len(timed)
    lanes = sorted(Counter(e["type"] for e, _ in timed))
    left, right = 150, width - 40
    top = 46
    lane_h = 30
    height = top + len(lanes) * lane_h + 46
    if not n:
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="80" '
                'viewBox="0 0 %d 80"><text x="20" y="40" font-family="sans-serif" '
                'font-size="14">（无事件）</text></svg>' % (width, width))

    secs = [s for _, s in timed]
    lo, hi = min(secs), max(secs)
    span = hi - lo or 1
    color = {t: _GANTT_COLORS[i % len(_GANTT_COLORS)]
             for i, t in enumerate(lanes)}
    lane_index = {t: i for i, t in enumerate(lanes)}
    # 同一泳道同一秒的序号，用来错开标记
    seen = Counter()

    def x_of(s):
        return left + (s - lo) * (right - left) / span

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="sans-serif">' % (width, height, width, height)]
    parts.append('<rect width="100%%" height="100%%" fill="#fff"/>')
    parts.append('<text x="20" y="28" font-size="16" fill="#222">弱网事件时间线</text>')
    # 时间刻度：首、中、尾三个
    for frac, anchor in ((0, "start"), (0.5, "middle"), (1, "end")):
        s = lo + span * frac
        x = left + (right - left) * frac
        t = "%02d:%02d:%02d" % (s // 3600, (s % 3600) // 60, s % 60)
        parts.append('<text x="%.1f" y="%d" font-size="11" fill="#666" '
                     'text-anchor="%s">%s</text>' % (x, top - 10, anchor, t))
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#eee" '
                     'stroke-width="1"/>' % (x, top, x, top + len(lanes) * lane_h))
    for t, i in lane_index.items():
        y = top + i * lane_h + lane_h / 2
        parts.append('<text x="%d" y="%.1f" font-size="12" fill="#333">%s</text>'
                     % (10, y + 4, escape(t)))
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#f0f0f0" '
                     'stroke-width="1"/>' % (left, y, width - 40, y))
    for e, s in timed:
        key = (e["type"], s)
        off = seen[key]
        seen[key] += 1
        y = top + lane_index[e["type"]] * lane_h + 8 + (off % 3) * 6
        x = x_of(s)
        title = escape("[%s] %s" % (e["time"], e["msg"][:80]))
        parts.append('<circle cx="%.1f" cy="%.1f" r="5" fill="%s">'
                     '<title>%s</title></circle>' % (x, y, color[e["type"]], title))
    parts.append('<text x="20" y="%d" font-size="11" fill="#888">共 %d 条事件 / %d 类'
                 '</text>' % (height - 12, n, len(lanes)))
    parts.append('</svg>')
    return "\n".join(parts)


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
    ap.add_argument("--gantt", action="store_true", help="渲染成 SVG 甘特图（可 --out 写文件）")
    ap.add_argument("--summary", action="store_true", help="只输出统计摘要")
    ap.add_argument("--out", help="输出文件；不写则打印到 stdout")
    args = ap.parse_args(argv)
    try:
        with open(args.log, "r", encoding="utf-8", errors="replace") as f:
            events = parse_log(f)
        events = filter_events(events, set(args.type or []), args.session,
                               args.since, args.grep, args.limit)
        if args.summary:
            text = json.dumps(summary(events), ensure_ascii=False, indent=2)
        elif args.gantt:
            text = render_gantt(events)
        else:
            text = render(events, args.json)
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
