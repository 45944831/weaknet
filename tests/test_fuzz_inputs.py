# -*- coding: utf-8 -*-
"""输入 fuzz：脏字节灌进三个入口，只要求「不崩、不挂、事后还能用」。

为什么是固定种子 + 固定条数
--------------------------
随机到底的 fuzz 跑出来的红是**没法复现**的红：下次跑就绿了，于是被当成
flaky 忽略掉。这里固定 `SEED` 与条数，任何一次失败都能用同一份输入重放。
条数也刻意压得小（百来条、秒级），因为它的定位是「每次回归都跑」，不是
「通宵跑一夜」。

为什么断言这么弱
----------------
fuzz 的价值不在「必须回 4xx」，而在**三条底线**：

  1. 进程不崩 —— 崩了用户就是「双击闪退」；
  2. 单条请求不挂 —— 挂住会占着 fd，几十条之后整个代理就不响应了；
  3. 风暴之后服务还能用 —— 这才是用户真正的体感。

具体回什么码由协议边界用例（test_integration_protocol_edges.py）逐条钉住，
这里不重复断言文案，否则 fuzz 会变成一份维护不起的「预期输出清单」。

生成器不是纯随机字节
--------------------
纯随机字节几乎全部在第一行就 `split()` 失败，测不到深处。所以按「请求行 /
头 / 体」三段各给一批**结构上合法但内容畸形**的样本：空目标、超长 token、
控制字符、重复 Content-Length、负数长度、半截 CRLF…… 这些才是解析器真正
会走错分支的地方。另外再补一小撮纯随机字节兜底。
"""
import asyncio
import json
import random
import socket
import time

import pytest

import weaknet as W
from support import CtrlClient, run_async, wait_until

pytestmark = pytest.mark.integration

SEED = 20261209
N_PROXY = 120
N_CTRL = 120
N_SHARE = 60

METHODS = ["GET", "POST", "PUT", "DELETE", "CONNECT", "HEAD", "OPTIONS",
           "", " ", "G" * 64, "\x00\x01\x02", "get ", "GET\x7f"]
TARGETS = ["", "/", "http://", "http://:", "::::", "[::1", "[]:80",
           "http://127.0.0.1", "http://127.0.0.1:99999", "%zz", "/%00",
           "a" * 9000, "http://[::1]evil]", "http://127.0.0.1:0/",
           "https://", "ftp://x/", "\x01\x02", "*"]
VERSIONS = ["HTTP/1.1", "HTTP/1.0", "HTTP/9.9", "", "HTTP/1.1 extra"]
HEADERS = [
    b"Host: \r\n",
    b"Host: a\r\nHost: b\r\n",
    b"Content-Length: -1\r\n",
    b"Content-Length: 99999999999999999999\r\n",
    b"Content-Length: abc\r\n",
    b"Transfer-Encoding: chunked\r\n",
    b"Transfer-Encoding: chunked\r\nContent-Length: 5\r\n",
    b"Connection: keep-alive\r\n",
    b"Proxy-Connection: keep-alive\r\n",
    b"X: " + b"\xff" * 200 + b"\r\n",
    b": novalue\r\n",
    b"Bad Header Without Colon\r\n",
    b"Upgrade: websocket\r\nConnection: Upgrade\r\n",
    b"\r\n",                       # 提前空行：后面还有内容
    b"X: " + b"y" * 8000 + b"\r\n",
]
BODIES = [b"", b"\x00" * 32, b"not-json", b"{", b'{"a":' * 200,
          b"\xff\xfe\xfd", b"a" * 40000]


