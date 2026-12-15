# -*- coding: utf-8 -*-
"""引擎白盒用例：目标过滤 / 头上限 / 日志脱敏 / 控制口 Host / 换绑监听。

从 `tests/test_unit_engine.py` 按分节拆出，用例体与原文件逐字一致。
真值来源：实测真值 + 产品决策（见 `tests/_t_expect.py` SOURCES）。
"""
import asyncio
import socket
import time

import pytest

import weaknet as W
from support import run_async

pytestmark = pytest.mark.unit


FORBIDDEN_TARGETS = [
    ("127.0.0.1", 443, True),          # 回环：绕过控制面 Host 校验
    ("127.0.0.1", 22, True),           # 回环任意端口都算
    ("localhost", 80, True),
    ("LOCALHOST", 80, True),
    ("[::1]", 8080, True),             # IPv6 字面量带方括号
    ("::ffff:127.0.0.1", 80, True),    # IPv4-mapped IPv6：字符串上不以 127. 开头
    ("::ffff:7f00:1", 80, True),       # 同上，十六进制写法
    ("0.0.0.0", 80, True),
    ("::", 80, True),
    ("app.localhost", 80, True),       # 子域也是本机
    ("localhost.example.com", 443, False),   # 普通域名，不能误伤
    ("example.com", 8899, True),       # 控制口：任何主机都不转发
    ("192.168.1.10", 8900, True),      # 共享口
    ("example.com", 443, False),
]


@pytest.mark.parametrize("host,port,want", FORBIDDEN_TARGETS,
                         ids=["%s:%s" % (h, p) for h, p, _w in FORBIDDEN_TARGETS])
def test_target_forbidden(host, port, want):
    assert W._target_forbidden(host, port) is want


NESTED_PROXY_TARGETS = [
    ("127.0.0.1", 8888, True),        # 代理自身端口：必须拒
    ("localhost", 8888, True),
    ("example.com", 8888, True),      # 远端同端口也拒，口径同控制口
    ("[::1]", 8888, True),
]


@pytest.mark.parametrize("host,port,want", NESTED_PROXY_TARGETS,
                         ids=["%s:%s" % (h, p) for h, p, _w in NESTED_PROXY_TARGETS])
def test_proxy_self_port_blocked(host, port, want):
    assert W._target_forbidden(host, port) is want


def test_proxy_target_blocked_blocks_self_port_even_when_loopback_only(monkeypatch):
    """代理只绑回环时也拒自身端口：嵌套代理不需要第二跳就能成环。"""
    monkeypatch.setattr(W.G, "proxy_host", "127.0.0.1")
    assert W._proxy_target_blocked("127.0.0.1", 8888) is True
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    assert W._proxy_target_blocked("127.0.0.1", 8888) is True


def _fake_gai(ip, port=80):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


def test_resolve_proxy_target_rejects_domain_pointing_to_loopback(monkeypatch):
    """域名 A 记录指向 127.0.0.1：字面量校验放行，解析后必须拒。

    这是回环拦截真正可被利用的路径：`localtest.me` 这类域名在字符串上完全
    正常，但连上去就是本机回环服务。只查字面量拦不住它。
    """
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _fake_gai("127.0.0.1"))
    with pytest.raises(W.TargetRejected):
        run_async(W.resolve_proxy_target("localtest.me", 80))


def test_resolve_proxy_target_rejects_ipv4_mapped_loopback_result(monkeypatch):
    """解析结果是 ::ffff:127.0.0.1 时同样要拒，按 ipv4_mapped 解包后判。"""
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "",
                                          ("::ffff:127.0.0.1", 80, 0, 0))])
    with pytest.raises(W.TargetRejected):
        run_async(W.resolve_proxy_target("sneaky.example", 80))


def test_resolve_proxy_target_returns_validated_ip(monkeypatch):
    """通过校验时返回解析出的 IP，调用方直接连它 —— 避免校验后二次解析。"""
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: _fake_gai("93.184.216.34"))
    assert run_async(W.resolve_proxy_target("example.com", 80)) == ["93.184.216.34"]


def test_resolve_proxy_target_skips_dns_when_bound_loopback(monkeypatch):
    """代理只绑回环时不解析：本机进程本来就能直连，解析只增加失败面。"""
    monkeypatch.setattr(W.G, "proxy_host", "127.0.0.1")

    def _boom(*a, **k):
        raise AssertionError("绑回环时不该做 DNS 解析")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    assert run_async(W.resolve_proxy_target("localtest.me", 80)) == ["localtest.me"]


