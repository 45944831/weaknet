# -*- coding: utf-8 -*-
"""明文 keep-alive 转发的异常面：坏上游、坏请求体、中途断开的客户端。

为什么用假 reader/writer 而不是真源站：这里要测的是「对端给了不合规的报文」
—— 真实 HTTP 服务器发不出「声明 100 字节只给 10 字节」「chunk 长度不是十六
进制」「状态行解析不了」这类字节流，只有自己拼才能稳定复现。真源站那一路
（复用、重连、逐请求注入）由 `test_integration_keepalive.py` 覆盖，两组互补：
那边判「代理有没有做该做的事」，这边判「对端不守规矩时代理会不会挂死、
会不会把半截数据当成下一条响应」。

断言口径：只判「有没有明确收尾」——返回、回 502、或者把收到的部分原样转完。
不判具体错误文案，那些是日志，不是协议。
"""
import asyncio

import pytest

import weaknet as W
from support import run_async

HEAD = b"HTTP/1.1 200 OK\r\n"


@pytest.fixture(autouse=True)
def _isolate_engine_state():
    """直接调转发函数，不走 engine 夹具：参数与 ctx 登记都要自己收尾。

    漏了这一步，注入参数（down_kbps / timeout_pct）和残留 ctx 会留给后面的
    用例，表现为「单独跑绿、全量跑红」。
    """
    prof = dict(W.G.profile)
    gen, wake = W.G.gen, W.G.wake
    ctxs, active = set(W.G.contexts), set(W.G.active)
    yield
    W.G.profile.clear()
    W.G.profile.update(prof)
    W.G.gen, W.G.wake = gen, wake
    W.G.contexts.clear()
    W.G.contexts.update(ctxs)
    W.G.active.clear()
    W.G.active.update(active)


# ---------------------------------------------------------------- 测试替身

class FakeReader:
    """预置字节流：`lines` 供 readline()，`chunks` 供 read()，取完即 EOF。"""

    def __init__(self, lines=(), chunks=()):
        self.lines = list(lines)
        self.chunks = list(chunks)

    async def readline(self):
        return self.lines.pop(0) if self.lines else b""

    async def read(self, n):
        if not self.chunks:
            return b""
        return self.chunks.pop(0)[:n]


class FakeWriter:
    """只实现 DelayLine / 转发路径用到的那几个方法。

    `fail_on` 命中即抛 ConnectionResetError：模拟「对端已经断了，这一写才炸」。
    真实 socket 上这取决于 RST 什么时候到，测试里必须可控。
    """

    def __init__(self, fail_on=None, close_raises=False):
        self.chunks = []
        self.fail_on = fail_on
        self.close_raises = close_raises
        self.closed = False
        self.write_calls = 0

    def write(self, b):
        self.write_calls += 1
        if self.fail_on is not None and self.fail_on in b:
            raise ConnectionResetError("对端已断开")
        self.chunks.append(bytes(b))

    async def drain(self):
        pass

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True
        if self.close_raises:
            raise OSError("close 失败")

    @property
    def data(self):
        return b"".join(self.chunks)


def _ctx():
    c = W.ConnCtx("测试连接")
    c.prof = W.BYPASS_PROFILE
    return c


def _run_relay(target, headers, s_lines=(), s_chunks=(), c_lines=(),
               c_chunks=(), s_writer=None, c_writer=None, method="GET",
               version="HTTP/1.1"):
    """跑一次转发，返回 (客户端写到的字节, 上游 writer)。"""
    cw = c_writer or FakeWriter()
    sw = s_writer or FakeWriter()

    async def go():
        await W.http_keepalive_relay(
            _ctx(), FakeReader(c_lines, c_chunks), cw,
            FakeReader(s_lines, s_chunks), sw,
            W.BYPASS_PROFILE, method, target, headers, version)
        return cw

    return run_async(go()), sw


def _ok_head(n):
    return [HEAD, b"Content-Length: %d\r\n" % n, b"\r\n"]


# ---------------------------------------------------------------- 上行请求体
# `_forward_req_body` 的边界：客户端在正文中途断开必须抛 ConnectionError，
# 由调用方回 502 并关连接；把半截正文当请求继续读，整条连接就错位了。

def test_chunked_upload_is_forwarded_verbatim():
    """分块上传（含 trailer）必须原样转给上游，一个字节都不能改。"""
    up = FakeWriter()
    c = FakeReader(lines=[b"4\r\n", b"\r\n", b"0\r\n", b"\r\n"],
                   chunks=[b"abcd"])
    run_async(W._forward_req_body(
        c, up, [b"Transfer-Encoding: chunked\r\n"], _ctx()))
    assert up.data == b"4\r\nabcd\r\n0\r\n\r\n", up.data


def test_chunked_upload_without_trailer_end_is_accepted():
    """上游已经拿到结尾 0 块，trailer 读到 EOF 就算结束，不该报错。"""
    up = FakeWriter()
    c = FakeReader(lines=[b"0\r\n"])
    run_async(W._forward_req_body(
        c, up, [b"Transfer-Encoding: chunked\r\n"], _ctx()))
    assert up.data == b"0\r\n", up.data


def test_chunked_upload_raises_when_client_drops_at_chunk_header():
    c = FakeReader()
    with pytest.raises(ConnectionError):
        run_async(W._forward_req_body(
            c, FakeWriter(), [b"Transfer-Encoding: chunked\r\n"], _ctx()))


def test_chunked_upload_raises_on_bad_chunk_size():
    """chunk 长度不是十六进制：不能再猜，直接判连接不可用。"""
    c = FakeReader(lines=[b"zz\r\n"])
    with pytest.raises(ConnectionError) as ei:
        run_async(W._forward_req_body(
            c, FakeWriter(), [b"Transfer-Encoding: chunked\r\n"], _ctx()))
    assert "chunk size" in str(ei.value), ei.value


