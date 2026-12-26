# -*- coding: utf-8 -*-
"""全覆盖补测暴露的闭环缺陷回归（TDD）：

- 示例「故障即停 threshold=2」默认 min_samples 不能超过小阈值；
- throughput_kbps 首尾跨度不足 1s 时不把首突发折算成高速率；
- 闭环 action="stop" 必须关掉 limit_on 并撤掉参数回直连，不能只停组合；
- cooldown_sec 跨段继续生效，但用户重新开启一轮新播放时重置；
- 代理明文 HTTP / CONNECT 隧道的 RTT 样本必须含注入的上/下行延迟；
- PC TUN 数据面也要产出含延迟的 RTT 样本（不再 0 样本）。
"""
import asyncio
import socket
import struct
import time
from collections import deque

import pytest

import weaknet as W
import wn_ctrl as CT
import wn_preset as P
import wn_spec as SPEC
import wn_state as S
import wn_tun as Tun
from support import HttpReader, connect_via_proxy, run_async, wait_until

pytestmark = pytest.mark.unit

SRC = bytes((192, 168, 1, 10))
DST = bytes((203, 0, 113, 7))


# ---------------------------------------------------------------- 规则与判定（unit）

def test_default_min_samples_not_above_small_ge_threshold(monkeypatch):
    base = {"metric": "fault_count", "op": ">=", "action": "stop"}
    for th, want in ((0.5, 1), (1, 1), (2, 2), (3, 3), (10, 3)):
        got = P.norm_combo_trigger(dict(base, threshold=th))
        assert got is not None and got["min_samples"] == want, (th, got)
    # 显式指定的一律尊重
    assert P.norm_combo_trigger(dict(base, threshold=2, min_samples=7))["min_samples"] == 7
    # "<=" 仍沿用 spec 默认样本数（spec.json closed_loop.min_samples=3，独立字面量）
    assert P.norm_combo_trigger(dict(base, op="<=", threshold=2))["min_samples"] == 3

    spec_default = next(c for c in W.DEFAULT_COMBOS if c["name"] == "示例·故障即停")
    assert spec_default["trigger"]["min_samples"] == 2

    # 直接构造未归一化的规则（旧存档/手改存档）也按同一口径判
    monkeypatch.setattr(W.G, "fault_cum", {"reject": 2})
    monkeypatch.setattr(W.G, "combo_trigger_armed", True)
    monkeypatch.setattr(W.G, "combo_trigger_fired", False)
    monkeypatch.setattr(W.G, "combo_trigger_last", 0.0)
    combo = {"trigger": dict(base, threshold=2)}
    assert CT._trigger_action(combo, {}) == "stop"


