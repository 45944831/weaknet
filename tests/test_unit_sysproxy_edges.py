# -*- coding: utf-8 -*-
"""Windows 系统代理接管测试：异常边界与 PID 探测。

从 `tests/test_unit_sysproxy.py` 按分节拆出；用例体与原文件逐字一致。
假注册表、FakeK32 与 `env` 夹具在 `tests/_sysproxy_fakes.py`。

`env` 夹具从共享模块 import 进来，pytest 能正常识别；ruff 会把它误判为
「形参覆盖未使用的导入」（F811），已在 ruff.toml 对这三个文件定点豁免。
"""
import sys

import pytest

import weaknet as W
import wn_sysproxy as sysproxy
import wn_base as B

pytestmark = pytest.mark.unit

from _sysproxy_fakes import env, PAC, FakeK32  # noqa: E402,F401  # env 只作为用例形参出现，ruff 看不到


def test_takeover_rolls_back_when_readback_disagrees(env, monkeypatch):
    """写成功但回读不一致（值没落地）→ 整套回滚，并返回失败。

    企业策略锁、安全软件都可能让 SetValueEx 返回成功而值不变。不校验就会
    「界面显示已接管、实际一点弱网都没加」。
    """
    reg, state, _lock = env
    reg.values = dict(PAC)
    before = dict(reg.values)

    def wininet_reverts():
        # 模拟「写进去了但系统把它改回去了」：回读时值与写入值不一致
        reg.values.clear()
        reg.values.update(before)

    monkeypatch.setattr(sysproxy, "_notify_proxy_changed", wininet_reverts)
    assert W.set_sysproxy(True) is False
    assert reg.values == before, "回读不一致时没回滚"
    assert not state.exists()
    assert W.G.sysproxy_on is False
    assert W.sysproxy_owned() is False


def test_takeover_succeeds_but_warns_when_record_cannot_be_saved(env, monkeypatch):
    """记账存不下（磁盘满 / 只读）：接管本身仍然算成功。

    内存里还有 prev，正常退出照样能还原；只有「异常退出」才退化成端口探测。
    因为落盘失败就拒绝接管，等于让用户在小容量磁盘上用不了这个功能。
    """
    reg, _state, _lock = env
    reg.values = dict(PAC)
    monkeypatch.setattr(sysproxy, "_sysproxy_state_write", lambda st: False)
    assert W.set_sysproxy(True) is True
    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1)
    assert W.G.sysproxy_prev is not None, "落盘失败时进程内备份必须留着"


def test_takeover_backfills_legacy_record_from_registry(env):
    """旧记账（3 键）在场且仍属于我们：补齐缺失字段时取当前注册表值。

    当前值就是用户原值（这几项当初没被改过）。不补的话，这次释放会把用户
    真实的 PAC 当成「我们自己写的」删掉。
    """
    import json
    reg, state, _lock = env
    reg.values = {"ProxyEnable": (1, 4),
                  "ProxyServer": ("127.0.0.1:8888", 1),
                  "ProxyOverride": (W.SYSPROXY_OVERRIDE, 1),
                  "AutoConfigURL": ("http://pac.corp/p.pac", 1)}
    old_written = {"ProxyEnable": [1, 4],
                   "ProxyServer": ["127.0.0.1:8888", 1],
                   "ProxyOverride": [W.SYSPROXY_OVERRIDE, 1]}
    old_prev = {"ProxyEnable": [1, 4],
                "ProxyServer": ["10.0.0.9:3128", 1],
                "ProxyOverride": ["*.corp;10.*", 1]}
    state.write_text(json.dumps({"version": 1, "pid": 1, "port": 8888,
                                 "written": old_written, "prev": old_prev,
                                 "at": 0}), encoding="utf-8")

    assert W.set_sysproxy(True) is True
    prev = json.loads(state.read_text(encoding="utf-8"))["prev"]
    assert prev["AutoConfigURL"] == ["http://pac.corp/p.pac", 1], \
        "补齐时没把当前注册表里的 PAC 当成用户原值"


def test_takeover_reports_lock_acquisition_error(env, monkeypatch):
    """抢锁本身抛异常：接管失败并返回 False，但异常不许冒到调用方。

    锁抛异常时继续往下写是危险的：另一个实例可能正持有锁并接管中，
    我们没有它的 prev，回滚会把它的配置写成我们猜的值。
    """
    reg, _state, _lock = env
    reg.values = dict(PAC)
    before = dict(reg.values)

    def boom():
        raise OSError("锁文件所在目录不可写")
    monkeypatch.setattr(sysproxy, "_sysproxy_lock_acquire", boom)
    assert W.set_sysproxy(True) is False
    assert reg.values == before, "抢锁失败却动了注册表"


