# -*- coding: utf-8 -*-
"""明文代理的 keep-alive 转发：`http_keepalive_relay` / `_send_down` / `_reconnect`。

为什么单独一组：这条路径和 CONNECT 隧道是两套实现。隧道里是裸字节搬运，
明文代理要自己解每个请求的边界、复用上游连接、逐块注入下行参数。以前只有
`tests/_t_keepalive.py` 这个手动脚本覆盖（文件名不以 test_ 开头，pytest 从不
收集），于是 `_send_down` 的 59 行、`_reconnect` 的 15 行长期是 0 覆盖 ——
偏偏这两处承载着「第 2 个请求还吃不吃弱网参数」这种用户能直接感知的行为。

断言口径：判**代理有没有做该做的事**（复用 / 重连 / 拒绝 / 注入），
不判时序精确值 —— 时序只给下界，避免 CI 机器慢一点就红。
"""
import socket
import time

from support import HttpReader, send_plain


def _open(engine, timeout=15):
    return socket.create_connection(engine.proxy, timeout=timeout)


def _host_of(origin, host=None):
    return "%s:%d" % (host or origin.host, origin.port)


def _get(sock, reader, origin, path, extra=(), host=None):
    """在同一条连接上发一个 GET，读完整条响应。

    reader 必须在整条连接上复用：它自带读缓冲，每次新建会把上一次多读到的
    字节（pipelining 或内核合并）丢掉，表现成「随机少一截正文」。
    """
    send_plain(sock, "GET", origin.url(path) if host is None
               else "http://%s:%d%s" % (host, origin.port, path),
               _host_of(origin, host), extra=extra)
    return reader.response()


def _free_port():
    """拿一个确定没人监听的端口（先绑再放），用来制造「上游连不上」。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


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


# ---------------------------------------------------------------- 下行注入

def test_second_request_still_gets_downstream_latency(engine, http_origin):
    """第 2 个及以后的请求仍要吃下行延迟。

    只在首个请求上注入的话，浏览器/App 复用连接后所有后续请求都变成直连 ——
    弱网场景「越用越快」，测出来的数据全是假的。
    """
    engine.apply(latency_down_ms=300, latency_up_ms=0, jitter_ms=0)
    s = _open(engine, timeout=20)
    try:
        rd = HttpReader(s)
        _get(s, rd, http_origin, "/cl?n=1")          # 预热：建连本身也要时间
        t0 = time.monotonic()
        status, _h, _b = _get(s, rd, http_origin, "/cl?n=1")
        dt = time.monotonic() - t0
    finally:
        s.close()
    assert status == 200, status
    assert dt >= 0.25, "第 2 个请求只用了 %.0fms，下行延迟没生效" % (dt * 1000,)


def test_keepalive_path_honours_down_kbps(engine, http_origin):
    """keep-alive 路径上的下行限速要对第 2+ 个请求同样生效。"""
    engine.apply(down_kbps=512, latency_down_ms=0, jitter_ms=0)
    s = _open(engine, timeout=30)
    try:
        rd = HttpReader(s)
        _get(s, rd, http_origin, "/cl?n=1")
        t0 = time.monotonic()
        status, _h, body = _get(s, rd, http_origin, "/cl?n=100")
        dt = time.monotonic() - t0
    finally:
        s.close()
    need = 100 * 1024 * 8 / 512000.0
    assert status == 200, status
    assert len(body) == 100 * 1024, len(body)
    assert dt >= need * 0.6, \
        "100KB 只用了 %.2fs（512kbps 理论 %.2fs）：限速没生效" % (dt, need)


def test_second_request_reject_pct_returns_502(engine, http_origin):
    """每请求的「拒连」故障：第二个请求要回 502。

    只在首请求上判 reject_pct 的话，keep-alive 客户端第一次成功之后
    就再也不会被拒 —— 用户看到「设了 100% 拒连还能上网」。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        engine.apply(reject_pct=100, latency_down_ms=0, jitter_ms=0)
        send_plain(s, "GET", http_origin.url("/cl?n=1"), _host_of(http_origin))
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 502, "第二个请求得到 %s（应为 502）" % (status2,)
    assert body2 == b"", body2


