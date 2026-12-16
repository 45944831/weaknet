# -*- coding: utf-8 -*-
"""usb_phone 错误注入回归：adb 失败 / 记录写失败 / 回滚失败时守住清理契约。

每条用例都断言「失败后手机与接管记录处于什么状态」：映射该撤的撤掉、
记录该退的退回、无法确认恢复时保留记录。全部用 `_usb_fakes.FakeAdb`
的 fail_on 或最小打桩注入，不需要真机。
"""
import ctypes
import os
import types

import pytest

import usb_phone as up

pytestmark = pytest.mark.unit

from _usb_fakes import SERIAL, fake  # noqa: E402,F401


# ---------------------------------------------------------------- connect 失败路径

def test_connect_reverse_command_error_restores_record(fake):
    """建映射的命令本身抛 AdbError：退回 pending 记录（无旧记录则删除）。"""
    fake.fail_on["reverse tcp:8888 tcp:8888"] = up.AdbError("reverse boom")
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "reverse"
    assert "reverse boom" in res["msg"]
    assert up.record_for(SERIAL) is None


def test_connect_readback_error_removes_created_reverse(fake, monkeypatch):
    """映射回读失败：本次建的映射必须撤掉，记录退回。"""
    calls = {"n": 0}

    def flaky(_adb, _serial, _timeout=up.ADB_TIMEOUT):
        calls["n"] += 1
        if calls["n"] == 1:
            return []
        raise up.AdbError("readback boom")

    monkeypatch.setattr(up, "reverse_pairs", flaky)
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "reverse"
    assert "回读端口映射失败" in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


def test_connect_readback_mismatch_removes_created_reverse(fake, monkeypatch):
    """回读到的端点不是 tcp:P -> tcp:P：按未生效处理并撤掉本次建的映射。"""
    calls = {"n": 0}

    def flaky(_adb, _serial, _timeout=up.ADB_TIMEOUT):
        calls["n"] += 1
        if calls["n"] == 1:
            return []
        return [("tcp:8888", "tcp:9999")]

    monkeypatch.setattr(up, "reverse_pairs", flaky)
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "reverse"
    assert "端口映射未生效" in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


def test_connect_record_write_failure_rolls_back_reverse(fake, monkeypatch):
    """正式记录落盘失败：撤掉刚建的映射，并退回上一次的记录。"""
    real_save = up.save_state
    calls = {"n": 0}

    def flaky_save(st):
        calls["n"] += 1
        if calls["n"] == 2:
            return False
        return real_save(st)

    monkeypatch.setattr(up, "save_state", flaky_save)
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "record"
    assert "接管记录写入失败" in res["msg"]
    assert "未能撤销" not in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


def test_connect_record_write_failure_keeps_pending_when_reverse_stuck(fake, monkeypatch):
    """记录失败且映射也撤不掉：保留 pending 记录，下次启动还能发现并清理。"""
    real_save = up.save_state
    calls = {"n": 0}

    def flaky_save(st):
        calls["n"] += 1
        if calls["n"] == 2:
            return False
        return real_save(st)

    monkeypatch.setattr(up, "save_state", flaky_save)
    fake.fail_on["reverse --remove tcp:8888"] = up.AdbError("remove boom")
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "record"
    assert "未能撤销" in res["msg"]
    rec = up.record_for(SERIAL)
    assert rec is not None and rec.get("pending") is True
    assert fake.reverses != []


def test_connect_put_proxy_error_rolls_back(fake):
    """写全局代理抛 AdbError：回滚代理字段并撤掉本次建的映射。"""
    fake.fail_on["settings put global http_proxy 127.0.0.1:8888"] = up.AdbError("put boom")
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "settings"
    assert "写入全局代理失败" in res["msg"] and "put boom" in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None
    assert "http_proxy" not in fake.proxy


def test_connect_verify_readback_error_rolls_back(fake, monkeypatch):
    """写代理后的回读抛 AdbError：回滚并保留记录（无法回读确认恢复）。"""
    inner = fake
    armed = {"on": False}

    def flaky_run(adb, args, timeout=None):
        a = [str(x) for x in args]
        if armed["on"] and a == ["-s", SERIAL, "shell", "settings", "get", "global", "http_proxy"]:
            raise up.AdbError("readback boom")
        res = inner(adb, args, timeout)
        if a[-4:] == ["put", "global", "http_proxy", "127.0.0.1:8888"]:
            armed["on"] = True
        return res

    monkeypatch.setattr(up, "run", flaky_run)
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "verify"
    assert "回读校验失败" in res["msg"] and "readback boom" in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is not None


