# -*- coding: utf-8 -*-
"""代理入口的「第一道门」：畸形报文、目标限制、故障注入的早退路径。

为什么单独一组：这些分支都在 `handle_proxy` 开头，每条都直接决定
「这个请求要不要转发」。它们出错的方式不是抛异常，而是**把不该转的转出去**
或**把该回的状态码回错**：

* 头超限不回 431 而直接断 → 客户端只知道「连接没了」，会无限重试；
* 控制口不拒 → 绑 0.0.0.0 时整个管理面暴露给同网段；
* 上游连不上不回 502 → 用户分不清「目标挂了」和「代理坏了」。

全部走裸 socket，不经过任何客户端封装 —— 要验的正是「代理对畸形输入的反应」。
"""

import pytest

pytestmark = pytest.mark.integration
import socket
import time

import weaknet as W
import wn_proc


def _open(engine, timeout=15):
    return socket.create_connection(engine.proxy, timeout=timeout)


def _read_all(sock, limit=65536):
    """读到 EOF，最多读 limit 字节。"""
    buf = b""
    while len(buf) < limit:
        try:
            part = sock.recv(65536)
        except (socket.timeout, ConnectionError, OSError):
            break
        if not part:
            break
        buf += part
    return buf


def _status_of(raw):
    try:
        return int(raw.split(b"\r\n", 1)[0].split(b" ")[1])
    except Exception:
        return None


