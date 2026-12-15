# -*- coding: utf-8 -*-
"""Windows 系统代理接管测试：接管与还原不变式。

从 `tests/test_unit_sysproxy.py` 按分节拆出；用例体与原文件逐字一致。
假注册表、FakeK32 与 `env` 夹具在 `tests/_sysproxy_fakes.py`。

`env` 夹具从共享模块 import 进来，pytest 能正常识别；ruff 会把它误判为
「形参覆盖未使用的导入」（F811），已在 ruff.toml 对这三个文件定点豁免。
"""
import json
import sys

import pytest

import weaknet as W
import wn_sysproxy as sysproxy

pytestmark = pytest.mark.unit

from _sysproxy_fakes import CORP, env, _winreg_with  # noqa: E402,F401  # env 只作为用例形参出现，ruff 看不到


def test_release_without_ownership_leaves_registry_untouched(env):
    """用户开着公司代理、从没接管过 → 解除必须什么都不做。

    这是原缺陷的核心：老代码无条件写 ProxyEnable=0，一进一出就把公司代理关了。
    """
    reg, _state, _lock = env
    before = dict(reg.values)
    assert W.set_sysproxy(False) is True
    assert reg.values == before
    assert reg.writes == [], "没有所有权时不该有任何写入"


def test_owned_is_false_for_foreign_proxy(env):
    reg, _state, _lock = env
    assert W.sysproxy_enabled() is True        # 系统代理确实开着
    assert W.sysproxy_owned() is False         # 但不是我们开的


def test_takeover_then_release_restores_original(env):
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1)
    assert reg.values["ProxyOverride"][0] == W.SYSPROXY_OVERRIDE
    assert W.sysproxy_owned() is True
    assert state.exists(), "接管必须落盘记账"

    assert W.set_sysproxy(False) is True
    assert reg.values == CORP, "必须逐字段还原成接管前的样子"
    assert not state.exists(), "还原后记账要删掉"
    assert W.sysproxy_owned() is False


def test_release_deletes_fields_that_did_not_exist_before(env, monkeypatch):
    """原来没有 ProxyOverride → 还原时要删掉，不能留一个我们自己造的值。"""
    reg, _state, _lock = env
    reg.values.pop("ProxyOverride")
    assert W.set_sysproxy(True) is True
    assert "ProxyOverride" in reg.values
    assert W.set_sysproxy(False) is True
    assert "ProxyOverride" not in reg.values


def test_repeated_takeover_keeps_original_prev(env, monkeypatch):
    """端口变了再接管一次，prev 仍是最初的用户配置，不能把自己写的值当原值。"""
    reg, _state, _lock = env
    assert W.set_sysproxy(True) is True
    monkeypatch.setattr(W.G, "proxy_port", 8899, raising=False)
    assert W.set_sysproxy(True) is True
    assert reg.values["ProxyServer"] == ("127.0.0.1:8899", 1)
    assert W.set_sysproxy(False) is True
    assert reg.values == CORP


def test_manual_change_after_takeover_is_preserved(env):
    """接管后用户手动换成别的代理 → 那个字段不能还原，开关也不能被关掉。"""
    reg, _state, _lock = env
    assert W.set_sysproxy(True) is True
    reg.values["ProxyServer"] = ("192.168.1.5:8080", 1)   # 用户手动改
    assert W.sysproxy_owned() is False

    assert W.set_sysproxy(False) is True
    assert reg.values["ProxyServer"] == ("192.168.1.5:8080", 1)
    # 代理地址已经指向别人的活代理，此时把 ProxyEnable 还原成 0 等于断网
    assert reg.values["ProxyEnable"] == (1, 4)


def test_disabled_by_user_after_takeover(env):
    """用户自己把开关关了：开关保持关闭，地址还原成原值。"""
    reg, _state, _lock = env
    assert W.set_sysproxy(True) is True
    reg.values["ProxyEnable"] = (0, 4)
    assert W.sysproxy_owned() is False
    assert W.set_sysproxy(False) is True
    assert reg.values["ProxyEnable"] == (0, 4)
    assert reg.values["ProxyServer"] == ("10.0.0.9:3128", 1)