def test_resolve_proxy_target_passes_ip_literal_through(monkeypatch):
    """IP 字面量直接返回：不存在「解析后变化」，字面量判定已在别处做过。"""
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")

    def _boom(*a, **k):
        raise AssertionError("IP 字面量不该做 DNS 解析")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    assert run_async(W.resolve_proxy_target("93.184.216.34", 80)) == ["93.184.216.34"]
    assert W._proxy_target_blocked("127.0.0.1", 8899) is True
    assert W._proxy_target_blocked("127.0.0.1", 8900) is True
    # 正常业务端口不能被误伤
    monkeypatch.setattr(W.G, "proxy_host", "127.0.0.1")
    assert W._proxy_target_blocked("127.0.0.1", 8080) is False
    assert W._proxy_target_blocked("example.com", 443) is False


def test_resolve_proxy_target_returns_all_validated_candidates(monkeypatch):
    """多地址必须全部返回：只交回首项会丢掉 asyncio 原有的逐个尝试能力。"""
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    infos = _fake_gai("2001:db8::1") + _fake_gai("93.184.216.34")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: infos)
    assert run_async(W.resolve_proxy_target("example.com", 80)) == [
        "2001:db8::1", "93.184.216.34"]


def test_resolve_proxy_target_dedupes_candidates(monkeypatch):
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    infos = _fake_gai("93.184.216.34") + _fake_gai("93.184.216.34")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: infos)
    assert run_async(W.resolve_proxy_target("example.com", 80)) == ["93.184.216.34"]


def test_open_proxy_target_falls_back_to_second_address(monkeypatch):
    """首地址连接失败时按序尝试下一个候选，而不是直接失败（复审 11）。"""
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    infos = _fake_gai("198.51.100.1") + _fake_gai("93.184.216.34")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: infos)
    tried = []

    async def fake_open(ip, port, **kw):
        tried.append(ip)
        if ip == "198.51.100.1":
            raise OSError("unreachable")
        return ("reader", "writer")

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    assert run_async(W.open_proxy_target("example.com", 80)) == ("reader", "writer")
    assert tried == ["198.51.100.1", "93.184.216.34"]


def test_open_proxy_target_raises_after_all_candidates_fail(monkeypatch):
    monkeypatch.setattr(W.G, "proxy_host", "0.0.0.0")
    infos = _fake_gai("198.51.100.1") + _fake_gai("198.51.100.2")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: infos)
    tried = []

    async def fake_open(ip, port, **kw):
        tried.append(ip)
        raise OSError("unreachable")

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    with pytest.raises(OSError):
        run_async(W.open_proxy_target("example.com", 80))
    assert tried == ["198.51.100.1", "198.51.100.2"]


def test_open_proxy_target_counts_resolution_in_deadline(monkeypatch):
    """解析也吃同一个截止时间：慢 DNS 不能把 15s 拖成「解析 + 15s」。"""
    import wn_http as WH

    async def slow_resolve(host, port):
        await asyncio.sleep(1.0)
        return ["93.184.216.34"]

    monkeypatch.setattr(WH, "resolve_proxy_target", slow_resolve)
    t0 = time.monotonic()
    with pytest.raises(OSError):
        run_async(W.open_proxy_target("example.com", 80, timeout=0.05))
    assert time.monotonic() - t0 < 0.8


class _FakeReader:
    """只实现 readline 的假 StreamReader：用来测读头上限，不建真连接。"""

    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def readline(self):
        return self.chunks.pop(0) if self.chunks else b""


def test_proxy_header_bytes_are_capped():
    """超过 16KB 必须停下：以前只靠 30s 超时，客户端可以一行行把内存顶上去。"""
    chunks = [b"X-Pad: " + b"a" * 200 + b"\r\n"] * 200
    assert run_async(W.read_proxy_headers(_FakeReader(chunks))) is None


def test_proxy_header_lines_are_capped():
    chunks = [b"X-N%d: 1\r\n" % i for i in range(W.MAX_HEADER_LINES + 1)]
    assert run_async(W.read_proxy_headers(_FakeReader(chunks))) is None


def test_proxy_headers_under_limit_are_returned():
    chunks = [b"Host: a.example\r\n", b"X: 1\r\n", b"\r\n"]
    got = run_async(W.read_proxy_headers(_FakeReader(chunks)))
    assert got == chunks[:2]


