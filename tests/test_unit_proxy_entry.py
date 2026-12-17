# -*- coding: utf-8 -*-
"""代理入口 `handle_proxy` 的早退与拒绝路径。

这些分支全都在「第一个字节还没读全」或「还没连上游」的位置：客户端连上就
不发、请求头读到一半断、请求头超限、目标被策略拒、上游连不上。它们平时不
出现在日志里，但每一条都对应一个真实场景（App 切后台、扫描器探测、用户
填错代理端口），而且都必须**把连接收干净** —— 漏一条就是 fd 泄漏。

用假 reader/writer 直接调：真连接要复现「读到一半断」得靠时序，稳定性差；
这里要判的是「早退路径有没有走完 cleanup」，不是网络时序。
"""
import pytest

pytestmark = pytest.mark.unit

import weaknet as W
import wn_scope as SC
from support import run_async

HEAD_OK = [b"GET http://example.invalid/x HTTP/1.1\r\n", b"Host: x\r\n",
           b"\r\n"]


@pytest.fixture(autouse=True)
def _isolate_engine_state():
    """这些用例直接调 handle_proxy，不走 engine 夹具，得自己收尾。

    漏了这一步，`timeout_pct=100` 之类的注入会留给后面的用例 —— 表现是
    「单独跑绿、全量跑红」，而且红在完全无关的文件里。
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


class FakeReader:
    """预置行；`boom_at` 指定第几行读取时抛连接错误（0 起）。"""

    def __init__(self, lines=(), boom_at=None):
        self.lines = list(lines)
        self.boom_at = boom_at
        self.reads = 0

    async def readline(self):
        i = self.reads
        self.reads += 1
        if self.boom_at is not None and i >= self.boom_at:
            raise ConnectionResetError("客户端断开")
        return self.lines.pop(0) if self.lines else b""

    async def read(self, n):
        return b""


class FakeWriter:
    def __init__(self, fail_on=None):
        self.chunks = []
        self.fail_on = fail_on
        self.closed = False

    def get_extra_info(self, name, default=None):
        return default

    def write(self, b):
        if self.fail_on is not None and self.fail_on in b:
            raise ConnectionResetError("客户端已断开")
        self.chunks.append(bytes(b))

    async def drain(self):
        pass

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True

    @property
    def data(self):
        return b"".join(self.chunks)


def _call(reader, writer):
    run_async(W.handle_proxy(reader, writer))
    return writer


def _assert_cleaned(writer):
    """每条早退路径都必须：客户端 socket 关掉、活跃连接计数归零。"""
    assert writer.closed is True
    assert W.G.conns_active == 0, W.G.conns_active


# ---------------------------------------------------------------- 读不到请求

def test_client_closes_before_request_line():
    w = _call(FakeReader(), FakeWriter())
    assert w.data == b""
    _assert_cleaned(w)


def test_request_line_read_error_is_swallowed():
    """客户端连上就 reset（App 切后台很常见）：不该冒异常，也不该占着连接。"""
    w = _call(FakeReader(boom_at=0), FakeWriter())
    assert w.data == b""
    _assert_cleaned(w)


def test_header_read_error_is_swallowed():
    """请求行读到了、头读到一半断了：同样只收尾。"""
    w = _call(FakeReader([HEAD_OK[0]], boom_at=1), FakeWriter())
    assert w.data == b""
    _assert_cleaned(w)


def test_oversized_headers_get_431():
    """请求头超限要明确回 431 再断，不能静默丢弃（客户端只看到超时）。"""
    big = b"X-Pad: " + b"a" * (W.MAX_HEADER_BYTES + 1) + b"\r\n"
    w = _call(FakeReader([HEAD_OK[0], big, b"\r\n"]), FakeWriter())
    assert w.data.startswith(b"HTTP/1.1 431"), w.data
    _assert_cleaned(w)


def test_oversized_headers_ignores_dead_client():
    big = b"X-Pad: " + b"a" * (W.MAX_HEADER_BYTES + 1) + b"\r\n"
    w = _call(FakeReader([HEAD_OK[0], big, b"\r\n"]),
              FakeWriter(fail_on=b"431"))
    assert w.data == b"", w.data
    _assert_cleaned(w)


# ---------------------------------------------------------------- 故障注入

def test_blackhole_that_never_ends_closes_connection():
    """黑洞注入没被打断（真等满 600s）：这条连接收尾，不能继续往上连。"""
    real_nap = SC.nap

    async def instant(seconds, gen):
        return False

    W.G.profile["timeout_pct"] = 100
    SC.nap = instant
    try:
        w = _call(FakeReader(HEAD_OK), FakeWriter())
    finally:
        SC.nap = real_nap
    assert w.data == b"", w.data
    _assert_cleaned(w)


# ---------------------------------------------------------------- 目标拒绝

def test_connect_with_empty_host_is_dropped():
    """`CONNECT :443` 解析不出主机：直接丢，不能拿空主机去连。"""
    w = _call(FakeReader([b"CONNECT :443 HTTP/1.1\r\n", b"\r\n"]), FakeWriter())
    assert w.data == b"", w.data
    _assert_cleaned(w)


def test_connect_to_control_port_ignores_dead_client():
    w = _call(FakeReader([b"CONNECT 127.0.0.1:8899 HTTP/1.1\r\n", b"\r\n"]),
              FakeWriter(fail_on=b"403"))
    assert w.data == b"", w.data
    _assert_cleaned(w)


def test_connect_upstream_failure_ignores_dead_client():
    port = _dead_port()
    w = _call(FakeReader([b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n" % port, b"\r\n"]),
              FakeWriter(fail_on=b"502"))
    assert w.data == b"", w.data
    _assert_cleaned(w)


def test_http_target_to_control_port_ignores_dead_client():
    w = _call(FakeReader([b"GET http://127.0.0.1:8899/x HTTP/1.1\r\n", b"\r\n"]),
              FakeWriter(fail_on=b"403"))
    assert w.data == b"", w.data
    _assert_cleaned(w)


def _dead_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