def test_stale_state_restores_from_record(env, monkeypatch):
    """模拟上次被 taskkill：记账还在、注册表仍是我们的值、端口没人听。"""
    reg, _state, lock = env
    assert W.set_sysproxy(True) is True          # 留下记账
    # 模拟进程消失：内存镜像清空，只剩磁盘上的记录
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    assert lock.exists()

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == CORP, "应按记录原样还原，而不是只关开关"
    assert not _state.exists()


def test_owned_by_this_process_tracks_record_pid(env):
    """退出还原按「记录归谁」判，而不是按「注册表是否完全等于我们写的值」。"""
    reg, state, _lock = env
    assert W.sysproxy_owned_by_this_process() is False      # 还没接管
    assert W.set_sysproxy(True) is True
    assert W.sysproxy_owned_by_this_process() is True

    st = json.loads(state.read_text(encoding="utf-8"))
    st["pid"] = 1                                           # 模拟另一个实例写的记录
    state.write_text(json.dumps(st), encoding="utf-8")
    assert W.sysproxy_owned_by_this_process() is False, "别的进程的记录不能算我的"


def test_exit_release_still_restores_after_user_changed_one_field(env):
    """用户手动改了 ProxyOverride：注册表已不完全等于我们写的值。

    旧实现退出时只判 `sysproxy_owned()`，这里会变 False，于是根本不还原，
    用户退出后网络仍指向 127.0.0.1:8888 这个已经没人监听的端口。
    逐字段还原应当：地址还原、用户的改动保留。
    """
    reg, _state, _lock = env
    assert W.set_sysproxy(True) is True
    reg.values["ProxyOverride"] = ("*.corp;10.*;example.com", 1)   # 用户加的
    assert W.sysproxy_owned() is False, "前置条件：全等判定已失效"
    assert W.sysproxy_owned_by_this_process() is True

    assert W.set_sysproxy(False) is True
    assert reg.values["ProxyServer"] == CORP["ProxyServer"], "地址必须还原"
    assert reg.values["ProxyOverride"] == ("*.corp;10.*;example.com", 1), \
        "用户自己的改动要保留"


def test_stale_restore_puts_wpad_back_after_wininet_refresh(env, monkeypatch):
    """强杀重启后，用户原本开着的 WPAD 必须回来。

    WinINET 刷新会把 AutoDetect 删掉。崩溃恢复若按精确匹配判断「这个字段还是
    我们的」，就会认不出它，用户的原值永久丢失 —— 正常释放路径有补写，恢复
    路径以前没有。
    """
    reg, state, _lock = env
    reg.values["AutoDetect"] = (1, 4)          # 用户原本开着 WPAD
    monkeypatch.setattr(sysproxy, "_notify_proxy_changed",
                        lambda: reg.values.pop("AutoDetect", None))
    assert W.set_sysproxy(True) is True
    assert "AutoDetect" not in reg.values, "前置条件：刷新后系统删掉了 AutoDetect"

    # 模拟进程消失：内存镜像清空，只剩磁盘记录
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values["AutoDetect"] == (1, 4), "用户原本的 WPAD 必须还原"
    assert not state.exists()


def test_stale_state_skipped_when_port_listening(env, monkeypatch):
    """端口还有人监听 = 另一个实例在跑，它的接管有效，不能动。"""
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    monkeypatch.setattr(sysproxy, "can_bind", lambda p, h: False)
    assert W.release_stale_sysproxy(8888) is False
    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1)
    assert state.exists()


def test_stale_state_skipped_when_record_port_listening(env, monkeypatch):
    """上次跑在 8899、这次默认 8888：8899 上的实例还活着，不能还原它。

    探测端口必须取记录里的 port，而不是本次启动参数。用 8888 探测会得到
    「没人监听」，把另一个活实例的代理配置当成残留还原掉。
    """
    reg, state, _lock = env
    monkeypatch.setattr(W.G, "proxy_port", 8899, raising=False)
    assert W.set_sysproxy(True) is True
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    # 只有 8899 有人监听；8888 空闲
    monkeypatch.setattr(sysproxy, "can_bind", lambda p, h: p != 8899)

    assert W.release_stale_sysproxy(8888) is False
    assert state.exists()
    assert reg.values["ProxyServer"] == ("127.0.0.1:8899", 1)


