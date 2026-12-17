# -*- coding: utf-8 -*-
"""控制接口的请求解析：`read_http_request` 的每一条拒绝理由。

为什么逐条钉死：这层是**所有**控制接口的入口（/api/status、/api/profile、
/api/share…），它多放行一条畸形请求，后面每个 handler 都要各自防一遍；它把
合法请求误拒，界面就会莫名其妙地「接口 400」。状态码本身也是契约 ——
413 与 400 的区分决定了调用方该改参数还是改报文。
"""
import asyncio

import pytest

pytestmark = pytest.mark.unit

import weaknet as W
from support import run_async


def _reader(data=b"", eof=True, limit=64 * 1024):
    """预填数据的 StreamReader；limit 决定 readuntil 什么时候报 LimitOverrun。"""
    r = asyncio.StreamReader(limit=limit)
    if data:
        r.feed_data(data)
    if eof:
        r.feed_eof()
    return r


def _read(data, max_body=1024, header_timeout=5.0, body_timeout=5.0, **kw):
    # StreamReader 必须在事件循环里建：3.10 的 __init__ 会去取「当前循环」，
    # 在协程外建会抛 RuntimeError: There is no current event loop
    async def go():
        return await W.read_http_request(
            _reader(data, **kw), max_body,
            header_timeout=header_timeout, body_timeout=body_timeout)
    return run_async(go())


def _code(data, **kw):
    """跑一次解析，返回 HttpError.code；没抛就返回 None。"""
    try:
        _read(data, **kw)
        return None
    except W.HttpError as e:
        return e.code


# ---------------------------------------------------------------- 正常路径

def test_parses_method_path_headers_body():
    """基本形状：方法大写、path 去掉查询串、头名小写、正文按 CL 读。"""
    method, path, headers, body = _read(
        b"post /api/x?y=1 HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\n\r\nhello")
    assert method == "POST", method
    assert path == "/api/x", path
    assert headers["host"] == "a", headers
    assert body == b"hello", body


def test_repeated_header_is_joined_except_content_length():
    """重复头合并成逗号串；重复的 Content-Length 是歧义来源，必须拒。"""
    _m, _p, headers, _b = _read(
        b"GET / HTTP/1.1\r\nX-A: 1\r\nX-A: 2\r\n\r\n")
    assert headers["x-a"] == "1, 2", headers
    assert _code(b"GET / HTTP/1.1\r\nContent-Length: 1\r\n"
                 b"Content-Length: 1\r\n\r\nx") == 400


# ---------------------------------------------------------------- 头部读取

def test_empty_connection_is_400():
    """对端直接关连接（读到 EOF 还没见空行）：400，不是 500。"""
    assert _code(b"") == 400


def test_header_timeout_is_408():
    """只发了个请求行就晾着：408，让调用方知道是超时而不是报文错。

    必须保持连接打开（不 feed_eof）：给了 EOF 会走 IncompleteReadError → 400，
    那是「对端主动断开」，与「对端还在但不发」是两回事。
    """
    assert _code(b"GET / HTTP/1.1\r\n", header_timeout=0.02, eof=False) == 408


def test_header_over_limit_is_431():
    """单行超过 reader 上限：431（请求头过大），而不是当成坏请求。"""
    assert _code(b"GET /" + b"a" * 200 + b" HTTP/1.1\r\n\r\n", limit=128) == 431


def test_header_bytes_over_limit_is_431():
    """行数不多但总量超 16KB：同样 431。"""
    big = b"X-Big: " + b"a" * (W.MAX_HEADER_BYTES + 10) + b"\r\n"
    assert _code(b"GET / HTTP/1.1\r\n" + big + b"\r\n") == 431


def test_too_many_header_lines_is_431():
    """十万行空头：只限字节挡不住，必须单独限行数。"""
    many = b"".join(b"X-%d: 1\r\n" % i for i in range(W.MAX_HEADER_LINES + 2))
    assert _code(b"GET / HTTP/1.1\r\n" + many + b"\r\n") == 431


# ---------------------------------------------------------------- 请求行

def test_only_blank_line_is_400():
    """整段只有空行：400。"""
    assert _code(b"\r\n\r\n") == 400


def test_request_line_without_target_is_400():
    """只有一个 token 的请求行：400（连目标都没有，没法路由）。"""
    assert _code(b"GET\r\n\r\n") == 400


# ---------------------------------------------------------------- 头部格式

def test_header_without_colon_is_400():
    """没有冒号的行不是头：400，不猜它是哪个字段。"""
    assert _code(b"GET / HTTP/1.1\r\nBadHeader\r\n\r\n") == 400


def test_chunked_body_is_rejected():
    """chunked 请求体明确不支持：400。

    猜长度比拒绝更危险 —— 猜错就把两个请求粘成一个转发出去。
    """
    assert _code(b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n") == 400


def test_non_numeric_content_length_is_400():
    """Content-Length 不是十进制数（含负数）：400。"""
    assert _code(b"POST / HTTP/1.1\r\nContent-Length: abc\r\n\r\n") == 400
    assert _code(b"POST / HTTP/1.1\r\nContent-Length: -1\r\n\r\n") == 400


# ---------------------------------------------------------------- 正文

def test_body_over_limit_is_413():
    """正文超过该接口的上限：413（不是 400 —— 报文合法，只是太大）。"""
    assert _code(b"POST / HTTP/1.1\r\nContent-Length: 9999\r\n\r\n",
                 max_body=1024) == 413


def test_incomplete_body_is_400():
    """声明 10 字节只给了 3 字节就断：400。"""
    assert _code(b"POST / HTTP/1.1\r\nContent-Length: 10\r\n\r\nabc") == 400


def test_body_timeout_is_408():
    """正文迟迟不到：408（连接保持打开，见上一条的超时/断开区别）。"""
    assert _code(b"POST / HTTP/1.1\r\nContent-Length: 10\r\n\r\n",
                 body_timeout=0.02, eof=False) == 408


def test_no_body_when_length_absent():
    """没有 Content-Length 就是无体请求，不读也不等。"""
    _m, _p, _h, body = _read(b"GET / HTTP/1.1\r\nHost: a\r\n\r\n")
    assert body == b""


def test_error_carries_message():
    """HttpError 要带可读原因：handler 直接把它回给调用方。"""
    with pytest.raises(W.HttpError) as ei:
        _read(b"POST / HTTP/1.1\r\nContent-Length: 9999\r\n\r\n", max_body=16)
    assert ei.value.code == 413
    assert "large" in ei.value.msg
