# -*- coding: utf-8 -*-
"""把 wn_trace 录制的轨迹画成独立 SVG 曲线（吞吐 / 故障），零第三方依赖。

曲线读的是「本次会话增量」的差分，不是累计值——累计值只会单调上升，
看不出限速档位切换后吞吐的变化。生成的是可直接在浏览器打开的 SVG 文件，
不嵌入 JS、不联网、不引入任何鉴权。
"""
import argparse
import json
import sys
from xml.sax.saxutils import escape

W, H = 900, 360
PAD = 46
COLORS = ("#2563eb", "#dc2626", "#059669", "#d97706")


class PlotError(Exception):
    pass


def _num(v, label):
    """坏轨迹里的非数字要变成可读的 PlotError，而不是在 main 外面抛 AttributeError。"""
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        raise PlotError("%s 必须是数字" % label) from None


def rate_series(samples, key):
    """字节增量 → kbps；首样本无差分，从 0 起。"""
    pts = []
    prev_t = prev_v = None
    for s in samples:
        if not isinstance(s, dict):
            raise PlotError("samples 的元素必须是对象")
        t = _num(s.get("at_ms"), "at_ms") / 1000.0
        v = _num(s.get(key), key)
        if prev_t is None:
            pts.append((t, 0.0))
        else:
            dt = max(0.001, t - prev_t)
            pts.append((t, max(0, v - prev_v) * 8.0 / 1000.0 / dt))
        prev_t, prev_v = t, v
    return pts


def fault_series(samples):
    out = []
    for s in samples:
        if not isinstance(s, dict):
            raise PlotError("samples 的元素必须是对象")
        f = s.get("faults") or {}
        if not isinstance(f, dict):
            raise PlotError("faults 必须是 {类型: 次数} 对象")
        total = sum(_num(v, "faults 次数") for v in f.values())
        out.append((_num(s.get("at_ms"), "at_ms") / 1000.0, total))
    return out


def _path(pts, xmax, ymax):
    if not pts:
        return ""
    parts = []
    for i, (t, v) in enumerate(pts):
        x = PAD + (W - 2 * PAD) * (t / xmax if xmax else 0)
        y = H - PAD - (H - 2 * PAD) * (v / ymax if ymax else 0)
        parts.append(("M" if i == 0 else "L") + "%.1f,%.1f" % (x, y))
    return " ".join(parts)


def svg(trace, title="弱网轨迹曲线"):
    samples = trace.get("samples") if isinstance(trace, dict) else None
    if not isinstance(samples, list) or not samples:
        raise PlotError("轨迹里没有 samples")
    series = [("下行 kbps", rate_series(samples, "down"), COLORS[0]),
              ("上行 kbps", rate_series(samples, "up"), COLORS[1]),
              ("故障次数", fault_series(samples), COLORS[2])]
    xmax = max(1.0, max((t for _, pts, _ in series for t, _ in pts), default=1.0))
    ymax = max(1.0, max((v for _, pts, _ in series for _, v in pts), default=1.0)) * 1.1
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d">'
             % (W, H, W, H),
             '<rect width="100%" height="100%" fill="#ffffff"/>',
             '<text x="%d" y="24" font-size="16" fill="#111827">%s</text>'
             % (PAD, escape(str(title)))]
    for i in range(5):
        y = PAD + (H - 2 * PAD) * i / 4.0
        val = ymax * (1 - i / 4.0)
        lines.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e5e7eb"/>'
                     % (PAD, y, W - PAD, y))
        lines.append('<text x="6" y="%.1f" font-size="11" fill="#6b7280">%.0f</text>'
                     % (y + 4, val))
    for i, (name, pts, color) in enumerate(series):
        lines.append('<path d="%s" fill="none" stroke="%s" stroke-width="2"/>'
                     % (_path(pts, xmax, ymax), color))
        lines.append('<rect x="%d" y="%d" width="12" height="12" fill="%s"/>'
                     % (PAD + i * 130, H - 20, color))
        lines.append('<text x="%d" y="%d" font-size="12" fill="#374151">%s</text>'
                     % (PAD + i * 130 + 17, H - 10, name))
    lines.append('<text x="%d" y="%d" font-size="11" fill="#6b7280">0s</text>' % (PAD, H - PAD + 16))
    lines.append('<text x="%d" y="%d" font-size="11" fill="#6b7280">%.0fs</text>'
                 % (W - PAD - 32, H - PAD + 16, xmax))
    lines.append("</svg>")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="轨迹 → 吞吐/故障 SVG 曲线")
    ap.add_argument("--trace", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="弱网轨迹曲线")
    args = ap.parse_args(argv)
    try:
        with open(args.trace, "r", encoding="utf-8") as f:
            trace = json.load(f)
        text = svg(trace, args.title)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    except (OSError, ValueError, PlotError) as e:
        print("绘图错误：" + str(e), file=sys.stderr)
        return 2
    print("曲线已写入 " + args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