def test_stale_state_keeps_foreign_server_but_cleans_ours(env):
    """代理地址被改成第三个值：保留它，但把我们改过的非路由字段还原。

    与 `_sysproxy_release` 的语义一致：ProxyServer 易主时不动
    开关 / PAC / 自动检测（那是别人正在用的活配置），但 ProxyOverride
    是我们写进去的，应该还回原值。
    """
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    reg.values["ProxyServer"] = ("127.0.0.1:7777", 1)
    assert W.release_stale_sysproxy(8888) is True
    assert not state.exists()
    assert reg.values["ProxyServer"] == ("127.0.0.1:7777", 1), "别人的代理不能动"
    assert reg.values["ProxyOverride"] == CORP["ProxyOverride"], "我们改过的要还回去"


def test_stale_state_finishes_partial_takeover(env):
    """接管写到一半被杀：已写的字段要回滚，未写的保持原值。

    这是崩溃注入探针在真实 kill 下复现的现场。老实现要求「所有字段都等于
    写入值」才还原，部分写入过不了这道门，于是删掉记录就走 —— ProxyEnable
    留在 1、ProxyServer 指向已退出的端口，整机断网。
    """
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    # 模拟只写了前两个字段（ProxyEnable / ProxyServer）就被杀
    reg.values["ProxyOverride"] = CORP["ProxyOverride"]
    reg.values.pop("AutoConfigURL", None)
    reg.values.pop("AutoDetect", None)
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == CORP, "部分接管也必须回到接管前"
    assert not state.exists()


def test_stale_state_restores_when_only_proxyenable_written(env):
    """最窄的部分接管：只写了开关就被杀，代理地址还是原值。

    这时 ProxyServer「不是我们写的」但等于原值，不能按易主处理 —— 否则
    开关留在 1，用户原本关着的代理被打开。
    """
    reg, state, _lock = env
    reg.values["ProxyEnable"] = (0, 4)
    assert W.set_sysproxy(True) is True
    reg.values["ProxyServer"] = ("10.0.0.9:3128", 1)
    reg.values["ProxyOverride"] = CORP["ProxyOverride"]
    reg.values.pop("AutoConfigURL", None)
    reg.values.pop("AutoDetect", None)
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == {"ProxyEnable": (0, 4),
                          "ProxyServer": ("10.0.0.9:3128", 1),
                          "ProxyOverride": ("*.corp;10.*", 1)}
    assert not state.exists()


def test_stale_state_finishes_partial_release(env):
    """还原写到一半被杀：剩下的字段必须继续还完。"""
    reg, state, _lock = env
    reg.values["ProxyEnable"] = (0, 4)          # 用户原本就关着代理
    assert W.set_sysproxy(True) is True
    # 模拟还原时只写回 ProxyEnable / ProxyServer 就被杀
    reg.values["ProxyEnable"] = (0, 4)
    reg.values["ProxyServer"] = ("10.0.0.9:3128", 1)
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == {"ProxyEnable": (0, 4),
                          "ProxyServer": ("10.0.0.9:3128", 1),
                          "ProxyOverride": ("*.corp;10.*", 1)}
    assert not state.exists()


def test_stale_recovery_keeps_foreign_field_but_restores_ours(env):
    """用户只改了 ProxyOverride：保留他的值，但把我们写的代理/开关还原。

    不能因为一个字段易主就整份记录作废 —— 那会把 ProxyEnable=1、
    ProxyServer 指向死端口的半套配置留在系统里。
    """
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    reg.values["ProxyOverride"] = ("*.user;10.*", 1)
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values["ProxyEnable"] == CORP["ProxyEnable"]
    assert reg.values["ProxyServer"] == CORP["ProxyServer"]
    assert reg.values["ProxyOverride"] == ("*.user;10.*", 1)
    assert not state.exists()


def test_stale_recovery_removes_lock_from_dead_process(env, monkeypatch):
    """锁里是死进程的 pid：还原完成后要清掉，不能永久留一个假占用者。"""
    reg, _state, lock = env
    assert W.set_sysproxy(True) is True
    lock.write_text("424242", encoding="utf-8")
    monkeypatch.setattr(sysproxy, "_pid_alive", lambda pid: False)
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == CORP
    assert not lock.exists()


def test_partial_write_rolls_back(env):
    """第三个字段写失败 → 前两个必须回滚，不能留半套配置。"""
    reg, state, _lock = env
    reg.fail_on = {"ProxyOverride"}
    assert W.set_sysproxy(True) is False
    assert reg.values == CORP, "部分写入失败必须回滚到原值"
    assert not state.exists()
    assert W.G.sysproxy_written is None
    assert W.sysproxy_owned() is False


