# -*- coding: utf-8 -*-
"""引擎入口/底座的低覆盖分支补测。

目标模块：wn_ports.py（80%）/ wn_serve.py（79%）/ wn_store.py（88%）。
这些模块缺的行几乎都是「正常路径不会走」的异常兜底与分支，
用 monkeypatch 在进程内直接触发，不起真进程、不碰真网络。

与 e2e_journey / multi_instance 的区别：那两个起真进程走 main() 的
真实端口占用路径；这里补的是它们跑不到、但属于纯逻辑的分支。
"""
import asyncio
import os
import sys
import types

import pytest

pytestmark = pytest.mark.unit

import wn_ports as WP
import wn_serve as SV
import wn_store as ST
from support import run_async

# ---------------------------------------------------------------- wn_ports


def test_can_bind_returns_false_when_port_taken(monkeypatch):
    """端口被占用：bind 抛 OSError → 返回 False（L10-11）。"""

    class TakenSocket:
        def __init__(self, *a, **kw):
            pass

        def bind(self, addr):
            raise OSError("address already in use")

        def close(self):
            pass

    monkeypatch.setattr(WP.socket, "socket", lambda *a, **kw: TakenSocket())
    assert WP.can_bind(12345) is False


def test_detect_lan_ip_returns_socket_name_on_success(monkeypatch):
    """UDP connect 成功：返回内核选出的出口 IP（L24）。"""

    class RoutedSocket:
        def __init__(self, *a, **kw):
            pass

        def connect(self, addr):
            pass

        def getsockname(self):
            return ("192.168.1.42", 12345)

        def close(self):
            pass

    monkeypatch.setattr(WP.socket, "socket", lambda *a, **kw: RoutedSocket())
    assert WP.detect_lan_ip() == "192.168.1.42"


def test_can_bind_close_failure_is_tolerated(monkeypatch):
    """socket.close() 抛异常时 can_bind 仍返回探测结果（L15-16）。"""

    class CloseBomb:
        def __init__(self, *a, **kw):
            pass

        def bind(self, addr):
            return None

        def close(self):
            raise OSError("close failed on this platform")

    monkeypatch.setattr(WP.socket, "socket", lambda *a, **kw: CloseBomb())
    assert WP.can_bind(0) is True


def test_detect_lan_ip_falls_back_when_udp_connect_fails(monkeypatch):
    """UDP connect 失败（无网络/沙箱）时回退 127.0.0.1（L25-26）。"""

    class ConnectBomb:
        def __init__(self, *a, **kw):
            pass

        def connect(self, addr):
            raise OSError("no route to 8.8.8.8")

        def close(self):
            pass

    monkeypatch.setattr(WP.socket, "socket", lambda *a, **kw: ConnectBomb())
    assert WP.detect_lan_ip() == "127.0.0.1"


# ---------------------------------------------------------------- wn_store


class _FakeFcntl:
    LOCK_EX = 2
    LOCK_NB = 4
    LOCK_UN = 8

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def flock(self, fd, op):
        self.calls.append(op)
        if self.fail and op & self.LOCK_EX:
            raise OSError("would block")

    @staticmethod
    def install(monkeypatch, obj):
        # 关键：只替换 wn_store 模块看到的 os/sys.modules，绝不 patch 全局 os.name
        # （pytest 失败格式化会用 pathlib 按全局 os.name 造路径，改成 posix 会 INTERNALERROR）。
        fake_os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os)})
        fake_os.name = "posix"
        monkeypatch.setattr(ST, "os", fake_os)
        real_modules = dict(sys.modules)
        monkeypatch.setattr(sys, "modules", dict(real_modules, fcntl=obj))


def _reset_store_locks():
    ST._locks.clear()
    if hasattr(ST._local, "held"):
        del ST._local.held


def test_file_transaction_posix_lock_branch(tmp_path, monkeypatch):
    """os.name=posix 时走 fcntl.flock 加锁/解锁（L86-87、L105-106）。"""
    fake = _FakeFcntl()
    _FakeFcntl.install(monkeypatch, fake)
    _reset_store_locks()
    with ST.file_transaction(tmp_path / "r.lock"):
        pass
    assert fake.calls == [_FakeFcntl.LOCK_EX | _FakeFcntl.LOCK_NB, _FakeFcntl.LOCK_UN]


