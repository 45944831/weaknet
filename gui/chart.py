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
from tkinter import filedialog, messagebox

from gui.text import fmt_rate
from gui.theme import (BG, CARD, LINE, MUTED, ACCENT, OK, BTN2, TEXT, FONT, center_popup)

CAP = 60                 # 60 点 × 0.5s = 最近 30 秒
HEADROOM = 1.2           # 上界留 20% 余量，曲线不贴顶
_UNSET = object()        # 首次采样只记基线，不把既有状态当成刚发生的事件


class Series:
    """定容环形缓冲：只留最近 cap 个 (down, up) 采样点，并随样本保留事件标记。"""

    def __init__(self, cap=CAP):
        self.cap = max(2, int(cap))
        self._items = []
        self.serial = 0              # 累计样本序号（单调递增，缓冲裁剪后仍可定位标记）
        self.base_serial = 0         # 当前最旧样本的序号
        self.marks = []              # [(serial, kind, text)]：kind = step | trigger

    def push(self, down, up, marks=None):
        if marks:
            for kind, text in marks:
                self.marks.append((self.serial, str(kind), str(text)))
        self._items.append((down, up))
        self.serial += 1
        if len(self._items) > self.cap:
            del self._items[:len(self._items) - self.cap]
        self.base_serial = self.serial - len(self._items)
        self.marks = [m for m in self.marks if m[0] >= self.base_serial]

    def clear(self):
        self._items = []
        self.serial = 0
        self.base_serial = 0
        self.marks = []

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


def overlay_plan(marks, base_serial, count, width, pad=6):
    """把事件标记映射到曲线坐标：step 形成交替色带，trigger 形成竖线。

    纯函数，Canvas 与 SVG 共用同一套坐标，避免窗口里与导出图对不上。
    """
    span_x = width - 2 * pad
    if count <= 0 or span_x <= 0:
        return {"bands": [], "markers": []}
    last = max(1, count - 1)

    def x_of(idx):
        return pad + span_x * idx / last

    steps = sorted(m[0] - base_serial for m in (marks or []) if m[1] == "step")
    steps = [i for i in steps if 0 <= i < count]
    edges = [0] + steps + [count - 1]
    bands = []
    for i in range(len(edges) - 1):
        x0, x1 = x_of(edges[i]), x_of(edges[i + 1])
        if x1 > x0:
            bands.append((x0, x1, i % 2,
                          next((m[2] for m in (marks or [])
                                if m[1] == "step" and m[0] - base_serial == edges[i + 1]), "")))
    markers = [(x_of(m[0] - base_serial), m[1], m[2])
               for m in (marks or [])
               if m[1] != "step" and 0 <= m[0] - base_serial < count]
    return {"bands": bands, "markers": markers}


def _svg_escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_svg(samples, width=640, height=220, pad=6, marks=None, base_serial=0):
    """把当前采样渲染成自包含 SVG（无第三方依赖，可离线归档/贴进报告）。

    复用 points_of / scale_of 与 Canvas 完全同一套坐标映射，图例显示真实峰值；
    坐标与颜色（下行 ACCENT、上行 OK）与窗口曲线一致，不另起一套口径。
    marks 非空时叠加组合分段色带与闭环触发竖线。
    """
    y_max = scale_of(samples)
    down_pts, up_pts = points_of(samples, width, height, y_max, pad=pad)
    plan = overlay_plan(marks, base_serial, len(samples), width, pad=pad)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
           'width="%d" height="%d">' % (width, height, width, height),
           '<rect width="100%%" height="100%%" fill="%s"/>' % CARD]
    for x0, x1, alt, label in plan["bands"]:
        fill = ACCENT if alt else OK
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" '
                   'fill="%s" fill-opacity="0.10"/>'
                   % (x0, pad, x1 - x0, height - 2 * pad, fill))
        if label and x1 - x0 > 34:
            out.append('<text x="%.1f" y="%d" font-size="9" fill="%s">%s</text>'
                       % (x0 + 3, pad + 10, MUTED, _svg_escape(label)))
    for frac in (0.0, 0.5, 1.0):
        y = pad + (height - 2 * pad) * (1.0 - frac)
        out.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s"/>'
                   % (pad, y, width - pad, y, LINE))
        out.append('<text x="4" y="%.1f" font-size="10" fill="%s">%s</text>'
                   % (y + 10, MUTED, _svg_escape(fmt_rate(y_max * frac))))
    if down_pts:
        for pts, color in ((down_pts, ACCENT), (up_pts, OK)):
            d = "M " + " L ".join("%.1f %.1f" % (x, y) for x, y in pts)
            out.append('<path d="%s" fill="none" stroke="%s" stroke-width="2"/>'
                       % (d, color))
    for x, _kind, label in plan["markers"]:
        out.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="%s" '
                   'stroke-width="1" stroke-dasharray="3 2"/>'
                   % (x, pad, x, height - pad, ACCENT))
        out.append('<text x="%.1f" y="%d" font-size="9" fill="%s">%s</text>'
                   % (x + 2, pad + 22, ACCENT, _svg_escape(label)))
    out.append('<text x="%d" y="%d" font-size="11" fill="%s">%s</text>'
               % (pad, height - 2, MUTED, _svg_escape(legend(samples, y_max))))
    out.append("</svg>")
    return "\n".join(out)