def test_second_instance_refuses_when_lock_held(env, monkeypatch):
    """另一个活着的实例已经接管 → 本次不改注册表。"""
    reg, _state, lock = env
    lock.write_text("424242", encoding="utf-8")
    monkeypatch.setattr(sysproxy, "_pid_alive", lambda pid: int(pid) == 424242)
    before = dict(reg.values)
    assert W.set_sysproxy(True) is False
    assert reg.values == before
    assert reg.writes == []


def test_stale_lock_from_dead_process_is_taken_over(env, monkeypatch):
    """锁里是已退出的 pid → 视为残留，可以接管。"""
    reg, _state, lock = env
    lock.write_text("424242", encoding="utf-8")
    monkeypatch.setattr(sysproxy, "_pid_alive", lambda pid: False)
    assert W.set_sysproxy(True) is True
    assert lock.read_text(encoding="utf-8").strip() == str(__import__("os").getpid())


def test_legacy_residue_disables_only(env):
    """没有记账的老残留：只能关开关，且要求端口精确匹配。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4), "ProxyServer": ("127.0.0.1:8888", 1)}
    assert W.release_stale_sysproxy(8888) is True
    assert reg.values["ProxyEnable"] == (0, 4)
    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1)


def test_legacy_residue_rejects_substring_match(env):
    """127.0.0.1:8888.example 不是我们的端口，子串匹配会误伤。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4),
                  "ProxyServer": ("127.0.0.1:8888.example", 1)}
    assert W.release_stale_sysproxy(8888) is False
    assert reg.values["ProxyEnable"] == (1, 4)


def test_release_stale_ignores_zero_port(env):
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4), "ProxyServer": ("127.0.0.1:8888", 1)}
    assert W.release_stale_sysproxy(0) is False
    assert reg.values["ProxyEnable"] == (1, 4)