def test_connect_verify_mismatch_rolls_back(fake, monkeypatch):
    """写代理返回成功但回读值不是它：按校验失败回滚并撤映射。"""
    monkeypatch.setattr(up, "_put_proxy", lambda *a, **k: (True, ""))
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "verify"
    assert "回读校验失败（期望 127.0.0.1:8888，实际 null" in res["msg"]
    assert fake.reverses == []
    assert up.record_for(SERIAL) is None


def test_connect_empty_serial_rejected(fake):
    res = up.connect(fake, "", 8888)
    assert res["ok"] is False and res["stage"] == "serial"
    assert "没有选中设备" in res["msg"]


# ---------------------------------------------------------------- 守护进程

def test_start_watch_rejects_missing_serial(fake):
    res = up.start_watch(fake, "", 8888)
    assert res["ok"] is False and res["msg"] == "没有设备"


def test_start_watch_reports_daemon_exited_immediately(fake):
    """守护进程 pid 读到了但 kill -0 失败：如实报「启动后立即退出」。"""
    fake.fail_on["shell kill -0"] = (1, "", "")
    res = up.start_watch(fake, SERIAL, 8888)
    assert res["ok"] is False
    assert "守护进程启动后立即退出" in res["msg"]


def test_start_watch_turns_adb_error_into_result(fake):
    fake.fail_on["push"] = up.AdbError("push boom")
    res = up.start_watch(fake, SERIAL, 8888)
    assert res["ok"] is False and "push boom" in res["msg"]


def test_start_watch_ignores_temp_cleanup_error(fake, monkeypatch):
    """临时脚本删不掉只是清理失败，不能把已启动的守护当成失败。"""
    def boom(_p):
        raise OSError("locked")

    monkeypatch.setattr(up.os, "remove", boom)
    res = up.start_watch(fake, SERIAL, 8888)
    assert res["ok"] is True and res["pid"] == fake.watch_pid


# ---------------------------------------------------------------- adb 读取 / 恢复

def test_read_proxy_turns_adb_error_into_empty(monkeypatch):
    def boom(*a, **k):
        raise up.AdbError("adb gone")

    monkeypatch.setattr(up, "run", boom)
    assert up.read_proxy("adb", SERIAL) == {
        "http_proxy": "", "global_http_proxy_host": "", "global_http_proxy_port": ""}


def test_version_returns_first_line_without_version_word(fake):
    """adb 输出没有 "Version" 字样时退回第一行，而不是空串。"""
    fake.fail_on["version"] = (0, "line-one\nline-two", "")
    assert up.version("adb") == "line-one"


def test_clear_proxy_collects_put_and_delete_errors(fake):
    """清代理时 put 与 delete 的 AdbError 都要收集起来，不能半途而废。"""
    fake.fail_on["settings put global http_proxy"] = up.AdbError("put boom")
    fake.fail_on["settings delete global http_proxy"] = up.AdbError("del boom")
    errs = up._clear_proxy(fake, SERIAL)
    assert any("put boom" in e for e in errs)
    assert any("del boom" in e for e in errs)


def test_restore_proxy_collects_errors_for_cleared_prev(fake):
    """原来没有代理：写 :0 与删主字段各自失败都要记进 errs。"""
    prev = {"http_proxy": "null", "global_http_proxy_host": "", "global_http_proxy_port": ""}
    fake.fail_on["settings put global http_proxy"] = up.AdbError("put boom")
    fake.fail_on["settings delete global http_proxy"] = up.AdbError("del boom")
    errs = up._restore_proxy(fake, SERIAL, prev)
    assert any("put boom" in e for e in errs)
    assert any("del boom" in e for e in errs)


def test_restore_proxy_reports_rejected_delete_for_cleared_prev(fake):
    """删除主字段返回非零（不是抛异常）：要变成可读的「清空代理失败」。"""
    prev = {"http_proxy": "null", "global_http_proxy_host": "", "global_http_proxy_port": ""}
    fake.fail_on["settings delete global http_proxy"] = (1, "", "denied")
    errs = up._restore_proxy(fake, SERIAL, prev)
    assert any("清空代理失败：denied" in e for e in errs)


def test_restore_proxy_treats_unsafe_value_as_cleared_and_collects_errors(fake):
    """被篡改的代理值不能拼进 shell：按清空处理，失败照样上报。"""
    prev = {"http_proxy": "bad;rm -rf /", "global_http_proxy_host": "", "global_http_proxy_port": ""}
    fake.fail_on["settings put global http_proxy"] = up.AdbError("put boom")
    fake.fail_on["settings delete global http_proxy"] = up.AdbError("del boom")
    errs = up._restore_proxy(fake, SERIAL, prev)
    assert any("原代理值不安全" in e for e in errs)
    assert any("put boom" in e for e in errs)
    assert any("del boom" in e for e in errs)