def _dead_port():
    """拿一个确定没人监听的端口。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---------------------------------------------------------------- 畸形报文

def test_malformed_request_line_drops_connection(engine):
    """请求行不是「方法 目标 版本」三段：直接断开，不回任何东西。

    猜下去只能瞎编一个目标，等于把客户端的错误变成代理的越权转发。
    """
    s = _open(engine)
    try:
        s.sendall(b"GARBAGE\r\n\r\n")
        s.settimeout(5)
        assert _read_all(s) == b"", "畸形请求行之后还有响应"
    finally:
        s.close()


def test_oversized_header_gets_431(engine):
    """请求头超过 16KB：回 431 并断开，而不是静默丢弃。

    静默丢弃时客户端只会看到「连接被重置」，然后无限重试 —— 抓包也看不出
    是「头太大」还是「服务端崩了」。
    """
    s = _open(engine)
    try:
        s.sendall(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n")
        s.sendall(b"X-Big: " + b"a" * (W.MAX_HEADER_BYTES + 1024) + b"\r\n\r\n")
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 431, raw[:120]


# ---------------------------------------------------------------- 目标限制

def test_connect_to_control_port_is_refused(engine):
    """CONNECT 打控制口：403。

    绑 0.0.0.0 时本端口对整个网段开放，同网段任何人发
    `CONNECT 127.0.0.1:8899` 都能把请求塞进只服务本机的控制口。
    """
    s = _open(engine)
    try:
        s.sendall(("CONNECT 127.0.0.1:%d HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\n\r\n"
                   % (engine.ctrl_port, engine.ctrl_port)).encode())
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 403, raw[:120]


def test_absolute_uri_to_control_port_is_refused(engine):
    """明文 GET 打控制口：同样 403（与 CONNECT 同一套判据）。"""
    s = _open(engine)
    try:
        s.sendall(("GET http://127.0.0.1:%d/api/status HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\n\r\n"
                   % (engine.ctrl_port, engine.ctrl_port)).encode())
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 403, raw[:120]


def test_absolute_uri_to_proxy_itself_is_refused(engine):
    """代理自己的端口也在黑名单里：否则可经「隧道套隧道」绕过目标校验。"""
    s = _open(engine)
    try:
        s.sendall(("GET http://127.0.0.1:%d/ HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\n\r\n"
                   % (engine.proxy_port, engine.proxy_port)).encode())
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 403, raw[:120]


# ---------------------------------------------------------------- 上游失败

def test_connect_to_dead_port_gets_502(engine):
    """CONNECT 到一个没人听的端口：502。"""
    dead = _dead_port()
    s = _open(engine)
    try:
        s.sendall(("CONNECT 127.0.0.1:%d HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n"
                   % (dead, dead)).encode())
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 502, raw[:120]


def test_absolute_uri_to_dead_port_gets_502(engine):
    """明文 GET 到一个没人听的端口：502。"""
    dead = _dead_port()
    s = _open(engine)
    try:
        s.sendall(("GET http://127.0.0.1:%d/x HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\n\r\n" % (dead, dead)).encode())
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 502, raw[:120]


# ---------------------------------------------------------------- 每连接故障注入

def test_reject_pct_on_first_request_returns_502(engine):
    """reject_pct=100：首请求就回 502（完全断网的效果）。"""
    engine.apply(reject_pct=100)
    s = _open(engine)
    try:
        s.sendall(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 502, raw[:120]


def test_dns_fail_pct_on_first_request_returns_502(engine):
    """dns_fail_pct=100：域名目标回 502（IP 字面量不受影响，见下一条）。"""
    engine.apply(dns_fail_pct=100)
    s = _open(engine)
    try:
        s.sendall(b"GET http://example.invalid/ HTTP/1.1\r\n"
                  b"Host: example.invalid\r\n\r\n")
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 502, raw[:120]


def test_dns_fail_pct_does_not_affect_ip_literal(engine):
    """DNS 故障对 IP 字面量目标无效：HTTPDNS / 固定 IP 的 App 不该被误判断网。"""
    dead = _dead_port()
    engine.apply(dns_fail_pct=100)
    s = _open(engine)
    try:
        s.sendall(("GET http://127.0.0.1:%d/x HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\n\r\n" % (dead, dead)).encode())
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    # 不是 DNS 故障的响应（那会是带 "DNS resolution failed" 的 502），
    # 而是上游连不上 —— 说明这条连接确实去尝试解析/连接了目标
    assert _status_of(raw) == 502, raw[:120]
    assert b"DNS resolution failed" not in raw, raw[:160]


def test_timeout_pct_on_first_request_resumes_after_switch(engine):
    """timeout_pct=100：首请求挂住；切场景后立即放行，而不是等满 600 秒。

    不可中断的话，用户在黑洞里点「停止模拟」，那条请求仍会挂到客户端自己
    超时 —— 表现成「点了停止还在卡」。
    """
    dead = _dead_port()
    engine.apply(timeout_pct=100)
    s = _open(engine, timeout=25)
    try:
        s.sendall(("GET http://127.0.0.1:%d/x HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\n\r\n" % (dead, dead)).encode())
        time.sleep(0.4)                       # 让引擎进到 nap 里
        engine.apply(timeout_pct=0)           # 代数 +1：唤醒
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 502, raw[:120]


# ---------------------------------------------------------------- 断网黑窗

def test_blackout_rejects_new_connection(engine, monkeypatch):
    """周期断网的黑窗期：新连接直接被掐断（连请求头都不读）。"""
    monkeypatch.setattr(W.G, "gate_open", False, raising=False)
    s = _open(engine)
    try:
        s.sendall(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
        s.settimeout(5)
        assert _read_all(s) == b"", "黑窗期还回了一个响应"
    finally:
        s.close()


# ---------------------------------------------------------------- 来源进程识别

def test_unidentified_peer_is_counted(engine, monkeypatch):
    """反查不到进程名：按「<未识别>」记账，而不是不记。

    不记的话，用户看到「仅接管 A」却仍有流量被放行，无从判断原因。
    """
    async def nothing(peer_port, local_port):
        return None
    monkeypatch.setattr(wn_proc, "_proc_name_of_peer_async", nothing)
    W.G.scope_seen.clear()
    s = _open(engine)
    try:
        s.sendall(b"GET http://127.0.0.1:1/ HTTP/1.1\r\nHost: x\r\n\r\n")
        s.settimeout(10)
        _read_all(s)
    finally:
        s.close()
    assert W.G.scope_seen.get("<未识别>", 0) >= 1, W.G.scope_seen


def test_proc_lookup_error_is_swallowed(engine, monkeypatch):
    """反查抛异常：按「未识别」继续处理，不能让整条连接失败。"""
    async def boom(peer_port, local_port):
        raise OSError("GetExtendedTcpTable 失败")
    monkeypatch.setattr(wn_proc, "_proc_name_of_peer_async", boom)
    W.G.scope_seen.clear()
    s = _open(engine)
    try:
        s.sendall(b"GET http://127.0.0.1:1/ HTTP/1.1\r\nHost: x\r\n\r\n")
        s.settimeout(10)
        raw = _read_all(s)
    finally:
        s.close()
    assert _status_of(raw) == 502, "反查失败不该让连接直接断：%r" % (raw[:120],)


def test_absolute_uri_without_host_is_rejected_immediately(engine):
    """`http://:` 没有主机：当场回 400，不能拿空名字去 DNS 里耗 4 秒。

    fuzz（test_fuzz_inputs.py）抓到的真实慢路径：urlsplit 给空 hostname，
    open_connection("") 先解析空名字，本机实测 4.1s 后才回 502。
    CONNECT 分支早就有空主机守卫，普通绝对地址这一路缺了。
    """
    s = _open(engine)
    try:
        t0 = time.monotonic()
        s.sendall(b"GET http://: HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        s.settimeout(8)
        raw = _read_all(s)
        dt = time.monotonic() - t0
    finally:
        s.close()
    assert _status_of(raw) == 400, raw[:160]
    assert dt < 2.0, "畸形目标耗了 %.1fs，客户端会被白挂住" % dt
