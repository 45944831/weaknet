# -*- coding: utf-8 -*-
"""明文代理 keep-alive：连接复用 / 重连 / 安全边界。

判**代理有没有做该做的事**（复用 / 重连 / 拒绝），不判时序精确值 ——
时序只给下界，避免 CI 机器慢一点就红。

下行注入与关闭语义在 `test_integration_keepalive_inject.py`；异常字节流
（坏上游、坏请求体）由 `test_unit_keepalive_relay*.py` 覆盖。
共享连接辅助在 `tests/_keepalive_support.py`。
"""

import pytest

pytestmark = pytest.mark.integration

from support import HttpReader, send_plain
from _keepalive_support import _free_port, _get, _host_of, _open  # noqa: F401,E402

# ---------------------------------------------------------------- 连接复用

def test_client_keepalive_reuses_one_upstream_connection(engine, http_origin):
    """一条客户端连接上三个请求，上游只应建一条连接。

    每个请求都新开上游的话：客户端看到的是「keep-alive 没生效」，
    源站看到的是三倍连接数，弱网下的握手开销也被算进每一次请求。
    """
    http_origin.reset()
    s = _open(engine)
    try:
        rd = HttpReader(s)
        for i in range(3):
            status, _h, body = _get(s, rd, http_origin, "/cl?n=4")
            assert status == 200, "第 %d 个请求返回 %s" % (i + 1, status)
            assert len(body) == 4096, "第 %d 个请求正文 %d 字节" % (i + 1, len(body))
    finally:
        s.close()
    assert http_origin.state["requests"] == 3, http_origin.state
    assert len(http_origin.state["conns"]) == 1, \
        "上游建了 %d 条连接（端口 %s）：keep-alive 没复用" % (
            len(http_origin.state["conns"]), list(http_origin.state["conns"]))


def test_chunked_response_is_forwarded_intact(engine, http_origin):
    """chunked 响应要按分帧透传，正文一个字节都不能少。

    以前这条路径按 Content-Length 读正文，chunked 响应会被当成「没有正文」
    直接返回空 —— 客户端拿到 200 却什么都没收到。
    """
    s = _open(engine)
    try:
        status, headers, body = _get(s, HttpReader(s), http_origin, "/chunked")
    finally:
        s.close()
    assert status == 200, status
    assert "chunked" in headers.get("transfer-encoding", ""), headers
    assert body == b"aaaa" + b"bbbbbb" + b"c" * 100, \
        "chunked 正文被改动：%r" % (body[:40],)


def test_post_with_body_is_echoed_back(engine, http_origin):
    """带体 POST 走单请求分支，正文与回声都要完整。"""
    payload = b"hello-post-body"
    s = _open(engine)
    try:
        send_plain(s, "POST", http_origin.url("/echo"),
                   _host_of(http_origin), body=payload)
        status, _h, body = HttpReader(s).response()
    finally:
        s.close()
    assert status == 200, status
    assert body == payload, "回声不一致：%r" % (body[:40],)

# ---------------------------------------------------------------- 重连

def test_upstream_close_is_reconnected_transparently(engine, http_origin):
    """上游主动 Connection: close 后，同一条客户端连接应能继续发请求。

    不重连的话客户端会收到 EOF，表现成「偶发连接被重置」—— 用户只会觉得
    网络不稳，根本不会想到是代理把上游的关闭透传了出来。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, body1 = _get(s, rd, http_origin, "/close")
        assert status1 == 200, status1
        assert body1 == b"bye", body1
        status2, _h2, body2 = _get(s, rd, http_origin, "/cl?n=2")
    finally:
        s.close()
    assert status2 == 200, "上游关闭后第二个请求返回 %s" % (status2,)
    assert len(body2) == 2048, len(body2)


def test_second_request_to_other_host_reconnects(engine, http_origin):
    """同一条连接上换目标主机，必须重连到新目标。

    复用旧上游的话请求会被发到上一个站点 —— 这是数据串台的级别，
    不只是慢。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        # localhost 与 127.0.0.1 是同一台机器但目标元组不同，正好触发重连分支
        status2, _h2, body2 = _get(s, rd, http_origin, "/cl?n=3", host="localhost")
    finally:
        s.close()
    assert status1 == 200, status1
    assert status2 == 200, status2
    assert len(body2) == 3072, "换目标后正文 %d 字节（应为 3072）" % len(body2)


def test_unreachable_upstream_on_second_request_returns_502(engine, http_origin):
    """第二个请求打向没人监听的端口：回 502，而不是静默断开。

    静默断开时客户端只看到连接没了，分不清是「目标挂了」还是「代理崩了」。
    """
    dead = _free_port()
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        send_plain(s, "GET", "http://127.0.0.1:%d/x" % dead,
                   "127.0.0.1:%d" % dead)
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 502, status2
    assert body2 == b"", body2

# ---------------------------------------------------------------- 安全边界

def test_second_request_to_control_port_is_refused(engine, http_origin):
    """同一连接上的第二个请求不许打到控制口。

    只在首个请求上做目标校验的话，客户端先请求一个正常站点、再在同一连接上
    发 `GET http://127.0.0.1:8899/api/...`，就能绕过「不许打本机控制口」——
    而绑 0.0.0.0 时代理对整个网段开放，等于把管理面暴露出去。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        send_plain(s, "GET", "http://127.0.0.1:%d/api/status" % engine.ctrl_port,
                   "127.0.0.1:%d" % engine.ctrl_port)
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 403, "第二个请求打控制口得到 %s（应为 403）" % (status2,)
    assert body2 == b"", "403 不该带正文：%r" % (body2[:40],)


def test_second_request_with_bad_framing_gets_400(engine, http_origin):
    """定界不合法的第二个请求回 400，不能原样放行。

    长度不明的报文放进上游，上游只能按自己的猜测切分，剩下的字节会被当成
    下一个请求 —— 请求走私的经典前提。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        send_plain(s, "POST", http_origin.url("/echo"), _host_of(http_origin),
                   extra=["Content-Length: abc"])
        status2, _h2, _b2 = rd.response()
    finally:
        s.close()
    assert status2 == 400, "非法 Content-Length 得到 %s（应为 400）" % (status2,)
