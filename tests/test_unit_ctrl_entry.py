# -*- coding: utf-8 -*-
"""控制口 `handle_ctrl` 的边界：缺 Host、非 API 路径、写回失败。

控制口是本工具唯一的管理面，它的错误路径平时看不到 —— 但每一条都对应
「脚本发错请求」或「客户端提前断开」：
  * 没带 Host（老脚本 / 手搓 telnet）要回 403 并说明原因，不能静默断开；
  * 非 /api/ 路径（浏览器自动请求 favicon）要回普通 404，不是 JSON；
  * 客户端在写回前断开，不能把异常冒到连接层。

用真 StreamReader 喂字节：`read_http_request` 依赖 readuntil / readexactly，
假 reader 反而要重新实现一遍解析语义。
"""
import asyncio

import pytest

pytestmark = pytest.mark.unit

import weaknet as W
import wn_sysproxy
import wn_ctrl_api
from support import run_async


class FakeWriter:
    def __init__(self, drain_raises=False, close_raises=False):
        self.chunks = []
        self.closed = False
        self.drain_raises = drain_raises
        self.close_raises = close_raises

    def get_extra_info(self, name, default=None):
        return default

    def write(self, b):
        self.chunks.append(bytes(b))

    async def drain(self):
        if self.drain_raises:
            raise ConnectionResetError("客户端已断开")

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True
        if self.close_raises:
            raise OSError("close 失败")

    @property
    def data(self):
        return b"".join(self.chunks)


@pytest.fixture(autouse=True)
def _isolate_events():
    """这些用例会真的写事件环，跑完清掉，别污染后面的断言。"""
    before = list(W.G.events)
    yield
    W.G.events.clear()
    W.G.events.extend(before)


def _call(raw, writer=None):
    """把一段原始请求字节喂给控制口处理器，返回 (writer, 事件文案)。"""
    w = writer or FakeWriter()

    async def go():
        r = asyncio.StreamReader()
        r.feed_data(raw)
        r.feed_eof()
        await W.handle_ctrl(r, w)
        return w

    run_async(go())
    return w, [e.get("msg", "") for e in list(W.G.events)]


def test_request_without_host_is_forbidden():
    """HTTP/1.1 没带 Host：回 403，事件里要写明「缺少 Host」。

    浏览器 DNS rebinding 打过来的请求一定带 Host（非回环），这里挡的是
    手搓请求 —— 两种都要留下可区分的原因，否则排查时只有一句 forbidden。
    """
    w, msgs = _call(b"GET /api/status HTTP/1.1\r\n\r\n")
    assert w.data.startswith(b"HTTP/1.1 403"), w.data
    assert any("缺少 Host" in m for m in msgs), msgs


def test_non_api_path_gets_plain_404():
    """浏览器自动请求 /favicon.ico：回普通 404，别用 JSON 内容类型。"""
    w, _ = _call(b"GET /favicon.ico HTTP/1.1\r\nHost: 127.0.0.1:8899\r\n\r\n")
    assert w.data.startswith(b"HTTP/1.1 404"), w.data
    assert b"text/plain" in w.data, w.data


def test_unimplemented_api_path_gets_json_404():
    """/api/ 下未实现的路径必须回 JSON：脚本按 JSON 解析，纯文本会崩。"""
    w, _ = _call(b"GET /api/nope HTTP/1.1\r\nHost: 127.0.0.1:8899\r\n\r\n")
    assert w.data.startswith(b"HTTP/1.1 404"), w.data
    assert b"application/json" in w.data, w.data


def test_write_failure_is_swallowed():
    """客户端在读响应前就断了：drain 抛错只收尾，不往上冒。"""
    w, _ = _call(b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:8899\r\n\r\n",
                 FakeWriter(drain_raises=True))
    assert w.closed is True


def test_close_failure_is_swallowed():
    w, _ = _call(b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:8899\r\n\r\n",
                 FakeWriter(close_raises=True))
    assert w.closed is True


def test_unknown_rejection_reason_still_logs(monkeypatch):
    """兜底文案：Host 看着是回环却仍被判不通过时，reason 不能是空的。

    正常组合下走不到（ctrl_host_ok 与 _ctrl_host_is_loopback 同源），
    这里强制分叉，守住「日志里永远有一句人能看懂的原因」。
    """
    monkeypatch.setattr(wn_ctrl_api, "ctrl_host_ok", lambda _h: False)
    w, msgs = _call(b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:8899\r\n\r\n")
    assert w.data.startswith(b"HTTP/1.1 403"), w.data
    assert any("校验未通过" in m for m in msgs), msgs


# ---------------------------------------------------------------- 系统代理开关

def test_sysproxy_api_reports_success(monkeypatch):
    """接管成功要同时回 ok 和写一条「已开启」事件（顶栏状态靠它）。"""
    monkeypatch.setattr(wn_sysproxy, "set_sysproxy", lambda on: True)
    w = FakeWriter()
    run_async(W._h_sysproxy(w, "POST", b'{"enable":true}'))
    assert w.data.startswith(b"HTTP/1.1 200"), w.data
    assert b'{"ok":true}' in w.data, w.data
    assert any("系统代理已开启" in e["msg"] for e in W.G.events), list(W.G.events)


def test_sysproxy_api_reports_failure(monkeypatch):
    """失败时不能记「已开启」：日志和现实对不上，排查会被带偏。"""
    monkeypatch.setattr(wn_sysproxy, "set_sysproxy", lambda on: False)
    w = FakeWriter()
    run_async(W._h_sysproxy(w, "POST", b'{"enable":false}'))
    assert b'{"ok":false}' in w.data, w.data
    assert any("失败" in e["msg"] for e in W.G.events), list(W.G.events)