def test_second_request_dns_fail_returns_502(engine, http_origin):
    """每请求的 DNS 故障只影响域名目标，且第二个请求也要吃。

    首请求用 localhost（域名，不是 IP 字面量）建好连接，第二个请求目标
    不变 → 不触发重连，直接走每请求的故障判定。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1", host="localhost")
        assert status1 == 200, status1
        engine.apply(dns_fail_pct=100, latency_down_ms=0, jitter_ms=0)
        send_plain(s, "GET", "http://localhost:%d/cl?n=1" % http_origin.port,
                   "localhost:%d" % http_origin.port)
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 502, "DNS 故障下第二个请求得到 %s（应为 502）" % (status2,)
    assert body2 == b"", body2


def test_timeout_injection_on_second_request_is_interruptible(engine, http_origin):
    """每请求黑洞：挂住期间切场景要立刻放行，而不是等满 600 秒。

    不可中断的话，用户在黑洞里点「停止模拟」，那条请求仍会挂到客户端
    自己超时 —— 表现成「点了停止还在卡」。
    """
    s = _open(engine, timeout=25)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        engine.apply(timeout_pct=100, latency_down_ms=0, jitter_ms=0)
        send_plain(s, "GET", http_origin.url("/cl?n=2"), _host_of(http_origin))
        time.sleep(0.4)                       # 让引擎进到 nap 里
        engine.apply(latency_down_ms=0, jitter_ms=0)   # 代数 +1：唤醒
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 200, "唤醒后第二个请求得到 %s" % (status2,)
    assert len(body2) == 2048, len(body2)


def test_malformed_request_line_on_second_request_drops_connection(engine, http_origin):
    """第二个请求的请求行不是「方法 目标 版本」三段：断开，不猜。

    猜下去只能瞎编一个目标，等于把客户端的错误变成代理的越权转发。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        s.sendall(b"GARBAGE\r\n\r\n")
        s.settimeout(5)
        assert s.recv(4096) == b"", "畸形请求行之后连接还开着"
    finally:
        s.close()


def test_relative_target_on_second_request_drops_connection(engine, http_origin):
    """第二个请求用相对路径（没有 scheme/host）：断开。

    相对目标只能靠 Host 头补全，而 Host 头是可伪造的 —— 允许它等于让
    客户端用一条正常连接把请求导向任意主机。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, _b1 = _get(s, rd, http_origin, "/cl?n=1")
        assert status1 == 200, status1
        s.sendall(b"GET /relative HTTP/1.1\r\nHost: example.com\r\n\r\n")
        s.settimeout(5)
        assert s.recv(4096) == b"", "相对目标之后连接还开着"
    finally:
        s.close()


def test_expect_100_continue_is_answered_by_the_proxy(engine, http_origin):
    """带 Expect: 100-continue 的请求由代理自己回 100。

    原样转给上游的话：上游不发 100 时，客户端等 100、源站等正文，
    两边互等到超时 —— 每个大 POST 白亏一个客户端超时周期。
    """
    payload = b"hello"
    s = _open(engine, timeout=20)
    try:
        rd = HttpReader(s)
        s.sendall(("POST %s HTTP/1.1\r\nHost: %s\r\nContent-Length: %d\r\n"
                   "Expect: 100-continue\r\n\r\n"
                   % (http_origin.url("/echo"), _host_of(http_origin),
                      len(payload))).encode("latin1"))
        status1, _h1, _b1 = rd.response()
        assert status1 == 100, "代理没有先回 100，而是 %s" % (status1,)
        s.sendall(payload)
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 200, status2
    assert body2 == payload, body2


def test_upstream_silent_close_is_retried_after_reconnect(engine, http_origin):
    """上游发完响应就静默关连接（不声明 close）：下一个请求要重连重试。

    这是 keep-alive 复用最经典的竞态：代理以为连接还活着，写进去才发现
    对端已经关了。不重试的话，用户每隔几个请求就撞一次 502 —— 表现为
    「网站偶尔打不开」，而源站日志里一切正常。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        status1, _h1, body1 = _get(s, rd, http_origin, "/silent-close")
        assert status1 == 200, status1
        assert body1 == b"bye", body1
        status2, _h2, body2 = _get(s, rd, http_origin, "/cl?n=2")
    finally:
        s.close()
    assert status2 == 200, "静默关闭后第二个请求得到 %s（应为重连后 200）" % (status2,)
    assert len(body2) == 2048, len(body2)


