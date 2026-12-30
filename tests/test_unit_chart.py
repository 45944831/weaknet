# -*- coding: utf-8 -*-
"""实时速率曲线的纯逻辑：环形缓冲、纵轴缩放、坐标映射、图例、采样流转。

真值：速率来自 weaknet_gui.refresh 的 self._rate（字节/秒），与顶栏同源；
这里用构造数据驱动纯函数，不碰真实 Tk 窗口（窗口构建由布局探针覆盖）。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))
import chart as C  # noqa: E402

pytestmark = pytest.mark.unit


def test_series_is_bounded_and_drops_oldest():
    s = C.Series(cap=3)
    for i in range(5):
        s.push(i, i * 2)
    assert len(s) == 3
    assert s.values() == [(2, 4), (3, 6), (4, 8)]


def test_series_clear():
    s = C.Series()
    s.push(1, 2)
    s.clear()
    assert len(s) == 0 and s.values() == []


@pytest.mark.parametrize("v, want", [
    (0, 1.0), (-5, 1.0), (1, 1.0), (3, 5.0), (10, 10.0),
    (101, 200.0), (5120, 10000.0),
])
def test_nice_ceil(v, want):
    assert C.nice_ceil(v) == want


def test_scale_of_empty_and_peak_with_headroom():
    assert C.scale_of([]) == 1.0
    # 峰值 1000 × 1.2 = 1200 → 向上取整到 2000
    assert C.scale_of([(1000, 400), (500, 1000)]) == 2000.0


def test_points_of_maps_full_range():
    pts_d, pts_u = C.points_of([(0, 100), (50, 50), (100, 0)],
                               width=100, height=50, y_max=100)
    assert len(pts_d) == 3 and len(pts_u) == 3
    # 下行：0 在底(y 高)、100 在顶(y 低)；上行反过来
    assert pts_d[0][1] > pts_d[-1][1]
    assert pts_u[0][1] < pts_u[-1][1]
    # 横向从左到右
    assert pts_d[0][0] < pts_d[1][0] < pts_d[2][0]


def test_points_of_too_few_or_degenerate_returns_empty():
    assert C.points_of([], 100, 50, 100) == ([], [])
    assert C.points_of([(1, 1)], 100, 50, 100) == ([], [])
    assert C.points_of([(1, 1), (2, 2)], 4, 50, 100) == ([], [])  # width<=2*pad


def test_points_of_clamps_over_scale():
    pts_d, _ = C.points_of([(5000, 0), (1, 1)], 100, 50, y_max=100)
    assert pts_d[0][1] >= 6  # 顶端 pad，不越出画布


def test_legend_empty_and_with_samples():
    assert "等待采样" in C.legend([], 1)
    text = C.legend([(10, 5), (2048, 1024)], 4096)
    assert "最近 2 点" in text and "2.0 KB/s" in text
    assert "上行" in text and "下行" in text


def test_flat():
    assert C._flat([(1, 2), (3, 4)]) == [1, 2, 3, 4]


def test_chart_sample_feeds_bounded_series():
    o = C.ChartMixin.__new__(C.ChartMixin)
    for i in range(C.CAP + 10):
        o.chart_sample((i, i))
    s = o._chart_series
    assert len(s) == C.CAP
    assert s.values()[-1] == (C.CAP + 9, C.CAP + 9)


def test_chart_draw_closed_window_is_noop():
    o = C.ChartMixin.__new__(C.ChartMixin)
    o._chart_canvas = None
    o.chart_draw()  # 不应抛异常


def test_render_svg_is_well_formed_and_escapes():
    samples = [(100.0, 50.0), (200.0, 80.0), (150.0, 60.0)]
    svg = C.render_svg(samples)
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert svg.rstrip().endswith("</svg>")
    assert svg.count("<path") == 2
    assert "100%" in svg  # 背景矩形象限写法，与 wn_plot 一致
    assert "&" not in svg.replace("&amp;", "").replace("&lt;", "").replace("&gt;", "").replace("&quot;", "")
    # 空样本不产生曲线，但仍是合法 SVG
    empty = C.render_svg([])
    assert "<path" not in empty and empty.endswith("</svg>")


def test_series_marks_and_overlay_plan():
    s = C.Series(cap=4)
    s.push(10, 5, marks=[("step", "段1")])
    s.push(20, 6)
    s.push(30, 7, marks=[("trigger", "⚡ 闭环触发")])
    s.push(40, 8)
    assert len(s.marks) == 2
    s.push(50, 9)
    assert len(s.marks) == 1 and s.base_serial == 1      # 最旧 step 标记随样本裁剪
    # 裁剪前（step 位于窗口起点、trigger 在窗内）同时产出 1 段色带与 1 条竖线
    before = C.Series(cap=4)
    for i, (d, u, mk) in enumerate(((10, 5, [("step", "段1")]), (20, 6, None),
                                    (30, 7, [("trigger", "⚡ 闭环触发")]), (40, 8, None))):
        before.push(d, u, marks=mk)
    plan = C.overlay_plan(before.marks, before.base_serial, len(before), 640, pad=6)
    assert len(plan["bands"]) == 1 and len(plan["markers"]) == 1
    assert 6 <= plan["markers"][0][0] <= 634


def test_render_svg_and_chart_sample_with_marks(monkeypatch):
    import weaknet as W
    samples = [(100, 50), (200, 80), (150, 60)]
    marks = [(1, "step", "段2"), (2, "trigger", "⚡")]
    svg = C.render_svg(samples, marks=marks, base_serial=0)
    assert svg.count("<rect") >= 3 and "stroke-dasharray" in svg and "段2" in svg

    o = C.ChartMixin.__new__(C.ChartMixin)
    W.G.combo_id, W.G.combo_step = None, -1
    o.chart_sample((10, 5))            # 首点只记基线
    W.G.combo_id, W.G.combo_step = "c1", 0
    cl_n = len(W.G.closed_loop_events)
    o.chart_sample((20, 6))
    W.G.combo_step = 1
    W.G.closed_loop_events.append({"metric": "rtt_ms"})
    o.chart_sample((30, 7))
    kinds = [m[1] for m in o._chart_series.marks]
    assert kinds == ["step", "step", "trigger"]   # 进入组合 + 换段 + 闭环触发
    plan = C.overlay_plan(o._chart_series.marks, o._chart_series.base_serial,
                          len(o._chart_series), 640)
    assert len(plan["bands"]) == 2 and len(plan["markers"]) == 1
    # 裸桩对象（无 _chart_last_step 属性）不因缺 G 状态而崩
    bare = C.ChartMixin.__new__(C.ChartMixin)
    bare.chart_sample((1, 1))
    W.G.combo_id, W.G.combo_step = None, -1
    while len(W.G.closed_loop_events) > cl_n:
        W.G.closed_loop_events.pop()


def test_overlay_plan_boundaries_and_base_serial():
    """色带坐标覆盖到右端、越界标记丢弃、base_serial 平移不改变窗口内位置。"""
    span = 100 - 2 * 6
    two = C.overlay_plan([(1, "step", "段2")], 0, 2, 100, pad=6)
    assert len(two["bands"]) == 1
    assert abs(two["bands"][0][1] - (6 + span)) < 1e-6
    three = C.overlay_plan([(1, "trigger", "⚡")], 0, 3, 100, pad=6)
    assert len(three["markers"]) == 1
    assert abs(three["markers"][0][0] - (6 + span * 1 / 2)) < 1e-6
    over = C.overlay_plan([(2, "step", "越界")], 0, 2, 100, pad=6)
    assert len(over["bands"]) == 1 and abs(over["bands"][0][1] - (6 + span)) < 1e-6
    assert C.overlay_plan([(2, "trigger", "越界")], 0, 2, 100, pad=6)["markers"] == []
    shifted = C.overlay_plan([(11, "trigger", "⚡")], 10, 2, 100, pad=6)
    assert len(shifted["markers"]) == 1
    assert abs(shifted["markers"][0][0] - (6 + span)) < 1e-6


def test_render_svg_skips_empty_band_label_and_keeps_grid_in_bounds():
    """空标签不输出空 <text>，网格刻度坐标不越出 SVG 画布。"""
    import re
    samples = [(100, 50), (200, 80), (150, 60)]
    svg = C.render_svg(samples, width=400, height=200,
                       marks=[(1, "step", "")])
    assert "></text>" not in svg
    ys = [float(v) for v in re.findall(r'y1="([\d.]+)"', svg)]
    assert ys and max(ys) <= 200 - 6
