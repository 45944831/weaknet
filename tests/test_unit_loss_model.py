# -*- coding: utf-8 -*-
"""丢包模型（方向取率 + 突发相关性）单测。

为什么值得单独测：突发丢包用的是两状态马尔可夫链，最容易写错的地方是
「长期丢包率被放大」—— 如果写成「命中后连续 N 块都丢」的计数器，
5% × 8 块实际会变成 40%，「丢包率」这个参数名就不再成立。
这里用统计断言把长期比例钉死，而不是只测「函数能跑」。
"""
import random

import pytest

import weaknet as W

pytestmark = pytest.mark.unit


def _runs(seq):
    """连续命中段的长度列表"""
    out, cur = [], 0
    for hit in seq:
        if hit:
            cur += 1
        elif cur:
            out.append(cur)
            cur = 0
    if cur:
        out.append(cur)
    return out


def test_zero_rate_never_hits():
    st = W.LossState()
    assert [st.hit(0, 8) for _ in range(500)] == [False] * 500


def test_full_rate_always_hits():
    st = W.LossState()
    assert all(st.hit(100, 8) for _ in range(200))


def test_burst_one_is_independent():
    """突发 = 1 必须与旧行为完全一致：每块独立掷骰"""
    random.seed(3)
    st = W.LossState()
    seq = [st.hit(10, 1) for _ in range(20000)]
    rate = sum(seq) / len(seq)
    assert 0.09 <= rate <= 0.11, "独立模型 10%% 实测 %.3f" % rate
    # 独立掷骰出现 9 连击的概率约 1e-9，出现即说明状态没清
    assert max(_runs(seq)) <= 8


def test_burst_keeps_long_run_rate():
    """突发只改分布、不改总量：长期丢包率仍等于设定值"""
    random.seed(5)
    st = W.LossState()
    n = 60000
    hits = sum(1 for _ in range(n) if st.hit(5, 8))
    rate = hits / float(n)
    assert 0.040 <= rate <= 0.060, "突发 8 时 5%% 实测 %.3f" % rate


def test_burst_produces_clusters():
    """突发 = 8 时，平均连续段长度应接近 8（马尔可夫链的 1/p_bg）"""
    random.seed(9)
    st = W.LossState()
    seq = [st.hit(5, 8) for _ in range(60000)]
    runs = _runs(seq)
    assert runs, "一次都没命中，说明概率算错了"
    mean = sum(runs) / float(len(runs))
    assert 6.0 <= mean <= 10.5, "平均突发长度应接近 8，实际 %.1f" % mean


def test_burst_is_clumpier_than_independent():
    """同样的丢包率，突发必须比独立更「成串」——这是这个参数存在的理由"""
    random.seed(13)
    a = W.LossState()
    seq_a = [a.hit(5, 1) for _ in range(40000)]
    random.seed(13)
    b = W.LossState()
    seq_b = [b.hit(5, 8) for _ in range(40000)]
    assert max(_runs(seq_b)) > max(_runs(seq_a))
    assert len(_runs(seq_b)) < len(_runs(seq_a)), "突发应产生更少、更长的连续段"


def test_burst_state_resets_on_zero_rate():
    """把丢包率改回 0 再改回来，不能带着上一段的「坏状态」继续丢"""
    random.seed(21)
    st = W.LossState()
    for _ in range(2000):
        st.hit(50, 8)
    st.hit(0, 8)
    assert st.bad is False
    assert st.hit(0, 8) is False


def test_scene_switch_clears_burst_state():
    """切场景（代数变化）必须清掉上一段的突发状态，别把坏状态带进新场景"""
    random.seed(33)
    st = W.LossState()
    for _ in range(2000):
        st.hit(50, 8, gen=1)
    assert st.bad is True
    st.hit(5, 8, gen=2)              # 切场景：同一次调用就按新代数清
    assert st.bad is False
    assert st.gen == 2
    # 代数没变时状态照常延续：稳态命中率≈50%。
    # 若被误当成切场景反复清空，命中率会掉到 p_gb=12.5%，这里能区分开。
    hits = sum(1 for _ in range(20000) if st.hit(50, 8, gen=2))
    rate = hits / 20000.0
    assert 0.45 <= rate <= 0.55, "代数不变时命中率应≈50%%，实测 %.3f" % rate


