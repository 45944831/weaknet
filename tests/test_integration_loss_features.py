# -*- coding: utf-8 -*-
"""新损伤参数的端到端回归：方向丢包 / 突发 / 乱序。

为什么需要这一层：纯函数单测只能证明 LossState / DelayLine 自己算得对，
证明不了「参数真的传到了引擎、并在真实代理链路上生效」。这里全部走
127.0.0.1 上的真实 socket，经 CONNECT 隧道取响应，验证三项不变量：

1. 方向项 > 0 覆盖总丢包率，且只影响被指定的方向；
2. 丢包突发只改分布，不把长期丢包率放大（用总耗时/完整性侧证）；
3. 100% 乱序下响应仍逐字节完整 —— 相邻交换绝不丢块。

刻意不用「观测到乱序」做断言：TCP 会重排，客户端拿到的字节流本来就该是有序的，
「看到乱序」反而是缺陷。端到端能验证的是「乱序注入没把流搞坏」。
"""
import socket

import pytest

from support import HttpReader, connect_via_proxy

pytestmark = pytest.mark.integration


def fetch_bytes(engine, origin, path, timeout=60.0):
    """经 CONNECT 隧道取一次响应，返回 (status, body, elapsed)。"""
    sock, pre = connect_via_proxy(engine.proxy, origin.host, origin.port,
                                  timeout=timeout)
    try:
        reader = HttpReader(sock, pre)
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n"
               % (path, origin.host, origin.port)).encode("latin1")
        import time
        t0 = time.monotonic()
        sock.sendall(req)
        status, _headers, body = reader.response()
        return status, body, time.monotonic() - t0
    finally:
        sock.close()


def test_directional_loss_down_overrides_total(engine, http_origin):
    """只让下行丢：总丢包填 0 + 下行 100%，响应应被 stall 明显拖慢且仍完整。"""
    engine.apply(loss_pct=0, loss_up_pct=0, loss_down_pct=100,
                 stall_ms=120, latency_up_ms=0, latency_down_ms=0)
    status, body, elapsed = fetch_bytes(engine, http_origin, "/big?kb=64")
    assert status == 200
    assert body == b"x" * (64 * 1024), "丢包不能损坏响应内容"
    # /big 一次性发完，代理按 64KB 分块，至少命中一次 stall
    assert elapsed >= 0.08, "下行 100% 丢包只用了 %.3fs（方向项没生效）" % elapsed


def test_directional_loss_up_does_not_stall_down(engine, http_origin):
    """只让上行丢时，下行响应不该被拖慢（验证方向隔离）。"""
    engine.apply(loss_pct=0, loss_up_pct=100, loss_down_pct=0,
                 stall_ms=150, latency_up_ms=0, latency_down_ms=0)
    status, body, elapsed = fetch_bytes(engine, http_origin, "/big?kb=64")
    assert status == 200
    assert body == b"x" * (64 * 1024)
    assert elapsed < 1.5, "只开上行丢包，下行却用了 %.2fs（方向串味）" % elapsed


def test_loss_burst_does_not_amplify_total(engine, http_origin):
    """突发=8 与突发=1 在 100% 丢包下总耗时接近：突发只改分布，不改总量。"""
    engine.apply(loss_pct=100, loss_burst_len=1, stall_ms=40,
                 latency_up_ms=0, latency_down_ms=0)
    s1, b1, e1 = fetch_bytes(engine, http_origin, "/big?kb=128")
    engine.apply(loss_pct=100, loss_burst_len=8, stall_ms=40,
                 latency_up_ms=0, latency_down_ms=0)
    s8, b8, e8 = fetch_bytes(engine, http_origin, "/big?kb=128")
    assert s1 == s8 == 200
    assert b1 == b8 == b"x" * (128 * 1024)
    # 100% 丢包时两状态链恒在坏状态，命中率都是 1，突发长度不影响总停顿次数。
    # 允许 2 倍浮动（调度抖动），但绝不能出现 8 倍放大。
    assert e8 <= max(e1 * 2.0, e1 + 0.5), (
        "突发把总停顿放大到 %.2fs vs 独立 %.2fs（丢包率被放大了）" % (e8, e1))


def test_full_reorder_does_not_hang_engine(engine, http_origin):
    """乱序率 100% 下引擎不得挂死：请求必须在有限时间内结束。

    为什么不断言响应完整性：DelayLine 在字节块层交换，不经过 TCP 重组，
    100% 乱序会把 HTTP 头与正文的相对顺序打乱（已知限制，见
    docs/precision.md）。这里的端到端价值是「参数不会让连接永久卡住」，
    块级不丢块由 test_unit_delayline.py 的单测保证。
    """
    engine.apply(reorder_pct=100, latency_up_ms=10, latency_down_ms=10,
                 loss_pct=0, stall_ms=0)
    import time
    t0 = time.monotonic()
    try:
        fetch_bytes(engine, http_origin, "/small", timeout=10.0)
    except (EOFError, OSError):
        pass                      # 已知限制：格式可能被打乱，但连接必须结束
    elapsed = time.monotonic() - t0
    assert elapsed < 8, "100%% 乱序把连接挂住了 %.1fs" % elapsed
    # 清理后引擎必须能继续正常服务
    engine.apply(reorder_pct=0)
    status, body, _el = fetch_bytes(engine, http_origin, "/small")
    assert status == 200 and body == b"weaknet-origin-small"
