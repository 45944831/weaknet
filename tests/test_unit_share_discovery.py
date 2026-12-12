# -*- coding: utf-8 -*-
"""共享协议：局域网发现。

`_Sock` 是这一节内部的假 socket，只服务发现路径，因此随节保留在本文件。
数据规则在 `test_unit_share.py` 与 `test_unit_share_rules.py`。
"""

import pytest

import weaknet as W
import wn_share as share
from support import run_async

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------- 局域网发现

class _Sock:
    """只够让 create_datagram_endpoint 拒绝它：用来走「监听失败」分支。"""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_bind_discover_gives_up_when_every_port_taken(monkeypatch):
    """整段 UDP 端口都被占：返回空，调用方据此关掉「收听」但仍能广播。"""
    import socket as _s

    def boom(*_a, **_k):
        raise OSError("端口被占")

    monkeypatch.setattr(_s, "socket", boom)
    assert W._bind_discover() == (None, 0)


def test_discovery_loop_without_listen_socket_still_broadcasts(monkeypatch):
    """端口全占时不能整条停掉：别人还得能发现本机。"""
    import asyncio

    sent = []
    monkeypatch.setattr(share, "_bind_discover", lambda: (None, 0))
    monkeypatch.setattr(share, "_broadcast_presence", lambda: sent.append(1))
    bak = W.G.discover_listen
    before = len(W.G.events)

    async def go():
        t = asyncio.create_task(W.discovery_loop())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    try:
        run_async(go())
        # 断言必须在还原之前取：bak 可能是上一条用例留下的 True，
        # 先还原再断言会把「循环确实置了 False」这件事测成顺序依赖。
        after = W.G.discover_listen
    finally:
        W.G.discover_listen = bak
    assert after is False
    assert sent, "没有监听 socket 时也必须继续广播"
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("未能监听" in m for m in msgs), msgs


def test_discovery_loop_survives_endpoint_failure(monkeypatch):
    """UDP 端点建不起来（sock 不可用）：关掉 socket、记一条，循环继续。"""
    import asyncio

    sock = _Sock()
    monkeypatch.setattr(share, "_bind_discover", lambda: (sock, 12345))
    monkeypatch.setattr(share, "_broadcast_presence", lambda: None)
    bak = W.G.discover_listen
    before = len(W.G.events)

    async def go():
        t = asyncio.create_task(W.discovery_loop())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    try:
        run_async(go())
        after = W.G.discover_listen
    finally:
        W.G.discover_listen = bak
    assert sock.closed is True, "建端点失败必须把 socket 关掉，否则端口一直被占"
    assert after is False
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("未能监听" in m for m in msgs), msgs


def test_discovery_loop_logs_broadcast_failure(monkeypatch):
    """广播发不出去（没有网卡 / 被防火墙拦）：记一条，别让循环退出。"""
    import asyncio

    calls = []

    def boom():
        calls.append(1)
        raise OSError("网络不可达")

    monkeypatch.setattr(share, "_bind_discover", lambda: (None, 0))
    monkeypatch.setattr(share, "_broadcast_presence", boom)
    before = len(W.G.events)

    async def go():
        t = asyncio.create_task(W.discovery_loop())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    run_async(go())
    assert calls, "广播根本没被调用"
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("广播失败" in m for m in msgs), msgs
