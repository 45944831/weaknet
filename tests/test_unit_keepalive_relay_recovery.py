# -*- coding: utf-8 -*-
"""明文 keep-alive 转发的异常面（写失败与重连 / 第二条请求 / 端口黑名单）。

上游/客户端中途断开时不能把半截数据当成下一条响应；这一组锁的是「有没有
明确收尾」，具体错误文案属于日志，不在断言范围。

上行请求体与坏上游响应在 `test_unit_keepalive_relay.py`；替身与状态复位在
`tests/_keepalive_relay_support.py`。
"""

import pytest

pytestmark = pytest.mark.unit

import asyncio

import weaknet as W
import wn_http as H  # http_keepalive_relay 的归属模块
from support import run_async
from _keepalive_relay_support import (  # noqa: F401,E402
    HEAD, FakeReader, FakeWriter, _ctx, _isolate_engine_state, _ok_head,
    _run_relay,
)

# ---------------------------------------------------------------- 写失败与重连

def test_upstream_write_failure_retries_after_reconnect():
    """幂等 GET 写到一条已死的上游：必须真重连再发一次，客户端拿到 200。

    旧实现的「重试」直接 continue，用的还是同一个死 writer，注释承诺的重连
    从未发生 —— 用户看到的是第一个请求就 502。
    """
    async def go():
        async def handle(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                await writer.drain()
            finally:
                writer.close()

        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        cw = FakeWriter()
        sw = FakeWriter(fail_on=b"GET")        # 第一次写就炸
        try:
            await W.http_keepalive_relay(
                _ctx(), FakeReader(), cw, FakeReader(), sw,
                W.BYPASS_PROFILE, "GET",
                "http://127.0.0.1:%d/x" % port,
                [b"Host: 127.0.0.1\r\n"], "HTTP/1.1")
        finally:
            srv.close()
            await srv.wait_closed()
        return cw

    cw = run_async(go())
    assert cw.data.startswith(b"HTTP/1.1 200 OK"), cw.data
    assert cw.data.endswith(b"ok"), cw.data


def _dead_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_upstream_write_failure_without_reachable_peer_returns_502():
    port = _dead_port()
    cw, _ = _run_relay("http://127.0.0.1:%d/x" % port, [],
                       s_writer=FakeWriter(fail_on=b"GET"))
    assert b"502 Bad Gateway" in cw.data, cw.data


def test_post_body_write_failure_is_not_retried():
    """带体的请求重放等于重复提交：只能回 502，不能偷偷再发一次。"""
    port = _dead_port()
    cw, _ = _run_relay("http://127.0.0.1:%d/x" % port,
                       [b"Content-Length: 4\r\n"],
                       c_chunks=[b"abcd"], method="POST",
                       s_writer=FakeWriter(fail_on=b"POST"))
    assert b"502 Bad Gateway" in cw.data, cw.data


def test_upstream_silent_close_without_reachable_peer_returns_502():
    """上游读完就关（keep-alive 竞态），重连又失败：必须明确回 502。"""
    port = _dead_port()
    cw, _ = _run_relay("http://127.0.0.1:%d/x" % port, [], s_lines=[])
    assert b"502 Bad Gateway" in cw.data, cw.data


def test_upstream_silent_close_on_post_returns_502():
    """同上，但请求带体：不能重放，直接 502。"""
    port = _dead_port()
    cw, _ = _run_relay("http://127.0.0.1:%d/x" % port,
                       [b"Content-Length: 4\r\n"], s_lines=[],
                       c_chunks=[b"abcd"], method="POST")
    assert b"502 Bad Gateway" in cw.data, cw.data

# ---------------------------------------------------------------- 第二条请求

def test_second_request_to_forbidden_target_ignores_dead_client():
    """第 2 个请求打到控制口：要拒。此时客户端已经走了，写 403 失败也得收尾。"""
    cw = FakeWriter(fail_on=b"403 Forbidden")
    _run_relay("http://192.0.2.10:8080/x", [], s_lines=_ok_head(2),
               s_chunks=[b"ok"],
               c_lines=[b"GET http://127.0.0.1:8899/x HTTP/1.1\r\n",
                        b"Host: 127.0.0.1:8899\r\n", b"\r\n"],
               c_writer=cw)
    assert cw.data.endswith(b"ok"), cw.data     # 只发出第一条响应


def test_second_request_bad_framing_ignores_dead_client():
    """第 2 个请求定界非法：回 400。客户端已走，写失败同样只收尾。"""
    cw = FakeWriter(fail_on=b"400 Bad Request")
    _run_relay("http://192.0.2.10:8080/x", [], s_lines=_ok_head(2),
               s_chunks=[b"ok"],
               c_lines=[b"GET http://192.0.2.10:8080/y HTTP/1.1\r\n",
                        b"Transfer-Encoding: gzip\r\n", b"\r\n"],
               c_writer=cw)
    assert cw.data.endswith(b"ok"), cw.data


def test_second_request_blackhole_can_be_interrupted():
    """第 2 个请求命中黑洞注入时点停止：必须立刻放行，不能等满 600s。"""
    async def go():
        loop = asyncio.get_running_loop()
        ev = asyncio.Event()
        W.G.wake = ev
        W.G.profile["timeout_pct"] = 100

        def release():
            W.G.gen += 1        # 与 select_scene 一样：先递增再唤醒
            ev.set()

        loop.call_later(0.05, release)
        try:
            await W.http_keepalive_relay(
                _ctx(), FakeReader(
                    [b"GET http://192.0.2.10:8080/y HTTP/1.1\r\n",
                     b"Host: 192.0.2.10\r\n", b"\r\n"]),
                cw, FakeReader(_ok_head(2) + _ok_head(2), [b"ok", b"ok"]),
                FakeWriter(),
                W.BYPASS_PROFILE, "GET", "http://192.0.2.10:8080/x",
                [b"Host: 192.0.2.10\r\n"], "HTTP/1.1")
        finally:
            W.G.wake = None
        return cw

    cw = FakeWriter()
    run_async(go())
    assert cw.data.count(b"HTTP/1.1 200 OK") == 2, cw.data


def test_second_request_blackhole_ends_after_full_timeout():
    """黑洞注入没被打断（真的等满）：这条连接必须收尾，不能留在原地。

    真实路径要等 600s，用例里把 nap 换成「立即返回 False」只验判断本身：
    没被打断就 return，而不是继续往下游发请求。
    """
    real_nap = H.nap
    calls = []

    async def instant(seconds, gen):
        calls.append(seconds)
        return False

    # 直接属性赋值，不是 monkeypatch：改的是哪个模块的 __dict__，就只有那个
    # 模块的裸名会看到。`http_keepalive_relay` 在 wn_http，`from wn_scope import
    # nap` 是它自己的副本 —— 打门面 W 完全无效（真的会睡满 600s）。
    H.nap = instant
    W.G.profile["timeout_pct"] = 100
    try:
        cw, _ = _run_relay(
            "http://192.0.2.10:8080/x", [], s_lines=_ok_head(2) + _ok_head(2),
            s_chunks=[b"ok", b"ok"],
            c_lines=[b"GET http://192.0.2.10:8080/y HTTP/1.1\r\n",
                     b"Host: 192.0.2.10\r\n", b"\r\n"])
    finally:
        H.nap = real_nap
    assert calls and calls[0] == 600, calls
    assert cw.data.count(b"HTTP/1.1 200 OK") == 1, cw.data


def test_uplink_latency_is_recomputed_after_scene_switch():
    """上行延迟还没睡完就切了场景：按新参数重算，而不是把旧延迟睡满。"""
    async def go():
        loop = asyncio.get_running_loop()
        ev = asyncio.Event()
        W.G.wake = ev
        W.G.profile["latency_up_ms"] = 500
        W.G.profile["jitter_ms"] = 0

        def release():
            W.G.profile["latency_up_ms"] = 0
            W.G.gen += 1
            ev.set()

        loop.call_later(0.05, release)
        try:
            await W.http_keepalive_relay(
                _ctx(), FakeReader(), cw, FakeReader(_ok_head(2), [b"ok"]),
                FakeWriter(), W.BYPASS_PROFILE, "GET",
                "http://192.0.2.10:8080/x", [b"Host: 192.0.2.10\r\n"],
                "HTTP/1.1")
        finally:
            W.G.wake = None
        return cw

    cw = FakeWriter()
    run_async(go())
    assert cw.data.endswith(b"ok"), cw.data


def test_rate_limited_close_allows_queued_bytes_to_drain():
    """限速时收尾不能一刀切 30s：排空窗口要按「还在队列里的字节数」估。

    估小了，响应尾部的最后几块会被直接丢掉（用户看到下载少一截）；
    估大了，点停止后要干等。这条用例只钉「按积压量算过、并且真的等到了」。
    """
    W.G.profile["down_kbps"] = 32      # 4 KB/s：4096 字节约 1s，够让队列非空
    W.G.profile["latency_down_ms"] = 200
    W.G.profile["jitter_ms"] = 0
    body = b"z" * 4096
    cw, _ = _run_relay("http://192.0.2.10:8080/x", [], s_lines=_ok_head(len(body)),
                       s_chunks=[body])
    assert cw.data.endswith(body), cw.data

# ---------------------------------------------------------------- 端口黑名单

def test_forbidden_target_ports_ignores_junk_port():
    """G 里的端口被写成非数字（配置损坏）不能让每次转发都抛异常。"""
    real = W.G.ctrl_port
    W.G.ctrl_port = "not-a-port"
    try:
        ports = W._forbidden_target_ports()
    finally:
        W.G.ctrl_port = real
    assert W.DEFAULT_CTRL_PORT in ports and W.SHARE_PORT in ports, ports