def _rand_proxy_request(rnd):
    """拼一条「结构像请求、内容全是刺」的报文。"""
    parts = [rnd.choice(METHODS).encode("utf-8", "replace"), b" ",
             rnd.choice(TARGETS).encode("utf-8", "replace"), b" ",
             rnd.choice(VERSIONS).encode("latin1"), b"\r\n"]
    for _ in range(rnd.randint(0, 4)):
        parts.append(rnd.choice(HEADERS))
    parts.append(b"\r\n")
    body = rnd.choice(BODIES)
    if rnd.random() < 0.5:
        parts.append(body)
    if rnd.random() < 0.15:            # 15% 只发半截，模拟连接被掐
        return b"".join(parts)[: rnd.randint(1, 40)]
    return b"".join(parts)


def _raw_roundtrip(port, payload, timeout=4.0):
    """发一段字节后**半关写端**，读到对端关闭为止。

    为什么要半关：只发半截请求（没有 CRLFCRLF）时，服务端等后续数据是**正确**
    行为 —— 不半关就变成「测我自己发的半截包」，只能等满 30s 头超时。
    半关模拟的是「客户端写到一半就断了」，这时服务端必须立刻收尾：读到的
    是 EOF，不是「还没发完」。收不干净就是泄漏一条 fd。

    返回 (读到的字节, 是否在对端超时前关闭, 耗时)。
    """
    t0 = time.monotonic()
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        if payload:
            s.sendall(payload)
        try:
            s.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        s.settimeout(timeout)
        out = b""
        while len(out) < (1 << 20):
            try:
                d = s.recv(65536)
            except socket.timeout:
                return out, False, time.monotonic() - t0
            except OSError:
                return out, True, time.monotonic() - t0
            if not d:
                return out, True, time.monotonic() - t0
            out += d
        return out, False, time.monotonic() - t0
    finally:
        s.close()


# ---------------------------------------------------------------- 代理入口

def test_fuzz_proxy_entry_never_hangs_or_crashes(engine, http_origin):
    """120 条畸形代理请求：每条都要在限时内结束，事后代理仍能正常转发。"""
    rnd = random.Random(SEED)
    slow = []
    for i in range(N_PROXY):
        payload = _rand_proxy_request(rnd)
        _out, closed, dt = _raw_roundtrip(engine.proxy_port, payload)
        if not closed:
            # 没关闭不等于失败：CONNECT/keep-alive 本来就会挂着等我们说话。
            # 真正要抓的是「卡住不动」——所以看的是耗时上限。
            slow.append((i, round(dt, 2), payload[:60]))
        assert dt < 4.0, "第 %d 条 fuzz 请求挂住 %.1fs：%r" % (i, dt, payload[:80])
    assert not slow, "有请求没被关闭（可能泄漏 fd）：%r" % (slow[:3],)

    # 底线：风暴之后服务还在，且连接账归零
    from support import HttpReader, connect_via_proxy
    sock, pre = connect_via_proxy(engine.proxy, http_origin.host, http_origin.port)
    try:
        reader = HttpReader(sock, pre)
        sock.sendall(("GET /small HTTP/1.1\r\nHost: %s:%d\r\n"
                      "Connection: close\r\n\r\n"
                      % (http_origin.host, http_origin.port)).encode("latin1"))
        status, _h, body = reader.response()
    finally:
        sock.close()
    assert status == 200 and body == b"weaknet-origin-small"
    # 收尾是异步的：刚读到最后一片字节时，keep-alive 的上游可能还没走完
    # `finally`，给它一小段收敛时间（真泄漏的话等多久都不会归零）
    assert wait_until(lambda: W.G.conns_active == 0, timeout=15), \
        "fuzz 之后仍有 %d 条连接在册" % W.G.conns_active


def test_fuzz_pure_random_bytes_do_not_wedge_the_proxy(engine, http_origin):
    """纯随机字节（含二进制、超长、无 CRLF）：发完就关，代理必须立刻放手。"""
    rnd = random.Random(SEED + 1)
    for i in range(40):
        n = rnd.choice([1, 7, 64, 512, 4096, 20000])
        payload = bytes(rnd.randrange(256) for _ in range(n))
        _out, _closed, dt = _raw_roundtrip(engine.proxy_port, payload, timeout=3.0)
        assert dt < 3.0, "第 %d 条随机字节挂住 %.1fs（%d 字节）" % (i, dt, n)
    from support import connect_via_proxy
    sock, _pre = connect_via_proxy(engine.proxy, http_origin.host, http_origin.port)
    sock.close()