def test_loss_rate_direction_fallback():
    """方向项 > 0 时覆盖总丢包率，= 0 时沿用"""
    base = W.default_profile()
    assert W.loss_rate(dict(base, loss_pct=5), "up") == 5
    assert W.loss_rate(dict(base, loss_pct=5), "down") == 5
    assert W.loss_rate(dict(base, loss_pct=5, loss_down_pct=2), "down") == 2
    assert W.loss_rate(dict(base, loss_pct=5, loss_down_pct=2), "up") == 5
    # 「只让一个方向丢」的写法：总丢包填 0，只填方向项
    only_down = dict(base, loss_pct=0, loss_down_pct=3)
    assert W.loss_rate(only_down, "up") == 0
    assert W.loss_rate(only_down, "down") == 3


def test_has_limits_ignores_distribution_only_param():
    """只改「丢包突发」不算开启限速：它只改分布，不产生任何限制"""
    base = W.default_profile()
    assert W.has_limits(dict(base, loss_burst_len=8)) is False
    assert W.has_limits(dict(base, reorder_pct=1)) is True
    assert W.has_limits(dict(base, loss_down_pct=1)) is True


def test_loss_gap_keeps_long_run_rate():
    """「丢包间隔」只改节奏，不放大长期丢包率"""
    st = W.LossState()
    hits = sum(1 for _ in range(20000) if st.hit(5, 8, gen=5, gap_len=4))
    rate = hits / 20000.0
    assert 0.03 <= rate <= 0.07, "实测 %.3f" % rate


def test_loss_gap_forces_min_silence():
    """每次突发结束后，至少连续 gap 块不丢（首次命中前的起始静默不算间隔）"""
    st = W.LossState()
    seq = [st.hit(20, 8, gen=7, gap_len=6) for _ in range(20000)]
    gaps, run, seen = [], 0, False
    for hit in seq:
        if hit:
            if seen and run:
                gaps.append(run)
            seen = True
            run = 0
        elif seen:
            run += 1
    assert gaps and min(gaps) >= 6, "最短间隔 %s" % (min(gaps) if gaps else None)


def test_loss_gap_disabled_ignores_gap():
    """间隔为 0 时保持独立掷骰：突发长度 1 不应出现连续命中相关"""
    st = W.LossState()
    seq = [st.hit(10, 1, gen=9, gap_len=20) for _ in range(5000)]
    assert 0.07 <= sum(seq) / 5000.0 <= 0.13


def test_jitter_tail_produces_long_tail(monkeypatch):
    """长尾抖动命中时延迟超过基础值，且不会被 ±jitter 封顶"""
    import wn_data as D
    monkeypatch.setattr(random, "random", lambda: 0.99)
    base = W.default_profile()
    p = dict(base, latency_down_ms=100, jitter_ms=10, jitter_tail_pct=100)
    d = D._latency_delay(p, "down")
    assert d > 0.1
    assert d > 0.11


def test_jitter_tail_zero_keeps_uniform(monkeypatch):
    """默认 0% 时长尾完全不参与随机序列"""
    import wn_data as D
    calls = []
    monkeypatch.setattr(random, "random", lambda: calls.append("r") or 0.5)
    monkeypatch.setattr(random, "uniform", lambda a, b: calls.append("u") or b)
    p = dict(W.default_profile(), latency_down_ms=100, jitter_ms=10)
    d = D._latency_delay(p, "down")
    assert d == 0.11
    assert "r" not in calls


def test_reorder_depth_extra_delay(monkeypatch):
    """深度 1 不加延迟；深度 > 1 时按深度上限追加"""
    monkeypatch.setattr(random, "uniform", lambda a, b: b)
    base = W.default_profile()
    assert W.reorder_extra_delay(base) == 0.0
    p = dict(base, reorder_depth=4, jitter_ms=0)
    assert W.reorder_extra_delay(p) == 0.06


def test_distribution_only_params_do_not_enable_limits():
    """新增的三项分布参数单独改都不算开启限速"""
    base = W.default_profile()
    assert W.has_limits(dict(base, jitter_tail_pct=50)) is False
    assert W.has_limits(dict(base, loss_gap_len=8)) is False
    assert W.has_limits(dict(base, reorder_depth=4)) is False
