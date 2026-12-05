# -*- coding: utf-8 -*-
"""属性测试：不枚举输入，而是断言「任意输入下都必须成立的性质」。

手写用例只能覆盖想得到的情况。2026-12 的从零审计里，`[::1]evil]` 绕过
Host 校验、`[::1]:443` 让整条 IPv6 隧道不可用，都是「某个没被想到的字符串」
触发的 —— 这正是属性测试擅长的一类缺陷。

这里钉住四类不变量：
  1. CONNECT 目标解析：任意字符串都不许抛，端口必须落在 1..65535，
     畸形方括号必须判无效（不能宽松地当成回环地址）。
  2. 参数归一化：任意 dict 进来，数值字段必须落在 spec 区间内，且幂等；
     NaN 必须被忽略而不是穿透（NaN 会让所有阈值比较恒为 False）。
  3. 丢包模型：任意 (丢包率, 突发块数) 组合，长跑命中率都要收敛到设定值 ——
     「突发只改分布、不改总量」是这个模型存在的理由。
  4. 延迟队列：写出顺序恒等于入队顺序，且不会早于到期时间。

hypothesis 会自动生成反例并缩小到最小失败样例，失败信息里直接给出可复现输入。
"""
import asyncio
import math

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import weaknet as W

pytestmark = pytest.mark.unit

# 属性测试跑几十个例子即可，每个例子都可能是睡眠/事件循环，deadline 必须关掉
PROP = settings(max_examples=120, deadline=None,
                suppress_health_check=[HealthCheck.too_slow])


# ---------------------------------------------------------------- 目标解析


@given(st.text(max_size=300))
@PROP
def test_split_host_port_never_raises_and_port_in_range(target):
    host, port = W._split_host_port(target)
    assert isinstance(host, str)
    assert isinstance(port, int)
    # 越界端口交给下游会变成 OverflowError（被 catch 成 502），日志里却是
    # 一条看起来正常的目标；必须在解析层就收敛掉。
    assert 1 <= port <= 65535, (target, host, port)


@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=200))
@PROP
def test_split_host_port_bracketed_garbage_is_invalid(target):
    """方括号后面不是 `:端口` 的，必须判无效（空 host），不能宽松解析。"""
    # 实现会先对整串 strip（`" [0] "` → `"[0]"`），所以**尾部空白不算垃圾**。
    # 期望值必须按 strip 之后的串来推：拿未 strip 的 target 去取 tail，会得到
    # `" "` 这种「非空且不以 : 开头」的尾巴，于是随机生成到 `"0] "` 就假红
    # （2026-12-05 实际撞上过：CI 每次都是全新反例库，红得很随机）。
    t = ("[" + target).strip()
    host, port = W._split_host_port(t)
    # 端口合法性与解析分支无关，任何输入都要守住
    assert 1 <= port <= 65535, (t, host, port)
    if "]" not in t:
        # 方括号没闭合：原样返回，调用方会因 host 非空而尝试连接 ——
        # 这是既有行为（host 就是那个畸形串）
        return
    # 有闭合方括号时，方括号后的内容决定了是否有效
    tail = t.split("]", 1)[1]
    if tail and not tail.startswith(":"):
        assert host == "", (t, host)


@given(st.integers(min_value=-10 ** 9, max_value=10 ** 9))
@PROP
def test_split_host_port_out_of_range_port_falls_back(port):
    host, got = W._split_host_port("example.com:%d" % port)
    assert host == "example.com"
    if 1 <= port <= 65535:
        assert got == port
    else:
        assert got == 443


# ---------------------------------------------------------------- 参数归一化


@given(st.dictionaries(
    st.sampled_from([p["key"] for p in W.PARAM_SPECS] + ["name", "unknown"]),
    st.one_of(st.integers(min_value=-10 ** 6, max_value=10 ** 6),
              st.floats(allow_nan=True, allow_infinity=True, width=32),
              st.text(max_size=8), st.booleans(), st.none()),
    max_size=12))
@PROP
def test_norm_user_profile_always_in_spec_range(prof):
    got = W._norm_user_profile("prop", prof)
    for p in W.PARAM_SPECS:
        v = got[p["key"]]
        assert isinstance(v, (int, float)) and not isinstance(v, bool), p["key"]
        assert not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))), p["key"]
        assert p["min"] <= v <= p["max"], (p["key"], v, p["min"], p["max"])
    assert got["name"] == "prop"


@given(st.dictionaries(
    st.sampled_from([p["key"] for p in W.PARAM_SPECS]),
    st.one_of(st.integers(min_value=-1000, max_value=1000),
              st.floats(allow_nan=True, allow_infinity=True, width=32)),
    max_size=8))
@PROP
def test_norm_user_profile_is_idempotent(prof):
    """归一化两次必须等于归一化一次：否则「保存后再读」会持续漂移。"""
    once = W._norm_user_profile("prop", prof)
    twice = W._norm_user_profile("prop", once)
    assert once == twice


# ---------------------------------------------------------------- 丢包模型


@given(rate=st.integers(min_value=1, max_value=60),
       burst=st.integers(min_value=1, max_value=20))
@settings(max_examples=25, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
def test_loss_state_converges_to_configured_rate(rate, burst):
    """长跑命中率必须收敛到设定值：突发只改分布，不改总量。

    5 万次采样下标准差最大约 sqrt(0.25/50000)≈0.22 个百分点；
    留 3 个百分点的容差，足够吸收随机波动又不会放过「突发把丢包率放大
    好几倍」这类真实回归（旧实现 5% × 突发 10 块会变成 50%）。
    """
    st_obj = W.LossState()
    n = 50000
    hits = sum(1 for _ in range(n) if st_obj.hit(rate, burst, 1))
    actual = hits * 100.0 / n
    assert abs(actual - rate) <= 3.0, (rate, burst, actual)


@given(rate=st.floats(min_value=-100, max_value=0, allow_nan=False))
@PROP
def test_loss_state_zero_or_negative_rate_never_drops(rate):
    st_obj = W.LossState()
    for _ in range(200):
        assert st_obj.hit(rate, 4, 1) is False


# ---------------------------------------------------------------- 延迟队列


class _Sink:
    """最小的 writer 替身：只记录写出的块与时刻。"""

    def __init__(self):
        self.blocks = []
        self.times = []

    def write(self, data):
        self.blocks.append(bytes(data))
        self.times.append(asyncio.get_event_loop().time())

    async def drain(self):
        return


@given(delays=st.lists(st.floats(min_value=0, max_value=0.03), min_size=1, max_size=12))
@settings(max_examples=15, deadline=None,
          suppress_health_check=[HealthCheck.too_slow])
def test_delayline_preserves_fifo_order_and_never_early(delays):
    """写出顺序恒等于入队顺序；每块的写出时刻不早于它的到期时刻。"""

    async def run():
        sink = _Sink()
        line = W.DelayLine(sink, "prop").start()
        t0 = asyncio.get_event_loop().time()
        for i, d in enumerate(delays):
            await line.submit(b"B%d" % i, d, W.G.gen)
        line.q.put_nowait(None)
        await asyncio.wait_for(line.task, timeout=5)
        return t0, sink

    t0, sink = asyncio.run(run())
    assert sink.blocks == [b"B%d" % i for i in range(len(delays))]
    for i, d in enumerate(delays):
        # 容差 20ms：事件循环调度与 nap 的唤醒精度，不是被测逻辑的一部分
        assert sink.times[i] - t0 >= d - 0.02, (i, d, sink.times[i] - t0)