# ---------------------------------------------------------------- 控制口

CTRL_PATHS = ["/", "/api", "/api/", "/api/status/../status", "/api/nope",
              "/api/" + "x" * 500, "/api/status%00", "/api/status?x=1",
              "//api/status", "/api/../api/status", "/%2f%2f", "/api/\\x2e"]


def test_fuzz_ctrl_api_never_returns_5xx(engine):
    """畸形路径与畸形 JSON：只许 4xx，不许 5xx，也不许把连接挂死。"""
    rnd = random.Random(SEED + 2)
    api = CtrlClient("127.0.0.1", engine.ctrl_port, timeout=5.0)
    bad = []
    for i in range(N_CTRL):
        path = rnd.choice(CTRL_PATHS)
        if rnd.random() < 0.5:
            try:
                r = api.get(path)
            except Exception as e:                  # 连接被重置也算「没崩」
                assert "reset" in repr(e).lower() or "abort" in repr(e).lower(), e
                continue
        else:
            body = rnd.choice([{}, {"enable": "yes"}, {"enable": None},
                               {"x": [1, 2, 3]}, {"down_kbps": -1},
                               {"down_kbps": 1e18}, {"timeout_pct": 100},
                               {"name": "\x00" * 50}])
            try:
                r = api.post(path, body)
            except Exception as e:
                assert "reset" in repr(e).lower() or "abort" in repr(e).lower(), e
                continue
        if r.status >= 500:
            bad.append((i, path, r.status, r.body))
    assert not bad, "控制口回了 5xx：%r" % (bad[:3],)
    # 收尾：fuzz 里可能把 timeout_pct 写进去了，恢复默认，别污染后面的用例
    assert api.post("/api/profile", W.default_profile()).status == 200
    assert api.get("/api/status").status == 200


# ---------------------------------------------------------------- 共享口

def test_fuzz_share_endpoint_survives_garbage(tmp_store):
    """共享口收到的畸形 body：回 4xx 或 200，绝不能 5xx / 挂住。"""
    rnd = random.Random(SEED + 3)

    async def go():
        srv = await asyncio.start_server(W.handle_share, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        codes = []
        try:
            for _ in range(N_SHARE):
                payload = rnd.choice([
                    b"", b"null", b"[]", b'"x"', b"{", b"}" * 500,
                    b'{"items": 5}', b'{"items": [null, 1, "x"]}',
                    b'{"from": 123, "items": []}',
                    b'{"ver": "x", "items": []}',
                    b'{"pin": {"a": 1}, "items": []}',
                    b"\x00" * 64, b"\xff" * 64,
                    json.dumps({"items": [{"name": None}]}).encode(),
                    json.dumps({"items": [{"name": "x" * 300}]}).encode(),
                ])
                head = (b"POST /api/share HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n")
                r, w = await asyncio.open_connection("127.0.0.1", port)
                try:
                    w.write(head + payload)
                    await w.drain()
                    raw = await asyncio.wait_for(r.read(1 << 16), timeout=5)
                finally:
                    w.close()
                first = raw.split(b"\r\n", 1)[0]
                try:
                    codes.append(int(first.split(b" ")[1]))
                except Exception:
                    codes.append(0)
        finally:
            srv.close()
            await srv.wait_closed()
        return codes

    codes = run_async(go())
    assert len(codes) == N_SHARE
    assert all(c < 500 for c in codes), "共享口回了 5xx：%r" % (codes,)
    assert all(c > 0 for c in codes), "有请求根本没拿到 HTTP 响应：%r" % (codes,)