def test_restore_proxy_reports_rejected_delete_for_unsafe_value(fake):
    prev = {"http_proxy": "bad;rm -rf /", "global_http_proxy_host": "", "global_http_proxy_port": ""}
    fake.fail_on["settings delete global http_proxy"] = (1, "", "denied")
    errs = up._restore_proxy(fake, SERIAL, prev)
    assert any("清空代理失败：denied" in e for e in errs)


def test_rollback_captures_restore_proxy_exception(fake, monkeypatch):
    """回滚时 _restore_proxy 自己抛异常：记进 notes 并继续做回读与撤映射。"""
    def boom(*a, **k):
        raise RuntimeError("restore exploded")

    monkeypatch.setattr(up, "_restore_proxy", boom)
    rec = {"port": 8888, "proxy": "127.0.0.1:8888",
           "prev": {"http_proxy": "null"}, "reverse_created": False}
    notes = up._rollback(fake, SERIAL, rec)
    assert notes and "还原代理失败" in notes[0]


def test_remove_reverse_returns_truth_by_exception(fake):
    """_remove_reverse 只在抛异常时返回 False；rc 非零不抛不算失败。"""
    assert up._remove_reverse(fake, SERIAL, 8888, up.ADB_TIMEOUT) is True
    fake.fail_on["reverse --remove tcp:8888"] = up.AdbError("remove boom")
    assert up._remove_reverse(fake, SERIAL, 8888, up.ADB_TIMEOUT) is False


def test_clear_legacy_proxy_fields_swallows_adb_error(fake):
    fake.fail_on["settings delete global global_http_proxy_host"] = up.AdbError("boom")
    assert up._clear_legacy_proxy_fields(fake, SERIAL, up.ADB_TIMEOUT) is None


# ---------------------------------------------------------------- disconnect 错误路径

def test_disconnect_non_numeric_port_falls_back_to_zero(fake):
    """port 传坏值按 0 处理：不撤任何映射，但代理照常清干净。"""
    res = up.disconnect(fake, SERIAL, port="abc")
    assert res["port"] == 0
    assert res["state"] == "restored"


def test_disconnect_collects_restore_proxy_adb_error(fake, monkeypatch):
    """有记录时 _restore_proxy 抛 AdbError：记入 errs，保留映射与记录。"""
    up._remember(SERIAL, {"port": 8888, "proxy": "127.0.0.1:8888",
                          "prev": {"http_proxy": "null"}, "reverse_created": True})
    fake.reverses = [("tcp:8888", "tcp:8888")]

    def boom(*a, **k):
        raise up.AdbError("restore boom")

    monkeypatch.setattr(up, "_restore_proxy", boom)
    res = up.disconnect(fake, SERIAL, port=8888)
    assert res["state"] == "failed"
    assert "restore boom" in res["msg"]
    assert fake.reverses != []
    assert up.record_for(SERIAL) is not None


def test_disconnect_collects_clear_proxy_adb_error(fake, monkeypatch):
    """没有记录时 _clear_proxy 抛 AdbError：记入 errs，状态 failed。"""
    def boom(*a, **k):
        raise up.AdbError("clear boom")

    monkeypatch.setattr(up, "_clear_proxy", boom)
    res = up.disconnect(fake, SERIAL, port=0)
    assert res["state"] == "failed"
    assert "clear boom" in res["msg"]


def test_disconnect_reports_reverse_remove_rejected(fake):
    """移除映射返回非零且不是 not found：记为失败，记录保留。"""
    up._remember(SERIAL, {"port": 8888, "proxy": "127.0.0.1:8888",
                          "prev": {"http_proxy": "null"}, "reverse_created": True})
    fake.reverses = [("tcp:8888", "tcp:8888")]
    fake.fail_on["reverse --remove tcp:8888"] = (1, "", "permission denied")
    res = up.disconnect(fake, SERIAL, port=8888)
    assert res["state"] == "failed"
    assert "移除端口映射失败：permission denied" in res["msg"]


def test_disconnect_collects_reverse_remove_adb_error(fake):
    """移除映射抛 AdbError：记入 errs，不能中断后续清理。"""
    up._remember(SERIAL, {"port": 8888, "proxy": "127.0.0.1:8888",
                          "prev": {"http_proxy": "null"}, "reverse_created": True})
    fake.reverses = [("tcp:8888", "tcp:8888")]
    fake.fail_on["reverse --remove tcp:8888"] = up.AdbError("remove boom")
    res = up.disconnect(fake, SERIAL, port=8888)
    assert res["state"] == "failed"
    assert "remove boom" in res["msg"]


# ---------------------------------------------------------------- 记录 / 进程判活

def test_state_file_falls_back_to_cwd_when_home_lookup_fails(monkeypatch):
    def boom(_path):
        raise OSError("no home")

    monkeypatch.setattr(up.os.path, "expanduser", boom)
    p = up._state_file()
    assert p.endswith("weaknet_usb_state.json") and not os.path.isabs(p)


