# -*- coding: utf-8 -*-
"""并发与资源耗尽：真实 socket，不用 mock。

弱网工具的工作负载天然是「很多连接同时挂着」——浏览器一个页面就是十几个
连接，视频播放器更多。这类负载下的典型故障不是崩溃，而是：

  * 连接一多就互相拖死（某个全局锁/单协程串行处理）；
  * 反复开关之后任务/线程越积越多，跑一天才崩；
  * 半开连接（只发半个请求头）把监听堵住；
  * 切场景时另一个线程读到「正在被清空」的参数字典。

这些都是静默劣化，单连接用例永远测不出来。
"""
import asyncio
import os
import socket
import threading
import time

import pytest

from support import HttpReader, connect_via_proxy, wait_until

import weaknet as W

pytestmark = pytest.mark.integration

N_CONCURRENT = 100          # CI 是 2 核 runner，100 已足够暴露串行化问题


def _get_small(engine, origin, timeout=30.0):
    sock, pre = connect_via_proxy(engine.proxy, origin.host, origin.port,
                                  timeout=timeout)
    try:
        reader = HttpReader(sock, pre)
        sock.sendall(("GET /small HTTP/1.1\r\nHost: %s:%d\r\n"
                      "Connection: close\r\n\r\n"
                      % (origin.host, origin.port)).encode("latin1"))
        status, _h, body = reader.response()
        return status, body
    finally:
        sock.close()


def test_hundred_concurrent_connections_all_succeed(engine, http_origin):
    """100 条并发隧道：全部 200 且 body 正确。

    代理曾经在 accept 后同步做上游连接，慢源站会把后续连接全卡在队列里；
    改成每连接一个 task 之后，并发数应该只受 fd 上限约束。
    """
    results = []
    errors = []
    lock = threading.Lock()

    def one():
        try:
            st, body = _get_small(engine, http_origin)
            with lock:
                results.append((st, body))
        except Exception as e:                       # noqa: BLE001 - 要报原始异常
            with lock:
                errors.append(repr(e))

    t0 = time.monotonic()
    threads = [threading.Thread(target=one) for _ in range(N_CONCURRENT)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    elapsed = time.monotonic() - t0

    assert not errors, errors[:3]
    assert len(results) == N_CONCURRENT
    assert all(st == 200 and body == b"weaknet-origin-small" for st, body in results)
    # 串行处理 100 条会明显超过这个上限；这里只防「退化成一个一个做」
    assert elapsed < 30, "100 条并发用了 %.1fs，疑似串行化" % elapsed


def _task_count(loop):
    async def _n():
        return len(asyncio.all_tasks())
    return asyncio.run_coroutine_threadsafe(_n(), loop).result(10)


def test_repeated_limit_toggle_does_not_leak_tasks(engine, http_origin):
    """反复开关限速 60 次：后台任务数必须回到基线附近。

    /api/run 会起停组合播放、会话、令牌桶同步等一堆后台动作。任何一处
    忘了 cancel，开关一次漏一个 task，跑一天就是几千个空转协程。
    """
    # 先跑一轮，让惰性初始化的任务都起来，再取基线
    engine.api.post("/api/run", {"enable": True})
    engine.api.post("/api/run", {"enable": False})
    time.sleep(0.3)
    base = _task_count(engine.loop)

    for i in range(60):
        r = engine.api.post("/api/run", {"enable": bool(i % 2 == 0)})
        assert r.status == 200, r.body
    engine.api.post("/api/run", {"enable": False})
    time.sleep(0.8)
    after = _task_count(engine.loop)

    # 允许 5 个的浮动（会话收尾、日志 flush 之类），但不能是「每开关一次涨一个」
    assert after <= base + 5, "任务数从 %d 涨到 %d（60 次开关）" % (base, after)
    # 开关之后代理必须还能正常服务
    st, body = _get_small(engine, http_origin)
    assert st == 200 and body == b"weaknet-origin-small"


def test_slowloris_does_not_block_other_clients(engine, http_origin):
    """20 条只发半截请求头的连接，不能影响正常请求。"""
    half = []
    try:
        for _ in range(20):
            s = socket.create_connection(engine.proxy, timeout=10)
            s.sendall(b"CONNECT 127.0.0.1:1 HTTP/1.1\r\nHost: 127.0.0.1")  # 故意不发完
            half.append(s)
        time.sleep(0.5)

        t0 = time.monotonic()
        st, body = _get_small(engine, http_origin)
        elapsed = time.monotonic() - t0
        assert st == 200 and body == b"weaknet-origin-small"
        assert elapsed < 5, "半开连接把正常请求拖到 %.1fs" % elapsed
    finally:
        for s in half:
            try:
                s.close()
            except Exception:
                pass


def test_profile_swap_never_exposes_empty_dict(engine):
    """切场景时另一个线程读 G.profile，不能读到「清空到一半」的状态。

    set_profile 为了保证在途连接立刻生效，是原地 clear()+update() 同一个
    dict。读方（GUI 刷新、报告采样）如果正好落在两步之间，会看到空 dict，
    表现是界面参数瞬间全 0 或 KeyError。GIL 让这个窗口极小，但它是真实
    存在的 —— 这里用高频读把它逼出来。
    """
    bad = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            p = W.G.profile
            # 允许旧值或新值，但不允许缺字段/空 dict
            if len(p) != len(W.PARAM_SPECS) + 1 or "name" not in p:
                bad.append(dict(p))
                return
            for spec in W.PARAM_SPECS:
                if spec["key"] not in p:
                    bad.append(dict(p))
                    return

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    try:
        for i in range(400):
            prof = W.default_profile("并发%d" % (i % 3))
            prof["latency_down_ms"] = i % 500
            asyncio.run_coroutine_threadsafe(
                W.set_profile(prof, "u:prop"), engine.loop).result(10)
    finally:
        stop.set()
        th.join(5)

    assert not bad, "读到了半更新的 profile：%r" % (bad[0] if bad else None)


# ---------------------------------------------------------------- 短连接风暴

N_SHORT = 1000


def _handle_count():
    """本进程当前句柄数（仅 Windows；其它平台返回 None 跳过断言）。

    句柄 / fd 泄漏是「跑一天才崩」最典型的形态：前几百条一切正常，之后
    开始随机超时，重启一次又好了 —— 靠单条连接用例永远抓不到。
    """
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    n = wintypes.DWORD()
    if not k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(n)):
        return None
    return int(n.value)


