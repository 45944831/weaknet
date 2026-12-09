# -*- coding: utf-8 -*-
"""数据采集准确性回归：字节 / 连接 / 故障计数必须与真实穿过的流量一致。

为什么需要这一层
----------------
已有用例能证明「报告渲染给定快照是对的」（test_report_gen）、也能证明
「快照与报告对拍」（test_report_e2e_numbers），但两者都跑在**已接管**的
CONNECT / 明文 GET 路径上，证明不了**每一条转发路径都记了账**。

2026-12-09 的采集审计实测抓到 4 处「真实流量发生了、计数器却是 0」的缺口，
全部是同一类病因：某条转发路径绕过了记账，各自为政地写或不写 G.bytes_*：

  1. 明文 HTTP 的**请求头**从来没记过 —— `http_keepalive_relay` 里
     `s_writer.write(hdr)` 之后没有任何记账。走 CONNECT 隧道（pipe()）
     一切正常，走明文 HTTP 时 bytes_up 整体偏小（实测 101 B 请求头的
     GET，bytes_up 停在 0）。
  2. `_forward_req_body` 的直通分支：旧代码把 `G.bytes_up += len(block)`
     写在 `if not ctx.fixed:` 里面，直通 POST 的请求体**既不进 up 也不进
     bypass**，两个计数器都是 0。
  3. `_send_down` 的直通分支：提交给延迟队列就 return，响应体一字节不记。
     实测直通 GET 2000 B，bytes_bypass 停在 0。
  4. keep-alive **后续**请求的故障注入（reject/timeout/dns）没走
     `log_event`，而 `fault_cum` 只在 log_event 里累加 —— 事件时间线里
     看得见 502，报告的故障次数却是 0。首请求走 handle_proxy 那一份判定，
     两条路径一记一漏。

口径（改动后必须保持）
--------------------
  * 接管连接（ctx.fixed=False）：上行记 bytes_up、下行记 bytes_down；
  * 直通连接（ctx.fixed=True）：一律记 bytes_bypass，绝不混进上下行
    —— 否则「仅接管 A」时 B 的流量会被算成本次弱网的样本；
  * 明文 HTTP 的请求头按**改写后**（`_rewrite_origin_request`：绝对 URI
    → origin-form、去掉 Connection/Proxy-Connection）的转发长度记，
    与「代理实际发到上游多少字节」一致，而不是客户端原始长度。

所有记账统一走 `weaknet._count_bytes()`，新增转发路径只要调它就不会再漏。

期望来源：实测真值（客户端实际收发 / 源站实际回显的字节数）。
见 tests/_t_expect.py。
"""
import asyncio
import socket
import time

import pytest

import weaknet as W

pytestmark = pytest.mark.integration


# ------------------------------------------------------------------ 客户端

class _Conn:
    """一条到代理的裸 socket，能精确读满一条 HTTP 响应。

    裸 socket 而非 requests/curl：字节级可控，能精确算出「我发了多少、
    收了多少」，与计数器对拍时没有客户端自身的缓冲/解压干扰。
    """

    def __init__(self, proxy_port, timeout=15.0):
        self.s = socket.create_connection(("127.0.0.1", proxy_port), timeout=timeout)
        self.s.settimeout(timeout)
        self.buf = b""

    def send(self, data):
        self.s.sendall(data)

    def read_response(self):
        """读满一条响应（按 Content-Length），返回 (头部原文, 正文)。"""
        while b"\r\n\r\n" not in self.buf:
            d = self.s.recv(65536)
            if not d:
                raise AssertionError("代理在响应头前关连接：%r" % self.buf[:200])
            self.buf += d
        head, _, rest = self.buf.partition(b"\r\n\r\n")
        self.buf = rest
        length = 0
        for line in head.split(b"\r\n")[1:]:
            k, _, v = line.partition(b":")
            if k.strip().lower() == b"content-length":
                length = int(v.strip())
        while len(self.buf) < length:
            d = self.s.recv(65536)
            if not d:
                break
            self.buf += d
        body, self.buf = self.buf[:length], self.buf[length:]
        return head, body

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


def _one_shot(proxy_port, req, timeout=15.0):
    c = _Conn(proxy_port, timeout)
    try:
        c.send(req)
        return c.read_response()
    finally:
        c.close()


def _zero_counters():
    """只清本文件能安全清的计数。

    conns_active 是**全局在途**计数，绝不能清零：在途连接的 finally 之后
    还会减 1，清零会把它减成负数（假泄漏）。断言一律与基线比。
    """
    W.G.conns_total = 0
    W.G.bytes_up = 0
    W.G.bytes_down = 0
    W.G.bytes_bypass = 0
    W.G.fault_cum = {}


def _set_reject(engine, pct):
    """把 reject_pct 拉到指定值。

    set_profile 是 async：必须在引擎的事件循环上跑（engine.loop），直接调用
    只会得到一个「never awaited」的协程，参数根本没生效 —— 表现为「设了
    reject=100% 却照样 200」。
    """
    prof = W.default_profile("audit")
    prof["reject_pct"] = pct
    fut = asyncio.run_coroutine_threadsafe(W.set_profile(prof, "audit"), engine.loop)
    fut.result(timeout=10)


