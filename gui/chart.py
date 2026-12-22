# -*- coding: utf-8 -*-
"""实时速率曲线的纯逻辑 + Tk 视图（可选面板，默认不打开）。

为什么拆两层
------------
`refresh()` 是 500ms 一轮的常驻路径。采样、缩放、坐标映射这些计算如果写在
Canvas 回调里，只能靠起窗口才能测；这里把「算什么」放进纯函数、`ChartMixin`
只负责「怎么画」，纯函数可用假数据单测（tests/test_unit_chart.py），窗口
建不建都不影响主界面的布局与刷新开销。

容量固定（CAP 点）：环形缓冲写满后丢弃最旧样本，不会随时间无限增长。窗口
没打开时 refresh() 仍然采样——这样点开就能看到最近 30 秒，而不是空白。

数据真值：速率来自 `weaknet_gui.refresh()` 里已有的 `self._rate`（字节/秒），
与顶栏「下行/上行」两格同源，不另起一套采集口径。
"""
import math
import tkinter as tk

from gui.text import fmt_rate
from gui.theme import (BG, CARD, LINE, MUTED, ACCENT, OK, FONT, center_popup)

CAP = 60                 # 60 点 × 0.5s = 最近 30 秒
HEADROOM = 1.2           # 上界留 20% 余量，曲线不贴顶


class Series:
    """定容环形缓冲：只留最近 cap 个 (down, up) 采样点。"""

    def __init__(self, cap=CAP):
        self.cap = max(2, int(cap))
        self._items = []

    def push(self, down, up):
        self._items.append((down, up))
        if len(self._items) > self.cap:
            del self._items[:len(self._items) - self.cap]

    def clear(self):
        self._items = []

    def __len__(self):
        return len(self._items)

    def values(self):
        return list(self._items)


def nice_ceil(v):
    """上界取到 1/2/5×10^n，刻度好看；v<=0 时给 1 避免除零。"""
    if v <= 0:
        return 1.0
    exp = math.floor(math.log10(v))
    base = 10.0 ** exp
    for m in (1, 2, 5, 10):
        if v <= m * base:
            return float(m * base)
    return 10.0 * base


def scale_of(samples):
    """Y 轴上界：峰值 × 余量后向上取整。空样本返回 1。"""
    if not samples:
        return 1.0
    peak = max(max(d, u) for d, u in samples)
    return nice_ceil(peak * HEADROOM)


def points_of(samples, width, height, y_max, pad=6):
    """样本 → Canvas 像素坐标。返回 (down_pts, up_pts)，每点是 (x, y)。

    样本横向铺满可用宽度；不足 2 点时无法成线，返回两条空列表。
    纵轴 0 在底、y_max 在顶，超出上界的值夹在顶端（图例会显示真实峰值）。
    """
    if len(samples) < 2 or width <= 2 * pad or height <= 2 * pad or y_max <= 0:
        return [], []
    span_x = width - 2 * pad
    span_y = height - 2 * pad
    last = len(samples) - 1
    y_max = float(y_max)

    def project(idx):
        pts = []
        for i, (down, up) in enumerate(samples):
            x = pad + span_x * i / last
            v = down if idx == 0 else up
            y = pad + span_y * (1.0 - min(v, y_max) / y_max)
            pts.append((x, y))
        return pts

    return project(0), project(1)


def legend(samples, y_max):
    """曲线窗标题行：当前采样数、纵轴上限、最新上下行速率。"""
    if not samples:
        return "实时速率曲线：等待采样…"
    down, up = samples[-1]
    return "最近 %d 点（约 %d 秒） · 上限 %s · 下行 %s · 上行 %s" % (
        len(samples), len(samples) // 2, fmt_rate(y_max),
        fmt_rate(down), fmt_rate(up))


def _flat(points):
    return [c for pt in points for c in pt]


class ChartMixin:
    """实时曲线二级窗。供 App 多继承，不单独实例化。"""

    def chart_sample(self, rate):
        """每次 refresh 采一个点；窗口没开也采，点开即见最近 30 秒。"""
        s = getattr(self, "_chart_series", None)
        if s is None:
            s = self._chart_series = Series()
        s.push(rate[0], rate[1])

    def open_chart(self):
        win = getattr(self, "_chart_win", None)
        if win is not None:
            try:
                win.deiconify()
                win.lift()
                return
            except Exception:
                self._chart_win = None
        win = tk.Toplevel(self.root)
        win.title("实时速率曲线")
        win.configure(bg=BG)
        self._chart_win = win
        try:
            win.transient(self.root)
        except Exception:
            pass
        self.lab_chart = tk.Label(win, text="", font=FONT, bg=BG, fg=MUTED,
                                  wraplength=620, justify="left")
        self.lab_chart.pack(fill="x", padx=12, pady=(10, 4))
        canvas = tk.Canvas(win, width=640, height=220, bg=CARD,
                           highlightbackground=LINE, highlightthickness=1)
        canvas.pack(fill="both", expand=True, padx=12, pady=4)
        self._chart_canvas = canvas
        tk.Label(win, text="蓝：下行　绿：上行　（与顶栏同源；仅代理链路的字节计数）",
                 font=FONT, bg=BG, fg=MUTED).pack(fill="x", padx=12, pady=(0, 10))
        try:
            win.protocol("WM_DELETE_WINDOW", self.close_chart)
        except Exception:
            pass
        center_popup(win, self.root)
        self.chart_draw()

    def close_chart(self):
        win = getattr(self, "_chart_win", None)
        if win is None:
            return
        try:
            win.destroy()
        except Exception:
            pass
        self._chart_win = None
        self._chart_canvas = None

    def chart_draw(self):
        """重画曲线。窗口关着时是空操作，不增加 refresh 开销。"""
        canvas = getattr(self, "_chart_canvas", None)
        if canvas is None:
            return
        s = getattr(self, "_chart_series", None)
        samples = s.values() if s is not None else []
        y_max = scale_of(samples)
        try:
            w = max(2, canvas.winfo_width())
            h = max(2, canvas.winfo_height())
        except Exception:
            w, h = 640, 220
        canvas.delete("all")
        # 三条水平网格：0 / 半程 / 上限，带刻度文字
        for frac in (0.0, 0.5, 1.0):
            y = 6 + (h - 12) * (1.0 - frac)
            canvas.create_line(0, y, w, y, fill=LINE, tags="grid")
            canvas.create_text(4, y, text=fmt_rate(y_max * frac), anchor="nw",
                               fill=MUTED, tags="grid")
        down_pts, up_pts = points_of(samples, w, h, y_max)
        if down_pts:
            canvas.create_line(_flat(down_pts), fill=ACCENT, width=2, tags="curve")
            canvas.create_line(_flat(up_pts), fill=OK, width=2, tags="curve")
        self._set(self.lab_chart, text=legend(samples, y_max))
