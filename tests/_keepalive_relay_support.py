# -*- coding: utf-8 -*-
"""keep-alive 转发异常面用例的共享替身与状态复位。

从 `tests/test_unit_keepalive_relay.py` 原样搬出，函数体未改。

为什么替身单放一处
------------------
两组用例（上行/坏响应、写失败/第二条/黑名单）用的是同一套 FakeReader/
FakeWriter 与 `_run_relay` 驱动器。替身本身不是被测对象，放进单独模块后
用例文件里只剩「喂什么字节、期望什么收尾」，读起来是一眼能扫完的表格。
"""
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