def test_rollback_failure_is_swallowed(env):
    """回滚时写也失败（磁盘中途坏掉）：异常吞掉，返回失败而不是抛出去。

    回滚失败时已经无法保证「不留半套配置」，此时最要紧的是别让异常把
    调用方（控制接口 / GUI）带崩 —— 那样用户连「关闭接管」都点不了。
    """
    reg, _state, _lock = env
    reg.values = dict(PAC)
    reg.fail_after = 2                  # 前两个写成功，第三个起全失败（含回滚）
    assert W.set_sysproxy(True) is False
    assert W.G.sysproxy_written is None


def test_disable_only_reports_open_failure(env, monkeypatch):
    """打不开注册表键：返回 False，不假装成功。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4)}

    def boom(*a, **k):
        raise OSError("拒绝访问")
    monkeypatch.setattr(sys.modules["winreg"], "OpenKey", boom)
    assert W._sysproxy_disable_only() is False


def test_disable_only_reports_write_failure(env, monkeypatch):
    """写被拒：返回 False。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4)}

    def boom(*a, **k):
        raise PermissionError("策略锁定")
    monkeypatch.setattr(sys.modules["winreg"], "SetValueEx", boom)
    assert W._sysproxy_disable_only() is False


def test_disable_only_survives_close_failure(env, monkeypatch):
    """CloseKey 抛异常不影响结果：句柄关不掉不该让「已经关掉的代理」报失败。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4)}

    def boom(k):
        raise OSError("无效句柄")
    monkeypatch.setattr(sys.modules["winreg"], "CloseKey", boom)
    assert W._sysproxy_disable_only() is True
    assert reg.values["ProxyEnable"] == (0, 4)


def test_auto_release_skips_when_not_owned(env, monkeypatch):
    """没接管过：退出时不许动注册表。"""
    calls = []
    monkeypatch.setattr(sysproxy, "set_sysproxy", lambda on: calls.append(on) or True)
    W._auto_release_sysproxy()
    assert calls == [], "没接管却调了 set_sysproxy：%r" % (calls,)


def test_auto_release_releases_when_owned(env, monkeypatch):
    """接管中：退出时解除，避免代理指向已退出的端口。"""
    calls = []
    monkeypatch.setattr(sysproxy, "set_sysproxy", lambda on: calls.append(on) or True)
    W.G.sysproxy_on = True
    W._auto_release_sysproxy()
    assert calls == [False], calls


def test_auto_release_swallows_errors(env, monkeypatch):
    """解除失败不能把退出流程带崩（用户会以为关不掉窗口）。"""
    def boom(on):
        raise OSError("注册表炸了")
    monkeypatch.setattr(sysproxy, "set_sysproxy", boom)
    W.G.sysproxy_on = True
    W._auto_release_sysproxy()          # 不抛就是通过


def test_set_sysproxy_reports_open_key_failure(env, monkeypatch):
    """开不了 HKCU 的 Internet Settings：返回 False，不是抛异常。"""
    reg, _state, _lock = env

    def boom(*a, **k):
        raise OSError("拒绝访问")
    monkeypatch.setattr(sys.modules["winreg"], "OpenKey", boom)
    assert W.set_sysproxy(True) is False


def test_set_sysproxy_reports_inner_exception(env, monkeypatch):
    """接管/解除内部抛异常：返回 False 并留日志，不把异常抛给调用方。"""
    reg, _state, _lock = env

    def boom(k):
        raise RuntimeError("内部炸了")
    monkeypatch.setattr(sysproxy, "_sysproxy_takeover", boom)
    assert W.set_sysproxy(True) is False


def test_stale_rejects_non_numeric_port(env):
    """端口不是数字：跳过，不去猜。"""
    reg, _state, _lock = env
    assert W.release_stale_sysproxy("abc") is False
    assert W.release_stale_sysproxy(None) is False
    assert reg.writes == []


def test_stale_record_without_any_written_field(env):
    """记录里 written 是空的（损坏）：删记录退出，别按空记录乱还原。"""
    import json
    reg, state, _lock = env
    reg.values = dict(PAC)
    state.write_text(json.dumps({"version": 1, "pid": 1, "port": 8888,
                                 "written": {}, "prev": {}, "at": 0}),
                     encoding="utf-8")
    assert W.release_stale_sysproxy(8888) is False
    assert not state.exists()
    assert reg.values == PAC, "空记录不该动注册表"


def test_stale_record_with_bad_port_falls_back_to_argument(env):
    """记录里的 port 是垃圾值：用本次启动参数探测，而不是崩掉。"""
    import json
    reg, state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    st = json.loads(state.read_text(encoding="utf-8"))
    st["port"] = "abc"
    state.write_text(json.dumps(st), encoding="utf-8")
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == PAC


def test_stale_clears_record_when_nothing_is_ours(env):
    """注册表里没有一个字段还是我们写的（全被改回原值）：删记录，不写注册表。

    要求原值里 ProxyEnable=0 且带 PAC：ProxyEnable 若也是 1，我们写的 1 与原值
    无法区分，代码只能按「还是我们的」处理（这是设计上的已知不可判点）。
    """
    reg, state, _lock = env
    baseline = {"ProxyEnable": (0, 4),
                "ProxyServer": ("10.0.0.9:3128", 1),
                "ProxyOverride": ("*.corp;10.*", 1),
                "AutoConfigURL": ("http://pac.corp/p.pac", 1),
                "AutoDetect": (1, 4)}
    reg.values = dict(baseline)
    assert W.set_sysproxy(True) is True
    reg.values = dict(baseline)            # 全部回到原值
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    n = len(reg.writes)
    assert W.release_stale_sysproxy(8888) is False
    assert reg.writes[n:] == [], "没有属于我们的字段却写了注册表"
    assert not state.exists(), "记录没删掉，下次启动还会再走一遍"


def test_stale_restore_failure_keeps_record(env):
    """还原时写入被拒（策略锁定）：保留记录，下次启动再试。

    删记录假装处理过的话，用户就永久留在「ProxyEnable=1 指向死端口」的状态，
    再启动也救不回来。
    """
    reg, state, _lock = env
    reg.values = dict(PAC)
    assert W.set_sysproxy(True) is True
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    reg.fail_on = {"ProxyEnable"}
    assert W.release_stale_sysproxy(8888) is False
    assert state.exists(), "还原失败却把记录删了"


def test_stale_fallback_reports_disable_failure(env, monkeypatch):
    """退化路径关开关也失败：如实返回 False。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4),
                  "ProxyServer": ("127.0.0.1:8888", 1)}
    monkeypatch.setattr(sysproxy, "_sysproxy_disable_only", lambda: False)
    assert W.release_stale_sysproxy(8888) is False