def test_throughput_kbps_rejects_subsecond_span(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(W.G, "bytes_samples", deque(maxlen=300))
    monkeypatch.setattr(W.G, "combo_trigger_armed", True)
    monkeypatch.setattr(W.G, "combo_trigger_fired", False)
    monkeypatch.setattr(W.G, "combo_trigger_last", 0.0)
    rule = {"trigger": {"metric": "throughput_kbps", "op": ">=", "threshold": 1200,
                        "min_samples": 3, "window_sec": 10, "cooldown_sec": 0}}
    # 0.2s 内突发 48000B（折 1875 kbps）：短窗首突发，不得当成链路吞吐触发
    W.G.bytes_samples.extend([(now - 0.2, 0), (now - 0.1, 24000), (now, 48000)])
    assert CT._trigger_value("throughput_kbps", {}, now, 10) == (None, 0)
    assert CT._trigger_action(rule, {}) is None

    # 满 1s 跨度：96000B * 8 / 1024 = 750 kbps（独立手算字面量）
    W.G.bytes_samples.clear()
    t0 = time.monotonic()
    W.G.bytes_samples.extend([(t0 - 1.0, 0), (t0 - 0.5, 48000), (t0, 96000)])
    val, n = CT._trigger_value("throughput_kbps", {}, t0, 10)
    assert n == 3 and abs(val - 750.0) < 1e-6


# ---------------------------------------------------------------- 组合播放（unit）

def test_combo_stop_action_disables_limit_and_direct_profile(monkeypatch):
    combo = {"id": "cl-stop-1", "name": "闭环停止测试", "loop": False,
             "steps": [{"key": "4g", "minutes": 0, "seconds": 60}],
             "trigger": {"metric": "rtt_ms", "op": ">=", "threshold": 300,
                         "action": "stop", "min_samples": 1, "cooldown_sec": 0}}
    monkeypatch.setattr(P, "find_combo", lambda _cid: combo)
    monkeypatch.setattr(P, "scene_profile",
                       lambda _key: dict(W.default_profile(), latency_up_ms=400))

    async def fake_sleep(dur, cid, on_tick=None):
        return "stop"

    monkeypatch.setattr(CT, "_sleep_step", fake_sleep)

    async def go():
        W.G.test_seq = 1
        W.G.test_open = True
        W.G.combo_id = combo["id"]
        W.G.combo_task = asyncio.current_task()
        await CT._combo_runner(combo)
        return (W.G.limit_on, dict(W.G.profile), W.G.combo_task, W.G.combo_id, W.G.test_open)

    limit_on, prof, task, cid, test_open = run_async(go())
    assert limit_on is False
    assert not SPEC.has_limits(prof)
    assert task is None and cid is None
    assert test_open is False


def test_combo_cooldown_spans_segments_and_resets_next_run(monkeypatch):
    rule = {"metric": "rtt_ms", "op": ">=", "threshold": 300, "action": "next",
            "min_samples": 3, "cooldown_sec": 60, "window_sec": 10}
    steps = [{"key": "4g", "minutes": 0, "seconds": 30} for _ in range(3)]
    combo = {"id": "cl-cd-1", "name": "跨段冷却测试", "loop": False,
             "steps": steps, "trigger": rule}
    monkeypatch.setattr(P, "find_combo", lambda _cid: combo)
    monkeypatch.setattr(P, "scene_profile",
                       lambda _key: dict(W.default_profile(), latency_up_ms=10))
    monkeypatch.setattr(P, "combo_playable_steps", lambda _c: list(steps))

    seen = []

    async def fake_sleep(dur, cid, on_tick=None):
        now = time.monotonic()
        W.G.rtt_samples.extend([(now, 500.0)] * 3)
        act = on_tick() if on_tick is not None else None
        seen.append(act)
        return act if act == "next" else None

    monkeypatch.setattr(CT, "_sleep_step", fake_sleep)

    async def go():
        W.G.limit_on = True
        await CT.start_combo("cl-cd-1")
        task = W.G.combo_task
        if task is not None:
            await task

    W.G.combo_trigger_fired = False
    W.G.combo_trigger_armed = True
    W.G.combo_trigger_last = 0.0
    W.G.rtt_samples.clear()
    try:
        run_async(go())
        assert seen == ["next", None, None], seen

        # 同一轮播完后再手动开启新一轮：上一轮冷却不能挡住新轮首次触发
        seen.clear()
        run_async(go())
        assert seen[0] == "next", seen
    finally:
        W.G.combo_task = None
        W.G.combo_id = None
        W.G.rtt_samples.clear()


# ---------------------------------------------------------------- 真实代理与 TUN 的 RTT 样本

@pytest.mark.integration
def test_http_proxy_rtt_includes_up_and_down_latency(engine, http_origin):
    engine.apply(latency_up_ms=150, latency_down_ms=150, jitter_ms=0)
    S.G.rtt_samples.clear()
    sock = socket.create_connection(engine.proxy, timeout=10)
    sock.settimeout(10)
    try:
        target = "http://%s:%d/small" % (http_origin.host, http_origin.port)
        for extra in (["Connection: keep-alive"], ["Connection: close"]):
            sock.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\n%s\r\n\r\n"
                          % (target, http_origin.host, http_origin.port, extra[0])).encode("latin1"))
            status, _h, body = HttpReader(sock).response()
            assert status == 200 and body
    finally:
        sock.close()

    assert wait_until(lambda: len(list(S.G.rtt_samples)) >= 2, timeout=3), \
        "明文 HTTP 两个请求应各留下一个 RTT 样本，实际 %r" % list(S.G.rtt_samples)
    vals = [v for _ts, v in list(S.G.rtt_samples)]
    assert all(v >= 240.0 for v in vals), "RTT 样本应含 150ms 上行 + 150ms 下行注入延迟，实际 %r" % vals