@pytest.mark.parametrize("raw,want", [
    ("/api/v1/items", "/api/v1/items"),
    ("/search?q=secret", "/search?q=***"),
    ("/oauth?code=abc&state=xyz", "/oauth?code=***&state=***"),
    ("/a?token=abc", "/a?token=***"),
    ("/a?", "/a?"),
    ("http://example.com/p?x=1", "http://example.com/p?x=***"),
    # URL 后面跟说明文字：只脱敏查询串本身，尾巴原样保留
    ("/a?k=v 后接说明", "/a?k=*** 后接说明"),
])
def test_redact_url_masks_query_values(raw, want):
    assert W._redact_url(raw) == want


def test_redact_url_never_leaks_value():
    out = W._redact_url("/p?access_token=SECRET123&q=%E4%B8%AD")
    assert "SECRET123" not in out and "%E4%B8%AD" not in out


@pytest.mark.parametrize("host,want", [
    ("127.0.0.1:8899", True),
    ("localhost:8899", True),
    ("LOCALHOST", True),
    ("[::1]:8899", True),
    ("[::1]", True),
    # 端口数值不参与判定（adb forward 会把 8899 改写成 18899），
    # 但写法必须是 ASCII 数字：`localhost:abc` 不是合法 Host（RFC 3986 §3.2.2）
    ("localhost:abc", False),
    ("127.0.0.1:8899extra", False),
    ("127.0.0.1:", False),
    ("[::1]:8899extra", False),
    ("[::1]:", False),
    ("[::1]evil]", False),            # 旧实现取 ']' 之前，会误判成 [::1]
    ("[::1]evil:8899", False),
    ("evil.example:8899", False),
    ("0.0.0.0:8899", False),
    # 127.0.0.0/8 网段其它地址确实是本机，但这里刻意只认 127.0.0.1：
    # 放行它们对正常使用没有收益，只会扩大可被 rebinding 利用的写法集合
    ("127.0.0.2:8899", False),
    ("127.1", False),
    ("[::ffff:127.0.0.1]:8899", False),
    ("", False),
    (None, False),
])
def test_ctrl_host_is_loopback(host, want):
    assert W._ctrl_host_is_loopback(host) is want


def test_ctrl_host_ok_rejects_any_origin():
    assert W.ctrl_host_ok({"host": "127.0.0.1:8899"}) is True
    assert W.ctrl_host_ok({"host": "127.0.0.1:8899", "origin": "null"}) is False
    assert W.ctrl_host_ok({"host": "127.0.0.1:8899",
                           "origin": "http://127.0.0.1:8899"}) is False


def test_set_profile_survives_bucket_sync_error():
    """令牌桶坏掉只是限速不准，不能把「切场景」整个搞失败。"""
    async def go():
        bak = dict(W.G.profile)
        up_bak = W.G.bucket_up

        class _BadBucket:
            def sync(self, kbps):
                raise RuntimeError("桶坏了")

        W.G.bucket_up = _BadBucket()
        try:
            await W.set_profile(W.default_profile("切桶"), "cut")
            return W.G.preset_key, W.G.profile["name"]
        finally:
            W.G.bucket_up = up_bak
            W.G.profile.clear()
            W.G.profile.update(bak)

    assert run_async(go()) == ("cut", "切桶")


def test_set_profile_survives_wake_set_error():
    """唤醒事件坏掉：切换本身仍要生效（挂起的连接靠代数兜底）。"""
    async def go():
        bak = dict(W.G.profile)
        wake_bak = W.G.wake

        class _BadWake:
            def set(self):
                raise RuntimeError("事件坏了")

        W.G.wake = _BadWake()
        try:
            await W.set_profile(W.default_profile("切醒"), "wake")
            return W.G.preset_key
        finally:
            W.G.wake = wake_bak
            W.G.profile.clear()
            W.G.profile.update(bak)

    assert run_async(go()) == "wake"


def test_set_profile_swallows_flap_task_error():
    """上一支 flap 任务自己崩了：切换场景不能被它带崩。"""
    async def go():
        bak = dict(W.G.profile)
        task_bak = W.G.flap_task

        async def _boom():
            raise RuntimeError("flap 崩了")

        W.G.flap_task = asyncio.create_task(_boom())
        try:
            await W.set_profile(W.default_profile("切flap"), "flap")
            return W.G.preset_key, W.G.flap_task
        finally:
            if W.G.flap_task is not None:
                W.G.flap_task.cancel()
            W.G.flap_task = task_bak
            W.G.profile.clear()
            W.G.profile.update(bak)

    key, task = run_async(go())
    assert key == "flap"
    assert task is None, "崩掉的 flap 任务必须被清掉，否则下次切换还会 await 它"