# ------------------------------------------------------------------ 用例

def test_plaintext_request_header_counted(engine, http_origin):
    """明文 HTTP 的请求头必须计入 bytes_up（按改写后的转发长度）。

    这是缺口 1：旧实现 bytes_up 停在 0，报告的「上行字节」在明文 HTTP
    场景下整体偏小。
    """
    _zero_counters()
    origin_port = http_origin.port
    n = 4 * 1024                        # 源站 /cl?n=<KB>
    req = ("GET http://127.0.0.1:%d/cl?n=4 HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
           "Accept: */*\r\nConnection: close\r\n\r\n"
           % (origin_port, origin_port)).encode()
    head, body = _one_shot(engine.proxy_port, req)

    # 口径：记的是代理实际转发到上游的字节数，不是客户端原始长度。
    hdr_out = W._rewrite_origin_request(
        "GET", "/cl?n=4",
        [h + b"\r\n" for h in req.split(b"\r\n")[1:] if h.strip()])
    assert len(hdr_out) < len(req), "改写后应比绝对 URI 短，否则口径没意义"
    assert W.G.bytes_up == len(hdr_out), (
        "bytes_up=%d 应等于改写后请求头 %d B（客户端原始 %d B）"
        % (W.G.bytes_up, len(hdr_out), len(req)))
    assert len(body) == n
    assert W.G.bytes_down >= len(body) + len(head), (
        "bytes_down=%d 应覆盖响应头 %d + 正文 %d"
        % (W.G.bytes_down, len(head), len(body)))


def test_bypass_post_body_counted(engine, http_origin):
    """直通连接的 POST 请求体必须记进 bytes_bypass（缺口 2）。

    旧实现把 `G.bytes_up +=` 写在 `if not ctx.fixed:` 里，直通时两个
    计数器都是 0 ——「仅接管 A」时 B 的上传量凭空消失。
    """
    _zero_counters()
    origin_port = http_origin.port
    W.G.scope_mode = "only"
    W.G.scope_list = ["nonexistent-audit.exe"]
    body_in = b"P" * 5000
    req = ("POST http://127.0.0.1:%d/echo HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
           "Content-Length: %d\r\nConnection: close\r\n\r\n"
           % (origin_port, origin_port, len(body_in))).encode() + body_in
    try:
        head_out, body_out = _one_shot(engine.proxy_port, req)
    finally:
        W.G.scope_mode = "all"
        W.G.scope_list = []

    assert len(body_out) == len(body_in), "源站应原样回显请求体"
    # 精确对拍而不是 `>= len(body_in)`：请求头/响应头本身也记 bypass，只写下界
    # 的话「请求体漏记」会被头的字节蒙混过去（变异测试实测幸存过一次）。
    # 响应头按客户端实收的 head_out 长度算（含 Date 等逐次不同的行，不能重算）。
    # 请求头必须按 \r\n\r\n 切：按行 split 会把 5000 B 的请求体也当成「一行头」。
    head_in = req.partition(b"\r\n\r\n")[0]
    hdr_out = W._rewrite_origin_request(
        "POST", "/echo",
        [ln + b"\r\n" for ln in head_in.split(b"\r\n")[1:] if ln.strip()])
    # _Conn.read_response 的 head 不含结尾空行，代理实际发出去的是 head + \r\n\r\n。
    resp_head = len(head_out) + 4
    expect = len(hdr_out) + len(body_in) + resp_head + len(body_out)
    assert W.G.bytes_bypass == expect, (
        "直通 POST：bypass=%d 应精确等于 转发头 %d + 请求体 %d + 响应头 %d "
        "+ 响应体 %d = %d"
        % (W.G.bytes_bypass, len(hdr_out), len(body_in), resp_head,
           len(body_out), expect))
    assert W.G.bytes_up == 0 and W.G.bytes_down == 0, (
        "直通流量绝不能混进上下行：up=%d down=%d"
        % (W.G.bytes_up, W.G.bytes_down))


def test_bypass_response_body_counted(engine, http_origin):
    """直通连接的下行必须记进 bytes_bypass（缺口 3）。"""
    _zero_counters()
    origin_port = http_origin.port
    W.G.scope_mode = "only"
    W.G.scope_list = ["nonexistent-audit.exe"]
    n = 2 * 1024                        # 源站 /cl?n=<KB>
    req = ("GET http://127.0.0.1:%d/cl?n=2 HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
           "Connection: close\r\n\r\n" % (origin_port, origin_port)).encode()
    try:
        _head, body = _one_shot(engine.proxy_port, req)
    finally:
        W.G.scope_mode = "all"
        W.G.scope_list = []

    assert len(body) == n
    assert W.G.bytes_bypass >= n, (
        "直通 GET 响应体 %d B：bytes_bypass=%d（应 >= %d）"
        % (n, W.G.bytes_bypass, n))
    assert W.G.bytes_down == 0, "直通下行不能记进 bytes_down：%d" % W.G.bytes_down


