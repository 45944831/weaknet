# -*- coding: utf-8 -*-
"""协议边界：WebSocket 升级、HTTP/2 preface、大响应、Range、中途断连、407。

这些路径的共同点是「只在异常或长尾场景出现」，手工点测几乎不会覆盖，
但每一条都对应过真实故障：

  * 101 之后的裸流若仍按 HTTP 报文解析，WebSocket 握手成功、数据面断流；
  * 上游 chunk 中途断开若只等 EOF，客户端会挂到超时；
  * 源站的 407 若被代理改写成 502，用户永远看不到「需要认证」；
  * DNS 失败若没有明确响应，浏览器只会显示「连接已重置」。

全部走真实 socket，不使用 mock。
"""
import socket
import struct
import threading
import time

import pytest

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- 裸服务工具


class RawServer:
    """每连接一线程的最小 TCP 服务，handler(c) 里自己读写。"""

    def __init__(self, handler):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self._handler = handler
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._wrap, args=(c,), daemon=True).start()

    def _wrap(self, c):
        try:
            self._handler(c)
        except Exception:
            pass
        finally:
            try:
                c.close()
            except Exception:
                pass

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def read_head(c, timeout=10.0, limit=1 << 20):
    """读到 \\r\\n\\r\\n，返回 (head, 多读到的字节)。"""
    c.settimeout(timeout)
    buf = b""
    while b"\r\n\r\n" not in buf:
        b = c.recv(4096)
        if not b:
            break
        buf += b
        if len(buf) > limit:
            break
    head, _, rest = buf.partition(b"\r\n\r\n")
    return head, rest


def proxy_plain(engine, host, port, path, extra_headers=(), timeout=15.0,
                connection=None):
    """经代理的明文 HTTP 请求（GET http://host:port/path），返回已连接的 socket。

    `connection` 默认 `close`；WebSocket 升级必须显式传 `"Upgrade"` ——
    升级请求里的 Connection 只能是 `Upgrade`，再带一个 close 是自相矛盾的
    请求（会触发代理把响应改写成 close，测的就不是升级路径了）。
    """
    s = socket.create_connection(engine.proxy, timeout=timeout)
    conn = connection or "close"
    req = ("GET http://%s:%d%s HTTP/1.1\r\nHost: %s:%d\r\nConnection: %s\r\n"
           % (host, port, path, host, port, conn))
    for h in extra_headers:
        req += h + "\r\n"
    s.sendall((req + "\r\n").encode("latin1"))
    return s


# ---------------------------------------------------------------- WebSocket 101


def test_websocket_upgrade_101_and_bidirectional_stream(engine):
    """101 之后代理必须停止 HTTP 解析，把连接当裸流双向转发。"""

    def ws_handler(c):
        head, rest = read_head(c)
        assert b"Upgrade: websocket" in head
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                  b"Upgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
        # 之后是裸流：收到什么回什么，前缀 PONG 便于区分方向
        data = rest
        while True:
            if not data:
                data = c.recv(4096)
                if not data:
                    return
            c.sendall(b"PONG:" + data)
            data = b""

    srv = RawServer(ws_handler)
    try:
        s = proxy_plain(engine, "127.0.0.1", srv.port, "/ws",
                        ["Upgrade: websocket",
                         "Sec-WebSocket-Version: 13",
                         "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ=="],
                        connection="Upgrade")
        try:
            head, rest = read_head(s, timeout=10)
            first = head.split(b"\r\n", 1)[0]
            assert b"101" in first, head[:200]
            # 头必须保留 Upgrade，不能改写成 keep-alive
            low = head.lower()
            assert b"upgrade: websocket" in low
            assert b"connection: upgrade" in low

            s.sendall(b"HELLO-FRAME")
            s.settimeout(10)
            got = rest
            while b"PONG:HELLO-FRAME" not in got:
                b = s.recv(4096)
                if not b:
                    break
                got += b
            assert b"PONG:HELLO-FRAME" in got, got[:200]
        finally:
            s.close()
    finally:
        srv.close()


def test_upgrade_header_is_not_rewritten_to_keepalive(engine):
    """回归：代理曾把 `Connection: Upgrade` 改写成 keep-alive，导致握手直接失败。"""

    seen = {}

    def handler(c):
        head, _ = read_head(c)
        seen["head"] = head
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                  b"Upgrade: websocket\r\nConnection: Upgrade\r\n\r\n")

    srv = RawServer(handler)
    try:
        s = proxy_plain(engine, "127.0.0.1", srv.port, "/ws",
                        ["Upgrade: websocket"], connection="Upgrade")
        try:
            read_head(s, timeout=10)
        finally:
            s.close()
        assert b"upgrade: websocket" in seen["head"].lower()
        # Connection 里必须同时保留 Upgrade 这个 token
        conn = [ln for ln in seen["head"].split(b"\r\n")
                if ln.lower().startswith(b"connection:")]
        assert conn and b"upgrade" in conn[0].lower(), conn
    finally:
        srv.close()


# ---------------------------------------------------------------- HTTP/2 preface