class _FakeServer:
    def __init__(self, name, close_raises=False):
        self.name = name
        self.close_raises = close_raises
        self.closed = False

    def close(self):
        self.closed = True
        if self.close_raises:
            raise OSError("关不掉")

    async def wait_closed(self):
        pass


def _patch_bind(monkeypatch, plan):
    """plan: {host: "ok" | "fail" | _FakeServer 或它们的列表}，按调用顺序消耗。

    同一个 host 可能要绑两次（先失败、关旧监听后重试），所以允许给列表。
    """
    import asyncio as _aio
    seq = {h: (list(v) if isinstance(v, list) else [v]) for h, v in plan.items()}
    calls = []

    async def fake(handler, host, port, **kw):
        calls.append(host)
        acts = seq.get(host) or ["ok"]
        act = acts.pop(0) if len(acts) > 1 else acts[0]
        if act == "fail":
            raise OSError("bind 失败")
        return act if isinstance(act, _FakeServer) else _FakeServer(host)

    monkeypatch.setattr(_aio, "start_server", fake)
    return calls


def test_restart_proxy_raises_when_no_old_listener(monkeypatch):
    """首次启动就绑不上：没有旧监听可恢复，必须把错误抛给调用方。"""
    bak = (W.G.proxy_server, W.G.proxy_host)
    _patch_bind(monkeypatch, {"127.0.0.1": "fail"})
    try:
        W.G.proxy_server = None
        with pytest.raises(OSError):
            run_async(W.restart_proxy("127.0.0.1"))
    finally:
        W.G.proxy_server, W.G.proxy_host = bak


def test_restart_proxy_tolerates_close_error_and_rebinds(monkeypatch):
    """Windows 上同端口换绑要先关旧监听；关的时候报错不该挡住换绑。"""
    bak = (W.G.proxy_server, W.G.proxy_host)
    calls = _patch_bind(monkeypatch, {"0.0.0.0": ["fail", "ok"]})
    old = _FakeServer("old", close_raises=True)
    try:
        W.G.proxy_server = old
        got = run_async(W.restart_proxy("0.0.0.0"))
    finally:
        W.G.proxy_server, W.G.proxy_host = bak
    assert got == "0.0.0.0"
    assert calls == ["0.0.0.0", "0.0.0.0"], calls


def test_restart_proxy_reports_unrecoverable_bind(monkeypatch):
    """新地址绑不上、旧地址也绑不回来：置空并抛错，界面据此提示。"""
    bak = (W.G.proxy_server, W.G.proxy_host)
    _patch_bind(monkeypatch, {"0.0.0.0": "fail", "127.0.0.1": "fail"})
    try:
        W.G.proxy_server = _FakeServer("old")
        with pytest.raises(OSError):
            run_async(W.restart_proxy("0.0.0.0"))
        assert W.G.proxy_server is None
    finally:
        W.G.proxy_server, W.G.proxy_host = bak


def test_restart_proxy_restores_old_address_on_failure(monkeypatch):
    """新地址绑不上但旧地址还能绑：恢复旧监听，返回旧地址而不是目标地址。"""
    bak = (W.G.proxy_server, W.G.proxy_host)
    _patch_bind(monkeypatch, {"0.0.0.0": "fail"})
    try:
        W.G.proxy_server = _FakeServer("old")
        W.G.proxy_host = "127.0.0.1"
        with pytest.raises(OSError):
            run_async(W.restart_proxy("0.0.0.0"))
        assert W.G.proxy_host == "127.0.0.1"
        assert W.G.proxy_server is not None
    finally:
        W.G.proxy_server, W.G.proxy_host = bak


def test_restart_proxy_logs_lan_open(monkeypatch):
    """绑到非回环地址要留一条事件：用户要能确认「同网段可直连」。"""
    bak = (W.G.proxy_server, W.G.proxy_host)
    before = len(W.G.events)
    _patch_bind(monkeypatch, {})
    try:
        W.G.proxy_server = _FakeServer("old", close_raises=True)
        run_async(W.restart_proxy("192.0.2.10"))
    finally:
        W.G.proxy_server, W.G.proxy_host = bak
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("局域网代理已开启" in m for m in msgs), msgs