def test_non_windows_is_noop(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert W.set_sysproxy(True) is False
    assert W.sysproxy_enabled() is False
    assert W.sysproxy_owned() is False
    assert W.release_stale_sysproxy(8888) is False


def test_stale_returns_false_when_registry_unreadable(env, monkeypatch):
    """读不出当前代理（权限被策略锁）：什么都没做，也就没东西可还原。"""
    monkeypatch.setattr(sysproxy, "_reg_current", lambda: None)
    assert W.release_stale_sysproxy(8888) is False


def test_stale_reports_open_key_failure(env, monkeypatch):
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    logs = []
    monkeypatch.setattr(sysproxy, "log", lambda msg, *a, **k: logs.append(msg))

    real_open = reg.namespace().OpenKey
    calls = []

    def flaky(*a, **k):
        # 第一次是 _reg_current 的只读打开（必须成功，否则走不到还原）；
        # 第二次才是还原时的读写打开 —— 那一步才是要模拟失败的地方
        calls.append(1)
        if len(calls) > 1:
            raise PermissionError("策略锁定")
        return real_open(*a, **k)

    monkeypatch.setitem(sys.modules, "winreg", _winreg_with(reg, OpenKey=flaky))
    assert W.release_stale_sysproxy(8888) is False
    assert state.exists(), "打不开注册表就删记录，下次启动再也救不回来"
    assert any("残留还原" in m for m in logs), logs


def test_stale_survives_close_key_failure(env, monkeypatch):
    """CloseKey 失败只是句柄晚回收，还原本身已经成功，不能报失败。"""
    reg, _state, _lock = env
    assert W.set_sysproxy(True) is True
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False

    def boom(_k):
        raise OSError("句柄已失效")

    monkeypatch.setitem(sys.modules, "winreg", _winreg_with(reg, CloseKey=boom))
    assert W.release_stale_sysproxy(8888) is True
    assert reg.values == CORP


def test_legacy_residue_skipped_when_port_listening(env, monkeypatch):
    """无记账的老残留、代理指向我们、端口还有人听：可能是活实例，不动。"""
    reg, _state, _lock = env
    reg.values = {"ProxyEnable": (1, 4), "ProxyServer": ("127.0.0.1:8888", 1)}
    monkeypatch.setattr(sysproxy, "can_bind", lambda p, h: False)
    assert W.release_stale_sysproxy(8888) is False
    assert reg.values["ProxyEnable"] == (1, 4)


def test_lock_with_garbage_content_is_taken_over(env):
    """锁文件内容被写坏（断电/手工编辑）：当作没有持有者，继续接管。"""
    _reg, _state, lock = env
    lock.write_text("not-a-pid", encoding="utf-8")
    assert W._sysproxy_lock_acquire() is True
    assert lock.read_text(encoding="utf-8") == str(__import__("os").getpid())


def test_lock_creates_missing_parent_directory(env, monkeypatch, tmp_path):
    """记账目录被清理工具删掉：要自己建回来，不能直接放弃接管。"""
    nested = tmp_path / "gone" / "deeper"
    monkeypatch.setattr(sysproxy, "_sysproxy_sidecar", lambda name: nested / name)
    assert W._sysproxy_lock_acquire() is True
    assert (nested / W.SYSPROXY_LOCK_NAME).exists()


def test_lock_write_failure_degrades_to_lockless(env, monkeypatch):
    """锁写不了（目录只读 / 被占用）：退化到无锁接管，主功能不能瘫。"""
    _reg, _state, lock = env
    lock.mkdir()                       # 同名目录 → write_text 必然失败
    logs = []
    monkeypatch.setattr(sysproxy, "log", lambda msg, *a, **k: logs.append(msg))
    assert W._sysproxy_lock_acquire() is True
    assert any("锁不可用" in m for m in logs), logs


def test_auto_release_skips_takeover_owned_by_other_instance(env):
    """第二个实例退出不能解除第一个实例正在使用的接管（复审 02）。"""
    reg, state, _lock = env
    assert W.set_sysproxy(True) is True
    st = json.loads(state.read_text(encoding="utf-8"))
    st["pid"] = 1                    # 记录属于另一个（仍存活的）实例
    state.write_text(json.dumps(st), encoding="utf-8")
    W.G.sysproxy_on = False          # 本进程从未接管

    sysproxy._auto_release_sysproxy()

    assert reg.values["ProxyServer"] == ("127.0.0.1:8888", 1), "别的实例的接管不能被撤销"
    assert state.exists()


def test_takeover_rollback_failure_keeps_record(env):
    """写到一半失败且回滚也失败：记录必须保留，供下次启动按残留还原（复审 03）。"""
    reg, state, _lock = env
    reg.fail_after = 2               # 前两次写成功，之后全失败
    assert W.set_sysproxy(True) is False
    assert state.exists(), "回滚失败时删记录会把原值彻底弄丢"
    st = json.loads(state.read_text(encoding="utf-8"))
    assert st["prev"]["ProxyServer"] == list(CORP["ProxyServer"])


def test_stale_restore_keeps_record_when_autodetect_rewrite_rejected(env, monkeypatch):
    """系统刷新删掉 AutoDetect 后补写被拒：不能返回成功并删记录（复审 03）。"""
    reg, state, _lock = env
    reg.values["AutoDetect"] = (1, 4)
    monkeypatch.setattr(sysproxy, "_notify_proxy_changed",
                        lambda: reg.values.pop("AutoDetect", None))
    assert W.set_sysproxy(True) is True
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    reg.fail_on = {"AutoDetect"}     # 补写被策略拒绝

    assert W.release_stale_sysproxy(8888) is False
    assert state.exists(), "AutoDetect 没补回去，记录不能删"
    assert "AutoDetect" not in reg.values


def test_release_keeps_record_when_autodetect_rewrite_rejected(env, monkeypatch):
    """正常解除时刷新后补写 AutoDetect 失败：返回失败并保留记录（复审 03）。"""
    reg, state, _lock = env
    reg.values["AutoDetect"] = (1, 4)
    phase = {"release": False}

    def _refresh():
        reg.values.pop("AutoDetect", None)
        if phase["release"]:
            reg.fail_on = {"AutoDetect"}

    monkeypatch.setattr(sysproxy, "_notify_proxy_changed", _refresh)
    assert W.set_sysproxy(True) is True
    phase["release"] = True

    assert W.set_sysproxy(False) is False
    assert state.exists(), "AutoDetect 没补回去，记录不能删"
    assert "AutoDetect" not in reg.values