class ChartMixin:
    """实时曲线二级窗。供 App 多继承，不单独实例化。"""

    def chart_sample(self, rate):
        """每次 refresh 采一个点；窗口没开也采，点开即见最近 30 秒。

        同时观察组合换段与闭环触发次数，给样本打标记供色带/竖线复用。
        """
        import weaknet as W
        s = getattr(self, "_chart_series", None)
        if s is None:
            s = self._chart_series = Series()
        marks = []
        g = getattr(W, "G", None)
        if g is not None:
            step = (getattr(g, "combo_id", None), getattr(g, "combo_step", -1))
            last_step = getattr(self, "_chart_last_step", _UNSET)
            self._chart_last_step = step
            if last_step is not _UNSET and step[0] and step != last_step:
                marks.append(("step", "段%d" % (max(0, step[1]) + 1)))
            trigs = getattr(g, "closed_loop_events", ())
            seen = getattr(self, "_chart_seen_triggers", _UNSET)
            self._chart_seen_triggers = len(trigs)
            if seen is not _UNSET and len(trigs) > seen:
                marks.append(("trigger", "⚡ 闭环触发"))
        s.push(rate[0], rate[1], marks=marks)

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
        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=12, pady=(0, 4))
        tk.Button(bar, text="导出 SVG", font=FONT, bg=BTN2, fg=TEXT,
                  relief="flat", padx=10, pady=3, cursor="hand2",
                  command=self.export_chart_svg).pack(side="left")
        tk.Label(win, text="蓝：下行　绿：上行　色带：组合分段　竖线：闭环触发（与顶栏同源）",
                 font=FONT, bg=BG, fg=MUTED).pack(fill="x", padx=12, pady=(0, 10))
        try:
            win.protocol("WM_DELETE_WINDOW", self.close_chart)
        except Exception:
            pass
        center_popup(win, self.root)
        self.chart_draw()

    def export_chart_svg(self):
        """把当前曲线存成 SVG，供离线归档 / 贴进报告。"""
        s = getattr(self, "_chart_series", None)
        samples = s.values() if s is not None else []
        if len(samples) < 2:
            messagebox.showinfo("导出曲线", "采样不足 2 点，等曲线画出来再导出。")
            return
        path = filedialog.asksaveasfilename(
            title="导出实时曲线 SVG", defaultextension=".svg",
            initialfile="weaknet_rate.svg",
            filetypes=[("SVG 矢量图", "*.svg"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(render_svg(samples, marks=s.marks, base_serial=s.base_serial))
        except OSError as e:
            messagebox.showerror("导出曲线", "保存失败：\n%s" % e)
            return
        try:
            import weaknet as W
            W.log_event("export", "已导出实时曲线：" + path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1])
        except Exception:
            pass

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
        plan = overlay_plan(s.marks, s.base_serial, len(samples), w, pad=6) if s is not None \
            else {"bands": [], "markers": []}
        for x0, x1, alt, label in plan["bands"]:
            canvas.create_rectangle(x0, 6, x1, h - 6, fill=ACCENT if alt else OK,
                                    outline="", tags="band")
            if label and x1 - x0 > 34:
                canvas.create_text(x0 + 3, 16, text=label, anchor="nw",
                                   fill=MUTED, tags="band")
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
        for x, _kind, label in plan["markers"]:
            canvas.create_line(x, 6, x, h - 6, fill=ACCENT, dash=(3, 2), tags="marker")
            canvas.create_text(x + 2, 28, text=label, anchor="nw",
                               fill=ACCENT, tags="marker")
        tip = legend(samples, y_max)
        if plan["bands"] or plan["markers"]:
            tip += " · 色带=组合分段 · 竖线=闭环触发"
        self._set(self.lab_chart, text=tip)
