# -*- coding: utf-8 -*-
"""明文 keep-alive 转发的异常面（上行请求体 / 坏上游响应）。

真源站那一路（复用、重连、逐请求注入）由 `test_integration_keepalive.py` 覆盖；
写失败、第二条请求与端口黑名单在 `test_unit_keepalive_relay_recovery.py`。
三组共用 `tests/_keepalive_relay_support.py` 的替身与状态复位。

断言口径：只判「有没有明确收尾」——返回、回 502、或者把收到的部分原样转完。
不判具体错误文案，那些是日志，不是协议。
"""

import pytest

pytestmark = pytest.mark.unit

import weaknet as W
from support import run_async
from _keepalive_relay_support import (  # noqa: F401,E402
    HEAD, FakeReader, FakeWriter, _ctx, _isolate_engine_state, _ok_head,
    _run_relay,
)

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