def test_chunked_upload_raises_when_chunk_data_short():
    c = FakeReader(lines=[b"4\r\n"])          # 声明 4 字节，一个都没来
    with pytest.raises(ConnectionError):
        run_async(W._forward_req_body(
            c, FakeWriter(), [b"Transfer-Encoding: chunked\r\n"], _ctx()))


def test_chunked_upload_raises_when_crlf_missing():
    c = FakeReader(lines=[b"4\r\n"], chunks=[b"abcd"])
    with pytest.raises(ConnectionError) as ei:
        run_async(W._forward_req_body(
            c, FakeWriter(), [b"Transfer-Encoding: chunked\r\n"], _ctx()))
    assert "chunk data" in str(ei.value), ei.value


def test_content_length_upload_is_forwarded():
    up = FakeWriter()
    c = FakeReader(chunks=[b"12345678"])
    run_async(W._forward_req_body(c, up, [b"Content-Length: 8\r\n"], _ctx()))
    assert up.data == b"12345678", up.data


def test_content_length_upload_raises_when_short():
    c = FakeReader(chunks=[b"123"])
    with pytest.raises(ConnectionError):
        run_async(W._forward_req_body(
            c, FakeWriter(), [b"Content-Length: 8\r\n"], _ctx()))


def test_invalid_content_length_is_treated_as_no_body():
    """定界校验已把非法 CL 挡成 400；万一漏到这一层，宁可当无体也不能瞎读。"""
    up = FakeWriter()
    run_async(W._forward_req_body(
        FakeReader(), up, [b"Content-Length: abc\r\n"], _ctx()))
    assert up.data == b"", up.data


def test_non_chunked_te_forwards_nothing():
    """`Transfer-Encoding: gzip` 没有可用的长度边界，转发层不做猜测。"""
    up = FakeWriter()
    run_async(W._forward_req_body(
        FakeReader(), up, [b"Transfer-Encoding: gzip\r\n"], _ctx()))
    assert up.data == b"", up.data


# ---------------------------------------------------------------- 坏上游响应
# 共同点：上游不按 RFC 给完整报文时，代理必须收尾（返回 / 关连接），
# 不能挂在那儿等下一条永远不会到的数据。

def test_bad_status_line_falls_back_to_eof_framing():
    """状态行解析不了：按无长度边界处理，把收到的原样转完再关。"""
    cw, _ = _run_relay("http://192.0.2.10:8080/x", [],
                       s_lines=[b"HTTP/1.1 XYZ Nope\r\n", b"\r\n"],
                       s_chunks=[b"tail"])
    assert cw.data.startswith(b"HTTP/1.1 XYZ Nope"), cw.data
    assert cw.data.endswith(b"tail"), cw.data


def test_truncated_content_length_body_stops_quietly():
    cw, _ = _run_relay("http://192.0.2.10:8080/x", [],
                       s_lines=_ok_head(100), s_chunks=[b"x" * 10])
    assert cw.data == HEAD + b"Content-Length: 100\r\n\r\n" + b"x" * 10, cw.data


def test_bad_chunk_size_stops_the_response():
    cw, _ = _run_relay(
        "http://192.0.2.10:8080/x", [],
        s_lines=[HEAD, b"Transfer-Encoding: chunked\r\n", b"\r\n", b"zz\r\n"])
    assert cw.data.endswith(b"zz\r\n"), cw.data


def test_truncated_chunk_body_stops_the_response():
    cw, _ = _run_relay(
        "http://192.0.2.10:8080/x", [],
        s_lines=[HEAD, b"Transfer-Encoding: chunked\r\n", b"\r\n", b"64\r\n"],
        s_chunks=[b"x" * 10])
    assert cw.data.endswith(b"x" * 10), cw.data


def test_chunk_trailer_eof_stops_the_response():
    cw, _ = _run_relay(
        "http://192.0.2.10:8080/x", [],
        s_lines=[HEAD, b"Transfer-Encoding: chunked\r\n", b"\r\n", b"0\r\n"])
    assert cw.data.endswith(b"0\r\n"), cw.data


def test_missing_chunk_crlf_stops_the_response():
    cw, _ = _run_relay(
        "http://192.0.2.10:8080/x", [],
        s_lines=[HEAD, b"Transfer-Encoding: chunked\r\n", b"\r\n", b"4\r\n"],
        s_chunks=[b"abcd"])
    assert cw.data.endswith(b"abcd"), cw.data


def test_upstream_close_error_is_swallowed():
    """上游连接关不掉只是资源晚一点回收，不能把已经转完的响应变成异常。"""
    cw, _ = _run_relay("http://192.0.2.10:8080/x", [],
                       s_lines=[HEAD, b"\r\n"], s_chunks=[b"bye"],
                       s_writer=FakeWriter(close_raises=True))
    assert cw.data.endswith(b"bye"), cw.data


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
    real_nap = W.nap
    calls = []

    async def instant(seconds, gen):
        calls.append(seconds)
        return False

    W.nap = instant
    W.G.profile["timeout_pct"] = 100
    try:
        cw, _ = _run_relay(
            "http://192.0.2.10:8080/x", [], s_lines=_ok_head(2) + _ok_head(2),
            s_chunks=[b"ok", b"ok"],
            c_lines=[b"GET http://192.0.2.10:8080/y HTTP/1.1\r\n",
                     b"Host: 192.0.2.10\r\n", b"\r\n"])
    finally:
        W.nap = real_nap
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