def test_thousand_short_connections_recycle_resources(engine, http_origin):
    """1000 条「建连 - 请求 - 关闭」的短连接：全成功、账目归零、句柄不涨。

    这是最接近真实工作负载的形状：手机上的 App 基本是一个请求一条连接，
    测一轮就是几百上千条。要验的不是「能转发」（第一条就验过了），而是
    「第一千条和第 1 条一样快、一样干净」。

    单条成本里有一块**固有**开销：每条新连接都要反查「这条连接属于哪个
    进程」（GetExtendedTcpTable 全表扫描 + 一次重试等待），本机实测约
    24 ms。所以这里的耗时判据是**自校准**的 —— 拿预热那 20 条的均值当基线，
    涨到 2 倍以上才算问题。写死绝对阈值的话，换台机器就要么误报要么漏报；
    而「反查被改回同步」这种回归（本机 94 ms/条）会稳定超过 2 倍。
    """
    t_warm = time.monotonic()
    for _ in range(20):                 # 预热：把线程池 / 日志 sink 这些一次性资源建好
        st, body = _get_small(engine, http_origin)
        assert st == 200 and body == b"weaknet-origin-small"
    warm = (time.monotonic() - t_warm) / 20

    base = _handle_count()
    t0 = time.monotonic()
    for i in range(N_SHORT):
        st, body = _get_small(engine, http_origin)
        assert st == 200, "第 %d 条短连接失败：%s" % (i, st)
        assert body == b"weaknet-origin-small", "第 %d 条正文不对" % i
    elapsed = time.monotonic() - t0

    # 账目必须归零：G.active 里留一条，就是泄漏一个 writer + 一个上游连接
    assert wait_until(lambda: W.G.conns_active == 0 and not W.G.active, timeout=15), \
        "跑完仍有 %d 条在册（conns_active=%d）" % (len(W.G.active), W.G.conns_active)

    after = _handle_count()
    if base is not None:
        # 容差给到 80：Windows 的 proactor 会缓存少量 IOCP 句柄，不涨才是正常
        assert after - base <= 80, (
            "句柄从 %d 涨到 %d（%d 条短连接，耗时 %.1fs）"
            % (base, after, N_SHORT, elapsed))

    avg = elapsed / N_SHORT
    assert avg < warm * 2 + 0.02, (
        "单条成本从预热时的 %.1f ms 涨到 %.1f ms（%d 条之后），疑似慢性劣化"
        % (warm * 1000, avg * 1000, N_SHORT))

    # 风暴之后代理还得能用（不是「跑完就废」）
    st, body = _get_small(engine, http_origin)
    assert st == 200 and body == b"weaknet-origin-small"
