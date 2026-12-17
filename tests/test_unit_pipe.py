# -*- coding: utf-8 -*-
"""隧道数据面：`pipe` 的计数与直通、`run_tunnel` 的半关闭、空闲回收。

`pipe` 是双向转发的唯一实现（CONNECT 隧道与共享传输都走它）。它出错的方式
不是抛异常，而是**数据悄悄少一截**或者**直通连接被当成接管连接限速**——
两种都不会在界面上报错，只会让测出来的数据不对。
"""
import asyncio

import pytest

pytestmark = pytest.mark.unit

import weaknet as W
import wn_loops as L
from support import run_async


class FakeReader:
    def __init__(self, chunks=(), exc=None):
        self.chunks = list(chunks)
        self.exc = exc

    async def read(self, n):
        if self.exc is not None:
            raise self.exc
        return self.chunks.pop(0) if self.chunks else b""


class FakeWriter:
    def __init__(self, eof_exc=None):
        self.buf = bytearray()
        self.eof_exc = eof_exc

    def write(self, data):
        self.buf += data

    async def drain(self):
        pass

    def write_eof(self):
        if self.eof_exc:
            raise self.eof_exc

    def is_closing(self):
        return False

    def close(self):
        pass


def _ctx(fixed=False):
    c = W.ConnCtx("测试连接")
    c.fixed = fixed
    c.prof = W.BYPASS_PROFILE
    return c


@pytest.fixture(autouse=True)
def _clean_state():
    W.G.bytes_up = 0
    W.G.bytes_down = 0
    W.G.bytes_bypass = 0
    W.G.bucket_up = None
    W.G.bucket_down = None
    W.G.gen = 0
    W.G.profile.clear()
    W.G.profile.update(W.default_profile())
    yield
    W.G.bucket_up = None
    W.G.bucket_down = None
    W.G.contexts.clear()


# ---------------------------------------------------------------- 计数

def test_pipe_copies_bytes_and_counts_up():
    """上行数据要原样送达并按方向记账。"""
    wr = FakeWriter()
    run_async(W.pipe(FakeReader([b"abc", b"de"]), wr, W.G.profile, "up", _ctx()))
    assert bytes(wr.buf) == b"abcde"
    assert W.G.bytes_up == 5
    assert W.G.bytes_down == 0, "上行数据被记成了下行"


def test_pipe_counts_down_separately():
    wr = FakeWriter()
    run_async(W.pipe(FakeReader([b"1234"]), wr, W.G.profile, "down", _ctx()))
    assert W.G.bytes_down == 4
    assert W.G.bytes_up == 0


def test_pipe_bypass_is_not_counted_as_weaknet_traffic():
    """直通流量单独记：混进弱网统计会让报告里的占比全错。"""
    wr = FakeWriter()
    run_async(W.pipe(FakeReader([b"xyz"]), wr, W.G.profile, "up", _ctx(fixed=True)))
    assert bytes(wr.buf) == b"xyz", "直通也要原样转发"
    assert W.G.bytes_bypass == 3
    assert W.G.bytes_up == 0


# ---------------------------------------------------------------- 异常

def test_pipe_returns_quietly_when_client_resets():
    """客户端 RST：安静返回，不把异常带进任务（否则日志里全是栈）。"""
    run_async(W.pipe(FakeReader(exc=ConnectionError("RST")), FakeWriter(),
                     W.G.profile, "up", _ctx()))


def test_pipe_raises_abort_on_simulated_disconnect():
    """disconnect_pct=100：抛 Abort，由 run_tunnel 拆掉整条连接。"""
    W.G.profile["disconnect_pct"] = 100
    with pytest.raises(W.Abort):
        run_async(W.pipe(FakeReader([b"data"]), FakeWriter(),
                         W.G.profile, "down", _ctx()))


def test_pipe_works_without_global_bucket():
    """服务未初始化（G.bucket_up 为 None）：用临时桶兜底，不崩。"""
    W.G.bucket_up = None
    W.G.profile["up_kbps"] = 0
    wr = FakeWriter()
    run_async(W.pipe(FakeReader([b"ok"]), wr, W.G.profile, "up", _ctx()))
    assert bytes(wr.buf) == b"ok"


# ---------------------------------------------------------------- 半关闭

def test_run_tunnel_keeps_other_direction_after_one_eof():
    """一端 EOF 只代表这个方向发完了：另一个方向必须继续跑到 EOF。

    早期实现 FIRST_COMPLETED 后直接 cancel 另一端，客户端一发完请求就半关闭
    （curl / 带 body 的 POST 都会这样）时响应会被整条砍掉。
    """
    ctx = _ctx()
    up_rd = FakeReader([])                    # 客户端方向立刻 EOF
    up_wr = FakeWriter()
    down_rd = FakeReader([b"resp"])
    down_wr = FakeWriter()
    run_async(W.run_tunnel(ctx, up_rd, up_wr, down_rd, down_wr, W.G.profile))
    assert bytes(down_wr.buf) == b"resp", "半关闭之后响应被砍掉了"


def test_run_tunnel_tolerates_write_eof_failure():
    """对端已经关了：write_eof 抛异常只吞掉，不能把整条隧道拆了。"""
    ctx = _ctx()
    up_rd = FakeReader([])
    up_wr = FakeWriter(eof_exc=OSError("对端已关闭"))
    down_rd = FakeReader([b"still-here"])
    down_wr = FakeWriter()
    run_async(W.run_tunnel(ctx, up_rd, up_wr, down_rd, down_wr, W.G.profile))
    assert bytes(down_wr.buf) == b"still-here"


# ---------------------------------------------------------------- 空闲回收

def test_idle_reap_closes_stale_connection(monkeypatch):
    """超过 TUNNEL_IDLE_SEC 没有任何数据：拆掉并从回收集合里摘除。

    不回收的话，客户端发个请求行就晾着的连接会一直占着 ctx/writer/active，
    Android 端有 300s cleanup，Windows 端原来没有对应物。
    """
    monkeypatch.setattr(L, "IDLE_REAP_INTERVAL", 0.01)
    monkeypatch.setattr(L, "TUNNEL_IDLE_SEC", 0)
    ctx = _ctx()
    ctx.last_active = 0                    # 很久以前

    async def go():
        t = asyncio.ensure_future(W.idle_reap_loop())
        await asyncio.sleep(0.08)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    run_async(go())
    assert ctx not in W.G.contexts, "空闲连接没被回收"


def test_idle_reap_survives_abort_error(monkeypatch):
    """拆某条连接时抛异常：跳过它继续扫，不能让整个回收循环死掉。"""
    monkeypatch.setattr(L, "IDLE_REAP_INTERVAL", 0.01)
    monkeypatch.setattr(L, "TUNNEL_IDLE_SEC", 0)
    bad = _ctx()
    bad.last_active = 0
    good = _ctx()
    good.last_active = 0

    def boom():
        raise RuntimeError("这条连接拆不掉")
    bad.abort_all = boom

    async def go():
        t = asyncio.ensure_future(W.idle_reap_loop())
        await asyncio.sleep(0.08)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    run_async(go())
    assert good not in W.G.contexts, "一条拆不掉就把后面的都漏了"