def test_keepalive_second_request_fault_counted(engine, http_origin):
    """keep-alive 后续请求的故障注入必须计入 fault_cum（缺口 4）。

    旧实现只有首请求（handle_proxy 那份判定）会 log_event，后续请求直接
    回 502 就 return —— 事件时间线看得见 502，报告的故障次数是 0。
    """
    origin_port = http_origin.port
    kreq = ("GET http://127.0.0.1:%d/cl?n=1 HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Connection: keep-alive\r\n\r\n" % (origin_port, origin_port)).encode()

    # 首请求被拒：走 handle_proxy 的判定，必须计数
    _zero_counters()
    _set_reject(engine, 100)
    c = _Conn(engine.proxy_port, 10)
    try:
        c.send(kreq)
        head, _b = c.read_response()
    finally:
        c.close()
    assert head.startswith(b"HTTP/1.1 502"), head[:40]
    assert W.G.fault_cum.get("reject", 0) == 1, W.G.fault_cum

    # 第 2 个请求被拒：走 relay 内部的判定，同样必须计数
    _zero_counters()
    _set_reject(engine, 0)
    c = _Conn(engine.proxy_port, 15)
    try:
        c.send(kreq)
        c.read_response()                    # 第 1 个请求正常通过
        _set_reject(engine, 100)
        before = W.G.fault_cum.get("reject", 0)
        c.send(kreq)
        head, _b = c.read_response()
    finally:
        c.close()
        _set_reject(engine, 0)
    after = W.G.fault_cum.get("reject", 0)
    assert head.startswith(b"HTTP/1.1 502"), head[:40]
    assert after - before == 1, (
        "keep-alive 第 2 请求被拒：reject 增量=%d（期望 1）" % (after - before))


def test_keepalive_multi_request_counts_one_connection(engine, http_origin):
    """一条 keep-alive 连接发多个请求，conns_total 只记 1，且不泄漏 active。"""
    _zero_counters()
    origin_port = http_origin.port
    act0 = W.G.conns_active
    kreq = ("GET http://127.0.0.1:%d/cl?n=1 HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Connection: keep-alive\r\n\r\n" % (origin_port, origin_port)).encode()
    c = _Conn(engine.proxy_port)
    try:
        for _ in range(3):
            c.send(kreq)
            _h, body = c.read_response()
            assert len(body) == 1024
    finally:
        c.close()
    assert W.G.conns_total == 1, W.G.conns_total
    assert W.G.bytes_down >= 3 * 1024, W.G.bytes_down
    time.sleep(0.5)
    assert W.G.conns_active == act0, (
        "连接关闭后 conns_active=%d（基线 %d）" % (W.G.conns_active, act0))


def test_rejected_connections_do_not_leak_active(engine, http_origin):
    """故障拒绝路径不能让 conns_active 泄漏。"""
    origin_port = http_origin.port
    act0 = W.G.conns_active
    kreq = ("GET http://127.0.0.1:%d/cl?n=1 HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Connection: keep-alive\r\n\r\n" % (origin_port, origin_port)).encode()
    _set_reject(engine, 100)
    try:
        for _ in range(5):
            c = _Conn(engine.proxy_port, 10)
            try:
                c.send(kreq)
                c.read_response()
            finally:
                c.close()
    finally:
        _set_reject(engine, 0)
    time.sleep(0.6)
    assert W.G.conns_active == act0, (
        "5 条被拒连接后 conns_active=%d（基线 %d）" % (W.G.conns_active, act0))


def test_count_bytes_is_single_entry(engine):
    """所有记账必须走 _count_bytes：直通进 bypass，接管按方向进 up/down。

    钉住这个函数的存在与口径 —— 新增转发路径若绕过它，就是本轮那 4 个
    缺口的复发方式。
    """
    _zero_counters()
    W.G.scope_mode = "all"
    W.G.scope_list = []

    class _Ctx:
        fixed = False

    ctx = _Ctx()
    W._count_bytes(ctx, "up", 10)
    W._count_bytes(ctx, "down", 20)
    assert (W.G.bytes_up, W.G.bytes_down, W.G.bytes_bypass) == (10, 20, 0)

    ctx.fixed = True
    W._count_bytes(ctx, "up", 30)
    W._count_bytes(ctx, "down", 40)
    assert (W.G.bytes_up, W.G.bytes_down, W.G.bytes_bypass) == (10, 20, 70), (
        "直通流量必须只进 bypass：up=%d down=%d bypass=%d"
        % (W.G.bytes_up, W.G.bytes_down, W.G.bytes_bypass))

    # 0 字节是空操作（keep-alive 的空块/CRLF 边界）
    W._count_bytes(ctx, "up", 0)
    assert W.G.bytes_bypass == 70