def test_file_transaction_lock_retry_then_timeout(tmp_path, monkeypatch):
    """POSIX 锁持续失败 + 超时 → TimeoutError（L90-93、L63）。"""
    fake = _FakeFcntl(fail=True)
    _FakeFcntl.install(monkeypatch, fake)
    _reset_store_locks()
    ticks = iter([0.0, 10.0])  # deadline 起点 + 第一次重试即超时
    # 只替换 wn_store 的 time 引用
    fake_time = types.SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda s: None)
    monkeypatch.setattr(ST, "time", fake_time)
    with pytest.raises(TimeoutError, match="其他实例正在操作接管记录"):
        with ST.file_transaction(tmp_path / "busy.lock", timeout=1):
            pass


def test_serialized_returns_failure_dict_on_timeout(tmp_path, monkeypatch):
    """serialized 装饰器把 TimeoutError 包成失败返回（L123）。"""
    path = tmp_path / "s.json"

    @ST.serialized(path.__str__)
    def work():
        pytest.fail("不应执行到函数体")

    monkeypatch.setattr(ST, "file_transaction",
                        lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("busy")))
    result = work()
    assert result == {"ok": False, "stage": "record", "state": "failed", "msg": "busy"}


# ---------------------------------------------------------------- wn_serve


def test_slow_probe_swallows_set_debug_and_log_failures(monkeypatch):
    """慢回调探针：set_debug / log 抛异常都不能挡住服务启动（L100-101、L105-106）。"""
    monkeypatch.setenv("WN_SLOW_CB_MS", "50")

    class ExplodingLoop:
        def set_debug(self, flag):
            raise RuntimeError("debug mode unavailable")

        slow_callback_duration = 0

    # 注入一个 set_debug 会抛的 loop；log 也抛——两处 except 都要走到
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: ExplodingLoop())
    monkeypatch.setattr(SV, "log", lambda msg: (_ for _ in ()).throw(RuntimeError("log down")))
    SV._enable_slow_callback_probe()   # 不抛就是通过


def test_serve_ctrl_start_failure_closes_proxy(monkeypatch):
    """ctrl 口启动失败时先关掉 proxy 再 re-raise（L52-55）。"""
    closed = {"proxy": False, "waited": False}

    class FakeProxy:
        def close(self):
            closed["proxy"] = True

        async def wait_closed(self):
            closed["waited"] = True

    async def fake_start_server(handler, host, port, **kw):
        if handler is SV.PX.handle_proxy:
            return FakeProxy()
        raise OSError("ctrl port busy")

    monkeypatch.setattr(SV.asyncio, "start_server", fake_start_server)
    monkeypatch.setattr(SV.SY, "release_stale_sysproxy", lambda port: None)
    monkeypatch.setattr(SV.ID, "init_identity", lambda: None)
    monkeypatch.setattr(SV, "_enable_slow_callback_probe", lambda: None)
    monkeypatch.setattr(SV.NU, "_tune_gc", lambda: None)

    async def go():
        with pytest.raises(OSError, match="ctrl port busy"):
            await SV.serve("127.0.0.1", 0, 18899)

    run_async(go())
    assert closed == {"proxy": True, "waited": True}