@pytest.mark.integration
def test_connect_tunnel_rtt_includes_tunnel_latency(engine, http_origin):
    engine.apply(latency_up_ms=150, latency_down_ms=150, jitter_ms=0)
    S.G.rtt_samples.clear()
    sock, pre = connect_via_proxy(engine.proxy, http_origin.host, http_origin.port, timeout=10)
    try:
        sock.settimeout(10)
        sock.sendall(("GET /small HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n"
                      % (http_origin.host, http_origin.port)).encode("latin1"))
        status, _h, body = HttpReader(sock, pre).response()
        assert status == 200 and body
    finally:
        sock.close()

    assert wait_until(lambda: len(list(S.G.rtt_samples)) >= 1, timeout=3), \
        "CONNECT 隧道内请求应留下 RTT 样本"
    vals = [v for _ts, v in list(S.G.rtt_samples)]
    assert sorted(vals)[len(vals) // 2] >= 240.0, \
        "隧道 RTT 不能只是裸 TCP 建连耗时，实际 %r" % vals


@pytest.mark.unit
def test_tun_engine_records_rtt_samples_with_latency(monkeypatch):
    clk = [1000.0]
    eng = Tun.TunEngine(clock=lambda: clk[0])
    prof = dict(W.default_profile(), latency_up_ms=200, latency_down_ms=300)
    monkeypatch.setattr(W.G, "profile", prof)
    monkeypatch.setattr(W.G, "gate_open", True)
    monkeypatch.setattr(W.G, "rtt_samples", deque(maxlen=300))
    monkeypatch.setattr(Tun.TunEngine, "_rules_active", lambda self: False)

    def pkt(outbound):
        src, dst, sport, dport = ((SRC, DST, 12345, 80) if outbound else (DST, SRC, 80, 12345))
        tcp = struct.pack("!HHIIBBHHH", sport, dport, 1000, 1000, 5 << 4, 0x18, 0, 0, 0) + b"hello"
        total = 20 + len(tcp)
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, 1, 0, 64, 6, 0, src, dst)
        return ip + tcp

    # t=1000.00 客户端发出上行载荷 → 延迟 200ms 后 1000.20 出引擎
    eng.feed(pkt(True), True, now=1000.0)
    assert eng.pop_due(now=1000.19) == []
    assert len(eng.pop_due(now=1000.20)) == 1
    assert list(W.G.rtt_samples) == []

    # 源站 50ms 后（1000.25）回响应 → 下行延迟 300ms → 客户端 1000.55 收到
    clk[0] = 1000.25
    eng.feed(pkt(False), False, now=1000.25)
    assert eng.pop_due(now=1000.54) == []
    clk[0] = 1000.55
    assert len(eng.pop_due(now=1000.55)) == 1

    samples = list(W.G.rtt_samples)
    assert len(samples) == 1, "TUN 产生响应后必须留下 RTT 样本"
    # 客户端体感往返 = 1000.55 - 1000.00 = 550ms（含上行 200ms、源站 50ms、下行 300ms）
    assert abs(samples[0][1] - 550.0) < 1.0, samples


# ---------------------------------------------------------------- 判定边界与隧道上下文清理（覆盖率守卫）


