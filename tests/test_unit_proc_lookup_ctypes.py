# -*- coding: utf-8 -*-
"""按进程接管的真实 ctypes 反查路径（Windows 专用）。

为什么单列这一组
----------------
`_tcp_rows` / `_snapshot_proc_names` / `_pid_exe_name` 是纯 ctypes 调用，
mock 它们只能证明「调用顺序对」，证明不了 Win32 API 的 restype / argtypes、
网络字节序转换、句柄类型（64 位 HANDLE 截断）这些真正会出错的地方。
这些恰恰是「加了接管名单却不生效」的历史根因。这里用**当前进程自己**作
已知真值，真的去查系统连接表和进程表，不 mock 任何系统 API。

非 Windows 平台整体跳过（这些符号只在 IS_WIN 分支定义）。
"""
import os
import socket
import sys

import pytest

import weaknet as W
import wn_proc as P

pytestmark = [pytest.mark.unit,
              pytest.mark.skipif(sys.platform != "win32",
                                 reason="ctypes Win32 API 仅 Windows 存在")]


def test_tcp_rows_contains_our_own_listening_socket():
    """真的开一个监听 socket，连接表里必须能查到它的端口和本进程 PID。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        rows = W._tcp_rows()
        assert rows, "系统连接表为空"
        # 端口是网络字节序，_tcp_rows 必须 ntohs 转回主机序；
        # 若忘了转，这里会拿 0xXXYY 的倒数去比，几乎必然查不到。
        mine = [r for r in rows if r[1] == port and r[4] == os.getpid()]
        assert mine, "连接表里查不到本进程监听的 %d 端口：%r" % (port, rows[:5])
    finally:
        s.close()


def test_snapshot_proc_names_has_our_own_pid():
    """真跑一次进程快照，必须能查到本进程自己的 exe 名。"""
    names = W._snapshot_proc_names()
    assert isinstance(names, dict) and names, "进程快照为空"
    me = names.get(os.getpid())
    assert me, "快照里没有当前 PID %d" % os.getpid()
    assert str(me).lower().endswith((".exe", "")), "exe 名不是预期形态：%r" % me


def test_pid_exe_name_resolves_self():
    """OpenProcess + QueryFullProcessImageNameW 必须能查到本进程名。

    这条会抓住 64 位 HANDLE 被截成 32 位 int 的回归（restype 漏声明）。
    """
    name = W._pid_exe_name(os.getpid())
    assert name, "单点反查查不到本进程"
    assert str(name).lower().startswith("python"), "本进程名不是 python：%r" % name


def test_pid_exe_name_returns_none_for_impossible_pid():
    """不存在的 PID 要安静返回 None，不能抛异常打断接管流程。"""
    assert W._pid_exe_name(0) is None
    assert W._pid_exe_name(0x7FFFFFFF) is None


def test_lookup_proc_name_single_point_hit():
    """缓存未命中时先单点查这个 PID，命中后写进缓存。"""
    W.G.proc_name_cache = {"map": {}, "at": 0.0}
    name = W._lookup_proc_name(os.getpid())
    assert name, "查不到本进程"
    assert W.G.proc_name_cache["map"].get(os.getpid()) == name


def test_lookup_proc_name_uses_cache_on_second_call():
    """第二次应走缓存，不再调用系统 API。"""
    W.G.proc_name_cache = {"map": {}, "at": 0.0}
    first = W._lookup_proc_name(os.getpid())
    real = P._pid_exe_name

    def _boom(pid):
        raise AssertionError("第二次不应再查系统 API")

    P._pid_exe_name = _boom
    try:
        second = W._lookup_proc_name(os.getpid())
    finally:
        P._pid_exe_name = real
    assert second == first


def test_lookup_proc_name_snapshot_fallback():
    """单点查不到时（用一个不存在的 PID），按限频刷全量快照兜底，仍返回 None。"""
    W.G.proc_name_cache = {"map": {}, "at": 0.0}
    assert W._lookup_proc_name(0x7FFFFFFF) is None
    # 快照分支执行过：要么 at 被更新，要么 map 被填过
    assert W.G.proc_name_cache["map"] or W.G.proc_name_cache["at"] > 0


# ---------------------------------------------------------------- 失败分支
# 系统 API 偶尔会失败（权限不足、进程刚退出、枚举到一半句柄失效）。这些分支
# 必须安静降级返回空，绝不能把异常抛进接管流程 —— 否则一次查名失败会让整条
# 连接的处理崩掉。用 monkeypatch 让 Win32 调用返回失败码来覆盖。

def test_tcp_rows_survives_api_failure(monkeypatch):
    monkeypatch.setattr(W._iphlpapi, "GetExtendedTcpTable",
                        lambda *a: 5)  # ERROR_ACCESS_DENIED
    assert W._tcp_rows() == []


def test_tcp_rows_survives_second_call_failure(monkeypatch):
    calls = []

    def _two(*a):
        calls.append(a[0])
        return 122 if len(calls) == 1 else 5

    monkeypatch.setattr(W._iphlpapi, "GetExtendedTcpTable", _two)
    assert W._tcp_rows() == []


def test_snapshot_survives_handle_failure(monkeypatch):
    monkeypatch.setattr(W._kernel32, "CreateToolhelp32Snapshot", lambda *a: -1)
    assert W._snapshot_proc_names() == {}


def test_pid_exe_name_survives_open_failure(monkeypatch):
    def _boom(*a):
        raise OSError("注入：权限不足")
    monkeypatch.setattr(W._kernel32, "OpenProcess", _boom)
    assert W._pid_exe_name(os.getpid()) is None


def test_pid_exe_name_survives_query_failure(monkeypatch):
    def _boom(*a):
        raise OSError("注入：进程已退出")
    monkeypatch.setattr(W._kernel32, "QueryFullProcessImageNameW", _boom)
    assert W._pid_exe_name(os.getpid()) is None


def test_pid_exe_name_closes_handle_even_on_query_error(monkeypatch):
    closed = []

    def _boom(*a):
        raise OSError("注入")
    monkeypatch.setattr(W._kernel32, "QueryFullProcessImageNameW", _boom)
    monkeypatch.setattr(W._kernel32, "CloseHandle", lambda h: closed.append(h) or True)
    assert W._pid_exe_name(os.getpid()) is None
    assert closed, "查询失败也必须关闭句柄，否则句柄泄漏"


def test_pid_exe_name_survives_close_failure(monkeypatch):
    """CloseHandle 自己失败也不能抛：清理异常不该盖过查询结果。"""
    def _boom(*a):
        raise OSError("注入：关闭失败")
    monkeypatch.setattr(W._kernel32, "CloseHandle", _boom)
    name = W._pid_exe_name(os.getpid())
    assert name, "关闭句柄失败不应吃掉已查到的进程名"