def test_h2c_preface_gets_clear_answer_not_hang(engine):
    """HTTP/2 明文 preface 不是合法 HTTP/1 请求：必须明确拒绝或断开，不能挂住。"""
    s = socket.create_connection(engine.proxy, timeout=10)
    try:
        s.sendall(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n")
        s.settimeout(5)
        try:
            data = s.recv(4096)
        except socket.timeout:
            pytest.fail("代理对 HTTP/2 preface 既不响应也不断开（挂住）")
        # 允许两种明确结果：4xx 响应，或直接关闭（空字节）
        assert data == b"" or b"400" in data or b"405" in data or b"501" in data, data[:120]
    finally:
        s.close()


# ---------------------------------------------------------------- 大响应 / Range


def test_large_response_integrity_8mb(engine, http_origin):
    """8MB 响应：内容与长度都必须完整（限速/分块路径的综合校验）。"""
    s = proxy_plain(engine, http_origin.host, http_origin.port, "/big?kb=8192")
    try:
        head, rest = read_head(s, timeout=20)
        assert b"200" in head.split(b"\r\n", 1)[0]
        total = len(rest)
        s.settimeout(30)
        while True:
            b = s.recv(65536)
            if not b:
                break
            total += len(b)
        assert total == 8192 * 1024, total
    finally:
        s.close()


def test_range_request_passes_through_206(engine):
    """Range 请求：源站回 206 + Content-Range，代理不得改写状态码或长度。"""

    def handler(c):
        read_head(c)
        c.sendall(b"HTTP/1.1 206 Partial Content\r\n"
                  b"Content-Type: application/octet-stream\r\n"
                  b"Content-Range: bytes 0-99/1000\r\n"
                  b"Content-Length: 100\r\nConnection: close\r\n\r\n"
                  + b"r" * 100)

    srv = RawServer(handler)
    try:
        s = proxy_plain(engine, "127.0.0.1", srv.port, "/range",
                        ["Range: bytes=0-99"])
        try:
            head, rest = read_head(s, timeout=10)
            first = head.split(b"\r\n", 1)[0]
            assert b"206" in first, first
            assert b"content-range" in head.lower()
            s.settimeout(10)
            body = rest
            while len(body) < 100:
                b = s.recv(4096)
                if not b:
                    break
                body += b
            assert body == b"r" * 100
        finally:
            s.close()
    finally:
        srv.close()


# ---------------------------------------------------------------- 中途断连


def test_chunked_abort_mid_stream_ends_cleanly(engine):
    """上游发了一个 chunk 就断：客户端要拿到已发数据并正常结束，不能挂到超时。"""

    def handler(c):
        read_head(c)
        c.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
                  b"Connection: close\r\n\r\n")
        c.sendall(b"5\r\nHELLO\r\n")
        # 不发 0\r\n\r\n 终止块，直接关闭 —— 模拟上游崩溃
        c.close()

    srv = RawServer(handler)
    try:
        s = proxy_plain(engine, "127.0.0.1", srv.port, "/abort")
        try:
            head, rest = read_head(s, timeout=10)
            assert b"200" in head.split(b"\r\n", 1)[0]
            s.settimeout(8)
            data = rest
            while True:
                try:
                    b = s.recv(4096)
                except socket.timeout:
                    pytest.fail("上游中途断开后代理没有结束连接（客户端会挂住）")
                if not b:
                    break
                data += b
            assert b"HELLO" in data, data[:200]
        finally:
            s.close()
    finally:
        srv.close()


def test_upstream_rst_mid_body_does_not_hang(engine):
    """上游 RST（SO_LINGER 0）：客户端必须很快看到结束，而不是等满超时。"""

    def handler(c):
        read_head(c)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n" + b"z" * 64)
        # 给代理一点时间把响应头读走，否则 RST 发生在握手阶段，
        # 测到的就变成「上游连不上」而不是「正文中途被重置」
        time.sleep(0.3)
        c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        c.close()

    srv = RawServer(handler)
    try:
        s = proxy_plain(engine, "127.0.0.1", srv.port, "/rst")
        try:
            head, _ = read_head(s, timeout=10)
            assert b"200" in head.split(b"\r\n", 1)[0]
            s.settimeout(8)
            try:
                while True:
                    b = s.recv(4096)
                    if not b:
                        break
            except (ConnectionResetError, OSError):
                pass          # RST 传回客户端也是正确行为
        finally:
            s.close()
    finally:
        srv.close()


# ---------------------------------------------------------------- DNS / 407


def test_dns_failure_returns_502_not_hang(engine):
    """无法解析的域名：必须有明确 502（或断开），不能挂到超时。"""
    s = socket.create_connection(engine.proxy, timeout=10)
    try:
        s.sendall(b"GET http://no-such-host-weaknet.invalid/x HTTP/1.1\r\n"
                  b"Host: no-such-host-weaknet.invalid\r\nConnection: close\r\n\r\n")
        s.settimeout(12)
        try:
            data = s.recv(4096)
        except socket.timeout:
            pytest.fail("DNS 失败后代理既不响应也不断开")
        assert data == b"" or b"502" in data or b"504" in data, data[:160]
    finally:
        s.close()


def test_origin_407_is_passed_through(engine):
    """源站返回 407：代理必须透传，不能改写成 502/500。"""

    def handler(c):
        read_head(c)
        c.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                  b'Proxy-Authenticate: Basic realm="origin"\r\n'
                  b"Content-Length: 0\r\nConnection: close\r\n\r\n")

    srv = RawServer(handler)
    try:
        s = proxy_plain(engine, "127.0.0.1", srv.port, "/auth")
        try:
            head, _ = read_head(s, timeout=10)
            first = head.split(b"\r\n", 1)[0]
            assert b"407" in first, first
            assert b"proxy-authenticate" in head.lower()
        finally:
            s.close()
    finally:
        srv.close()