def test_trigger_value_empty_or_invalid_samples_return_none(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(W.G, "rtt_samples", deque(), raising=False)
    assert CT._trigger_value("rtt_ms", {}, now, 10) == (None, 0)

    W.G.rtt_samples.extend([(now, 120)])
    assert CT._trigger_value("jitter_ms", {}, now, 10) == (None, 0)

    monkeypatch.setattr(W.G, "bytes_samples", deque([(now, 5000)], maxlen=300))
    assert CT._trigger_value("throughput_kbps", {}, now, 10) == (None, 0)

    # 字节计数回退（b1 < b0，如计数清零）也不能算出负吞吐
    W.G.bytes_samples.clear()
    W.G.bytes_samples.extend([(now - 3.0, 9000), (now - 1.5, 1000)])
    assert CT._trigger_value("throughput_kbps", {}, now, 10) == (None, 0)

    assert CT._trigger_value("unknown_metric", {}, now, 10) == (None, 0)


def test_trigger_action_rejects_bad_threshold_window_and_enums(monkeypatch):
    monkeypatch.setattr(W.G, "combo_trigger_armed", True)
    base = {"metric": "rtt_ms", "op": ">=", "threshold": 300}
    for bad in (
            dict(base, metric="not_a_metric"),
            dict(base, op="~"),
            dict(base, action="restart"),
            dict(base, threshold="abc"),
            dict(base, window_sec="abc"),
            dict(base, cooldown_sec=None)):
        assert CT._trigger_action({"trigger": bad}, {}) is None, bad


def test_sleep_step_on_tick_action_and_missing_combo(monkeypatch):
    # dur<=0 立即结束
    assert run_async(CT._sleep_step(0, "none")) is None
    # on_tick 给出非空动作时立刻返回该动作，不再等整段时长
    got = run_async(CT._sleep_step(5.0, "any-id", lambda: "next"))
    assert got == "next"
    # on_tick 返回 None（继续等），但组合已被删除/找不到 → 立即安全退出
    monkeypatch.setattr(P, "find_combo", lambda _cid: None)
    assert run_async(CT._sleep_step(0.05, "gone-id", lambda: None)) is None


def test_latency_delay_bad_tail_pct_and_tail_spike():
    import wn_data as WD
    base = {"latency_down_ms": 100, "latency_up_ms": 100, "jitter_ms": 0}
    # 脏 tail 配置回退 0：不抛错、按 base 延迟走
    d0 = WD._latency_delay(dict(base, jitter_tail_pct="abc"), "down")
    assert abs(d0 - 0.1) < 1e-6, d0
    # tail=100% 必走指数长尾分支，额外延迟非负
    d1 = WD._latency_delay(dict(base, jitter_tail_pct=100), "down")
    assert d1 >= 0.1 - 1e-9


def _run_tunnel_with_fake_pipe(ctx, monkeypatch, in_pipe=None):
    import wn_data as WD

    class _W:
        def write_eof(self):
            pass

    async def fake_pipe(_reader, _writer, _prof, direction, c):
        if in_pipe is not None:
            in_pipe(direction, c)

    monkeypatch.setattr(WD, "pipe", fake_pipe)
    run_async(WD.run_tunnel(ctx, None, _W(), None, _W(), {}))


def test_run_tunnel_restores_or_cleans_rtt_tracker_attribute(monkeypatch):
    from types import SimpleNamespace

    # 1) 原本没有 _rtt_tracker：结束后不留残留属性
    ctx1 = SimpleNamespace(last_active=time.monotonic(), fixed=False)
    _run_tunnel_with_fake_pipe(ctx1, monkeypatch)
    assert not hasattr(ctx1, "_rtt_tracker")

    # 2) 原本已有旧 tracker（嵌套/复用 ctx）：结束后恢复旧对象而不是删掉
    sentinel = object()
    ctx2 = SimpleNamespace(last_active=time.monotonic(), fixed=False, _rtt_tracker=sentinel)
    _run_tunnel_with_fake_pipe(ctx2, monkeypatch)
    assert ctx2._rtt_tracker is sentinel

    # 3) 原本没有、但运行期间 pipe 已把属性删掉：出口处 hasattr 为假，安全跳过不报错
    ctx3 = SimpleNamespace(last_active=time.monotonic(), fixed=False)

    def _del_tracker(direction, c):
        if direction == "up" and hasattr(c, "_rtt_tracker"):
            del c._rtt_tracker

    _run_tunnel_with_fake_pipe(ctx3, monkeypatch, in_pipe=_del_tracker)
    assert not hasattr(ctx3, "_rtt_tracker")

    # 4) fixed 模式不创建 tracker：ctx 全程不挂属性
    ctx4 = SimpleNamespace(last_active=time.monotonic(), fixed=True)
    _run_tunnel_with_fake_pipe(ctx4, monkeypatch)
    assert not hasattr(ctx4, "_rtt_tracker")


def test_run_tunnel_delattr_attribute_error_is_logged_not_raised(monkeypatch, tmp_store):
    class _LockedCtx:
        fixed = False
        last_active = time.monotonic()

        def __delattr__(self, name):
            if name == "_rtt_tracker":
                raise AttributeError("delattr locked by runtime")
            object.__delattr__(self, name)

    ctx = _LockedCtx()
    # 不抛异常打断 finally，且属性仍在（未被删掉）
    _run_tunnel_with_fake_pipe(ctx, monkeypatch)
    assert hasattr(ctx, "_rtt_tracker")