def test_serve_lan_log_and_share_failure_are_nonfatal(monkeypatch):
    """局域网 host 打日志 + 共享启动异常被吞掉（L65、L71-72）。"""
    logged = []
    monkeypatch.setattr(SV, "log_event", lambda cat, msg: logged.append((cat, msg)))

    class FakeServer:
        sockets = []

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def fake_start_server(handler, host, port, **kw):
        return FakeServer()

    async def fake_share():
        raise RuntimeError("share boom")

    monkeypatch.setattr(SV.asyncio, "start_server", fake_start_server)
    monkeypatch.setattr(SV.SY, "release_stale_sysproxy", lambda port: None)
    monkeypatch.setattr(SV.ID, "init_identity", lambda: None)
    monkeypatch.setattr(SV, "_enable_slow_callback_probe", lambda: None)
    monkeypatch.setattr(SV.NU, "_tune_gc", lambda: None)
    monkeypatch.setattr(SV.SH, "start_sharing", fake_share)

    async def go():
        # 把 idle_reap_loop / log_flush_loop 的协程直接 close，返回已完成的 Future：
        # 既不真起后台任务，也不破坏 asyncio.run 收尾对 create_task 返回值的期待。
        loop = asyncio.get_running_loop()

        def drop_task(coro):
            coro.close()
            fut = loop.create_future()
            fut.set_result(None)
            return fut

        monkeypatch.setattr(loop, "create_task", drop_task)
        return await SV.serve("192.168.1.9", 8899, 18899)

    proxy, ctrl = run_async(go())
    assert isinstance(proxy, FakeServer) and isinstance(ctrl, FakeServer)
    assert any(c == "config" and m.startswith("局域网代理已开启") for c, m in logged)
    assert any(c == "share" and "share boom" in m for c, m in logged)


# ---------------------------------------------------------------- wn_serve.main


class _StopWait:
    """替换 asyncio.Event：wait() 立即返回，让 main() 走到收尾而不真阻塞。"""

    def __init__(self):
        pass

    def wait(self):
        async def done():
            return True
        return done()


def _patch_main_common(monkeypatch, *, ctrl_busy=False, proxy_busy=False,
                       running=False, frozen=False):
    """给 main() 打一层统一的桩：参数、端口探测、serve、日志、Event。"""
    import argparse

    args = argparse.Namespace(host="127.0.0.1", proxy_port=8899, ctrl_port=18899)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", lambda self: args)
    monkeypatch.setattr(WP, "detect_lan_ip", lambda: "192.168.1.9")
    monkeypatch.setattr(SV.atexit, "register", lambda fn: None)
    monkeypatch.setattr(WP, "can_bind", lambda port, host: not (
        (ctrl_busy and port == 18899) or (proxy_busy and port == 8899)))
    monkeypatch.setattr(SV.NU, "is_weaknet_running", lambda port: running)
    monkeypatch.setattr(SV.NU, "find_free_port", lambda port, host, exclude=None: port + 1)
    monkeypatch.setattr(SV, "FROZEN", frozen)
    monkeypatch.setattr(SV, "log", lambda msg: None)
    monkeypatch.setattr(SV.asyncio, "Event", _StopWait)

    class S:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    async def fake_serve(host, proxy_port, ctrl_port):
        return S(), S()

    monkeypatch.setattr(SV, "serve", fake_serve)
    return args


def test_main_stops_silently_when_another_instance_runs(monkeypatch):
    """端口被占 + 对面是 WeakNet：FROZEN 下 input 被吞掉后正常退出（L137-140）。"""
    _patch_main_common(monkeypatch, ctrl_busy=True, running=True, frozen=True)
    monkeypatch.setattr("builtins.input", lambda prompt: (_ for _ in ()).throw(EOFError()))
    run_async(SV.main())   # 不抛、不卡住即为通过


def test_main_shifts_both_ports_without_collision(monkeypatch):
    """控制口/代理口都被占：各自顺延且避开对方（L144-151）。"""
    shifted = []
    _patch_main_common(monkeypatch, ctrl_busy=True, proxy_busy=True)

    def fake_find(port, host, exclude=None):
        shifted.append((port, exclude))
        return port + 1

    monkeypatch.setattr(SV.NU, "find_free_port", fake_find)

    async def check_ports(host, proxy_port, ctrl_port):
        assert ctrl_port == 18900 and proxy_port == 8900
        class S:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
        return S(), S()

    monkeypatch.setattr(SV, "serve", check_ports)
    run_async(SV.main())
    assert shifted == [(18899, (8899,)), (8899, (18900,))]


def test_main_signal_registration_failure_is_tolerated(monkeypatch):
    """signal.signal 抛异常（某些平台/嵌入环境）被吞掉，不影响启动（L154-161）。"""
    _patch_main_common(monkeypatch)

    def fail_signal(sig, handler):
        raise ValueError("signal not supported")

    monkeypatch.setattr(SV.signal, "signal", fail_signal)
    run_async(SV.main())   # 不抛即为通过