def test_interim_response_is_forwarded_before_final(engine, http_origin):
    """1xx 临时响应要原样转给客户端，然后继续读最终响应。

    把 103 当最终响应的话，客户端拿到 103 就结束了，页面白屏；
    把 103 丢掉的话，Early Hints 的预加载优化失效。
    """
    s = _open(engine)
    try:
        rd = HttpReader(s)
        send_plain(s, "GET", http_origin.url("/interim"), _host_of(http_origin))
        status1, _h1, _b1 = rd.response()
        assert status1 == 103, "第一条响应是 %s（应为 103）" % (status1,)
        status2, _h2, body2 = rd.response()
    finally:
        s.close()
    assert status2 == 200, status2
    assert body2 == b"after-interim", body2


def test_downstream_loss_stalls_the_response(engine, http_origin):
    """下行丢包要真的产生停顿，而不是只把计数加一。

    只记数不停顿的话，用户看到「丢了 5% 的包」却感觉不到任何变化，
    测出来的时延数据也就不代表真实弱网。
    """
    engine.apply(loss_down_pct=100, stall_ms=120,
                 latency_down_ms=0, jitter_ms=0)
    s = _open(engine, timeout=20)
    try:
        t0 = time.monotonic()
        status, _h, body = _get(s, HttpReader(s), http_origin, "/cl?n=1")
        dt = time.monotonic() - t0
    finally:
        s.close()
    assert status == 200, status
    assert len(body) == 1024, len(body)
    assert dt >= 0.05, "loss_down_pct=100 却没停顿（%.0fms）" % (dt * 1000,)


def test_bypassed_connection_ignores_the_profile(engine, http_origin):
    """被排除在接管范围外的连接不许吃任何弱网参数。

    bypass 连接若还读 G.profile，「排除某个程序」就只是把它记进日志，
    实际照样限速 —— 用户拿它做对照实验（同一场景下被接管 vs 不接管）
    会得出完全错误的结论。
    """
    engine.apply(latency_down_ms=500, down_kbps=8, jitter_ms=0)
    engine.api.post("/api/scope", {"mode": "only", "list": ["nobody.exe"]})
    s = _open(engine, timeout=25)
    try:
        t0 = time.monotonic()
        status, _h, body = _get(s, HttpReader(s), http_origin, "/cl?n=8")
        dt = time.monotonic() - t0
    finally:
        s.close()
    assert status == 200, status
    assert len(body) == 8 * 1024, len(body)
    # 8KB 在 8kbps 下要 8 秒；直通应当远快于这个量级
    assert dt < 1.0, "未接管的连接被拖了 %.2fs，仍在按 G.profile 注入" % dt


def test_downstream_disconnect_aborts_the_connection(engine, http_origin):
    """下行 disconnect_pct=100：连接被掐断，客户端读不到完整正文。

    这条分支以前只写在 CONNECT 隧道里，明文 keep-alive 完全不模拟断连，
    于是「故障计数说断了 5 次，实际一次没断」。
    """
    engine.apply(disconnect_pct=100, latency_down_ms=0, jitter_ms=0)
    s = _open(engine, timeout=15)
    try:
        rd = HttpReader(s)
        try:
            _get(s, rd, http_origin, "/cl?n=64")
            got = True
        except (EOFError, ConnectionError, OSError):
            got = False
    finally:
        s.close()
    assert got is False, "disconnect_pct=100 却把 64KB 正文完整读完了"


# ---------------------------------------------------------------- 关闭语义

def test_client_connection_close_is_honoured(engine, http_origin):
    """客户端声明 Connection: close 后，代理应主动关闭连接。

    不关的话客户端会一直等 EOF，而服务端还在等下一个请求 —— 双方各等 30s。
    """
    s = _open(engine, timeout=15)
    try:
        status, _h, body = _get(s, HttpReader(s), http_origin, "/cl?n=1",
                                extra=["Connection: close"])
        assert status == 200, status
        assert len(body) == 1024, len(body)
        s.settimeout(5)
        assert s.recv(4096) == b"", "声明 close 后连接还开着"
    finally:
        s.close()