def test_stale_fallback_skips_when_proxy_field_missing(env):
    """ProxyEnable 字段根本不存在：没有残留要清，不动注册表。

    注意判的是「字段缺失」而不是「值为 0」—— ProxyEnable=0 时仍会走一遍
    只写 0 的退化路径（幂等、无副作用），这是实现现状。
    """
    reg, _state, _lock = env
    reg.values = {"ProxyServer": ("127.0.0.1:8888", 1)}
    assert W.release_stale_sysproxy(8888) is False
    assert reg.writes == []


def test_pid_alive_rejects_bad_input():
    """非法 pid 一律当「不活」，不抛异常。"""
    for bad in (None, "", "abc", 0, -1):
        assert W._pid_alive(bad) is False, bad


def test_pid_alive_accepts_current_process():
    """当前进程必须判活 —— 判死会让锁被误认为残留而被抢走。"""
    import os
    assert W._pid_alive(os.getpid()) is True


def test_pid_alive_rejects_unused_pid():
    """一个不存在的 pid 判死。"""
    assert W._pid_alive(0x7FFFFFF0) is False


def test_pid_alive_posix_branch(monkeypatch):
    """非 Windows 走 os.kill(pid, 0)：存在为真、不存在为假。"""
    import os
    monkeypatch.setattr(sys, "platform", "linux")
    def fake_kill(pid, signal):
        assert signal == 0
        if pid != os.getpid():
            raise ProcessLookupError(pid)
    monkeypatch.setattr(os, "kill", fake_kill)
    assert W._pid_alive(os.getpid()) is True
    assert W._pid_alive(0x7FFFFFF0) is False


def test_pid_exe_name_returns_basename(monkeypatch):
    """查到全路径时只返回文件名：接管名单是按 exe 名匹配的。"""
    k = FakeK32()
    monkeypatch.setattr(B, "_kernel32", k)
    assert W._pid_exe_name(1234) == "app.exe"
    assert k.closed == [123], "句柄没关，长时间跑会泄漏"


def test_pid_exe_name_returns_none_when_open_fails(monkeypatch):
    """OpenProcess 拿不到句柄（进程已退出 / 权限不足）：返回 None。"""
    monkeypatch.setattr(B, "_kernel32", FakeK32(handle=0))
    assert W._pid_exe_name(1234) is None


def test_pid_exe_name_survives_open_exception(monkeypatch):
    """OpenProcess 抛异常：返回 None，不把异常带进连接处理。"""
    monkeypatch.setattr(B, "_kernel32", FakeK32(raise_open=True))
    assert W._pid_exe_name(1234) is None


def test_pid_exe_name_returns_none_when_query_fails(monkeypatch):
    """查询失败：返回 None（调用方按「未识别」处理）。"""
    monkeypatch.setattr(B, "_kernel32", FakeK32(ok=False))
    assert W._pid_exe_name(1234) is None


def test_pid_exe_name_survives_close_exception(monkeypatch):
    """CloseHandle 抛异常不影响已拿到的结果。"""
    monkeypatch.setattr(B, "_kernel32", FakeK32(raise_close=True))
    assert W._pid_exe_name(1234) == "app.exe"
