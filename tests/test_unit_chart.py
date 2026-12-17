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