def test_forget_and_remember_swallow_lock_errors(monkeypatch):
    def boom(_path):
        raise OSError("locked")

    monkeypatch.setattr(up, "file_transaction", boom)
    assert up.forget("x") is False
    assert up._remember("x", {}) is False


def test_pid_alive_false_when_win32_query_fails(monkeypatch):
    """GetExitCodeProcess 返回失败：按死进程处理，不能误判存活。"""
    if os.name != "nt":
        pytest.skip("Win32 专属分支")
    k = types.SimpleNamespace(
        OpenProcess=lambda *a: 123,
        GetExitCodeProcess=lambda h, ref: 0,
        CloseHandle=lambda h: 1,
    )
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=k), raising=False)
    assert up._pid_alive(os.getpid()) is False


def test_pid_alive_false_when_win32_api_raises(monkeypatch):
    if os.name != "nt":
        pytest.skip("Win32 专属分支")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(), raising=False)
    assert up._pid_alive(os.getpid()) is False


# ---------------------------------------------------------------- 其余边界分支

def test_version_returns_empty_when_adb_rc_nonzero(fake):
    """adb version 返回非零：不解析输出，返回空串。"""
    fake.fail_on["version"] = (1, "Version 9.9.9", "error")
    assert up.version("adb") == ""


def test_list_devices_ignores_token_without_colon(fake):
    """devices -l 的附加字段没有冒号时跳过，不能把整个设备丢掉。"""
    fake.devices_out = ("List of devices attached\n"
                        "A1\tdevice model:M1 weird-token\n")
    got = up.list_devices("adb")
    assert got["devices"][0]["serial"] == "A1"
    assert got["devices"][0]["model"] == "M1"


def test_reverse_pairs_skips_lines_without_two_tcp_tokens(fake):
    """reverse --list 里只有一个 tcp: token 或没有的行要跳过。"""
    fake.fail_on["reverse --list"] = (
        0, "host-0 tcp:8888\ngarbage line\nhost-1 tcp:8888 tcp:9999\n", "")
    assert up.reverse_pairs("adb", SERIAL) == [("tcp:8888", "tcp:9999")]


def test_connect_reverse_rejected_without_port_in_use_hint(fake):
    """reverse 返回非零且不是端口占用：报原始错误，不误报 WeakNet.apk。"""
    fake.fail_on["reverse tcp:8888 tcp:8888"] = (1, "", "protocol fault")
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "reverse"
    assert "端口映射失败：protocol fault" in res["msg"]
    assert "WeakNet.apk" not in res["msg"]
    assert up.record_for(SERIAL) is None


def test_connect_readback_error_keeps_foreign_reverse(fake, monkeypatch):
    """已有映射不是本次建的（created=False）：回读失败也不能撤别人的映射。"""
    fake.reverses = [("tcp:8888", "tcp:8888")]
    calls = {"n": 0}

    def flaky(_adb, _serial, _timeout=up.ADB_TIMEOUT):
        calls["n"] += 1
        if calls["n"] == 1:
            return [("tcp:8888", "tcp:8888")]
        raise up.AdbError("readback boom")

    monkeypatch.setattr(up, "reverse_pairs", flaky)
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "reverse"
    assert "回读端口映射失败" in res["msg"]
    assert fake.reverses == [("tcp:8888", "tcp:8888")]


def test_connect_readback_mismatch_keeps_foreign_reverse(fake, monkeypatch):
    """已有映射不是本次建的：回读端点不一致也不能撤别人的映射。"""
    fake.reverses = [("tcp:8888", "tcp:8888")]
    calls = {"n": 0}

    def flaky(_adb, _serial, _timeout=up.ADB_TIMEOUT):
        calls["n"] += 1
        if calls["n"] == 1:
            return [("tcp:8888", "tcp:8888")]
        return [("tcp:8888", "tcp:9999")]

    monkeypatch.setattr(up, "reverse_pairs", flaky)
    res = up.connect(fake, SERIAL, 8888)
    assert res["ok"] is False and res["stage"] == "reverse"
    assert "端口映射未生效" in res["msg"]
    assert fake.reverses == [("tcp:8888", "tcp:8888")]


def test_status_reports_reverse_and_cleared_proxy(fake):
    """status：映射存在为 True；代理读回 "null" 视为未设置。"""
    fake.reverses = [("tcp:8888", "tcp:8888")]
    r = up.status(fake, SERIAL, 8888)
    assert r["reverse"] is True
    assert r["proxy"] == ""
    assert r["owned"] is False
    fake.proxy["http_proxy"] = "10.0.0.1:8080"
    assert up.status(fake, SERIAL, 8888)["proxy"] == "10.0.0.1:8080"
