# -*- coding: utf-8 -*-
"""交叉状态：多种残留同时存在时的首次启动 + 组合播放中的唤醒兼容。

为什么需要这一层
----------------
已有测试都是「一次只坏一处」：存档坏了、或记账坏了、或锁坏了。真实用户遇到
的往往是叠加态 —— 上次强杀恰好发生在写记账和振动器之间，于是存档半截、系统
代理记账指向死端口、接管锁还挂着一个不存在的 PID。单坏一处能过不代表组合
态能过：恢复流程里先清哪个、谁依赖谁，只有叠加才暴露。

另一条是「组合播放到第 2 段时合盖休眠」。唤醒后系统时钟被同步（可能回拨
也可能快进），段时长与段序必须仍然正确 —— 这条把休眠半自动脚本里的检查
搬到自动化层，用可偏移时钟替身模拟唤醒瞬间的校时。
"""
import sys
import time
import types

import pytest

import weaknet as W
import wn_sysproxy as sysproxy

import wn_preset as P
import wn_base as B
import wn_scope as S
import wn_data as D  # noqa: E402
import wn_http as H  # noqa: E402
import wn_ctrl as C  # noqa: E402

pytestmark = pytest.mark.integration

# ---------------------------------------------------------------- 交叉损坏


class FakeReg:
    """内存注册表，够 first-start 残留清理用。"""

    def __init__(self, values):
        self.values = dict(values)

    def query(self, _k, name):
        if name not in self.values:
            raise OSError("no such value")
        return self.values[name]

    def set_value(self, _k, name, _r, typ, val):
        self.values[name] = (val, typ)

    def delete_value(self, _k, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        self.values.pop(name)

    def namespace(self):
        return types.SimpleNamespace(
            HKEY_CURRENT_USER=1, REG_DWORD=4, REG_SZ=1,
            KEY_READ=0, KEY_WRITE=0, KEY_SET_VALUE=0,
            OpenKey=lambda *a, **k: object(),
            CloseKey=lambda k: None,
            QueryValueEx=self.query, SetValueEx=self.set_value,
            DeleteValue=self.delete_value)


def test_first_start_with_all_three_states_corrupted(tmp_path, monkeypatch):
    """存档半截 + 记账指向死端口 + 锁挂死 PID，首启不崩、不留残骸。"""
    # 1) 假注册表：当前指向我们旧实例的端口（残留），且 prev 是公司代理
    reg = FakeReg({
        "ProxyEnable": (1, 4),
        "ProxyServer": ("127.0.0.1:18888", 1),
        "ProxyOverride": ("localhost;127.*;<local>", 1),
        "AutoConfigURL": ("http://corp.pac", 1),
        "AutoDetect": (0, 4),
    })
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", reg.namespace())
    monkeypatch.setattr(sysproxy, "_sysproxy_sidecar", lambda name: tmp_path / name)
    monkeypatch.setattr(W, "can_bind", lambda p, h: True)   # 旧端口没人在听
    # release_stale_sysproxy 已下沉到 wn_sysproxy，其裸名 can_bind 查的是
    # wn_sysproxy.__dict__；只打门面无效，真实端口若被占用会误判成「活实例」不还原。
    monkeypatch.setattr(sysproxy, "can_bind", lambda p, h: True)
    monkeypatch.setattr(W, "log", lambda *a, **k: None)
    # 组合存档已下沉到 wn_preset：load_combos 里的裸名 log 查的是它自己的
    # __dict__，只打门面会让这条路径照常写日志（这里只想静音，不想漏）。
    monkeypatch.setattr(P, "log", lambda *a, **k: None)
    monkeypatch.setattr(W, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(P, "log_event", lambda *a, **k: None)
    # 事件环在 wn_scope，数据面与 HTTP 层各持一份裸名副本：
    # 少打一处，「静音」就只在部分路径成立。
    monkeypatch.setattr(S, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(D, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(H, "log_event", lambda *a, **k: None)

    # 2) 记账半损坏：version 不认 + written/prev 缺字段
    (tmp_path / W.SYSPROXY_STATE_NAME).write_text(
        '{"version": 99, "written": {"ProxyEnable": 1}}', encoding="utf-8")
    # 3) 锁挂着一个不存在的 PID
    (tmp_path / W.SYSPROXY_LOCK_NAME).write_text("2147483647", encoding="utf-8")
    monkeypatch.setattr(sysproxy, "_pid_alive", lambda pid: False)

    # 4) 存档半截 JSON
    monkeypatch.setattr(P, "_PRESET_FILES", [tmp_path / "weaknet_presets.json"])
    (tmp_path / "weaknet_presets.json").write_text(
        '[{"name": "断", "steps": [', encoding="utf-8")

    # 首启的残留清理：三种损坏同时存在，必须正常返回且不抛
    released = W.release_stale_sysproxy(18888)
    assert released is True, "注册表指向旧实例的死端口，应走 legacy 端口认领并关掉"
    combos = W.load_combos()
    assert isinstance(combos, list) and combos == []

    # 半损坏的记账被当成无记录（读出来是 None），走 legacy 端口路径把
    # 指向死端口的开关关掉。记录文件本身留着无害（下次仍当成无记录），
    # 关键是系统代理不再指向没人监听的端口 —— 那才是「整机断网」的根因。
    assert W._sysproxy_state_read() is None
    assert reg.values.get("ProxyEnable", (None,))[0] == 0, \
        "残留的系统代理开关没有被关掉，用户会整机断网"

    # 死 PID 的锁被清掉（首启 connect 路径会调 release）
    W._sysproxy_lock_release()
    assert not (tmp_path / W.SYSPROXY_LOCK_NAME).exists()


# ---------------------------------------------------------------- 组合 × 唤醒

class ShiftedClock:
    def __init__(self, offset=0.0):
        self.offset = offset

    def time(self):
        return time.time() + self.offset

    def __getattr__(self, name):
        return getattr(time, name)


def test_combo_survives_clock_jump_at_second_step(engine, monkeypatch):
    """播到第 2 段时系统校时跳变：段序和段时长仍正确。"""
    shim = ShiftedClock()
    monkeypatch.setattr(W, "time", shim)
    # 底座那份也打：wn_proc 的进程名缓存 TTL 读 wn_base.time，只打门面会让它按真实时钟走
    monkeypatch.setattr(B, "time", shim)
    # 事件环（nap / log_event）已下沉到 wn_scope，同理要打第三份
    monkeypatch.setattr(S, "time", shim)
    # 组合存储已下沉到 wn_preset：`_unique_name` 的兜底后缀读的是它自己的 time
    monkeypatch.setattr(P, "time", shim)
    # 数据面（Bucket/ConnCtx/DelayLine/run_tunnel）也各持一份 time
    monkeypatch.setattr(D, "time", shim)
    # 组合播放的段时长在 wn_ctrl._sleep_step 里读自己的 time：不补这一处，
    # 这个用例的「校时跳变不影响段时长」只是口头成立（时钟测试已实测是假绿）。
    monkeypatch.setattr(C, "time", shim)

    # 两段各 1.2s，跳变发生在第 2 段开始后（>0.5s，避开单次睡眠窗口）
    steps = [{"key": "4g", "seconds": 1.2},
             {"key": "wifi", "seconds": 1.2}]
    cid = engine.api.post("/api/combo", {
        "name": "唤醒测试", "loop": False, "steps": steps}).body["id"]
    engine.api.post("/api/preset", {"key": "c:" + cid})
    engine.api.post("/api/run", {"enable": True})

    assert engine.wait_status(lambda st: W.combo_state() is not None, timeout=5)
    # 等进入第 2 段
    assert engine.wait_status(
        lambda st: (W.combo_state() or {}).get("step") == 2, timeout=5)

    # 模拟唤醒校时：时钟先回拨再快进。段时长用单调钟，不受影响。
    shim.offset = -3600
    time.sleep(0.05)
    shim.offset = 3600

    # 组合应正常播完（状态收掉），没有被跳变卡死或瞬间跳过
    assert engine.wait_status(lambda st: W.combo_state() is None, timeout=6), \
        "校时跳变后组合没有正常播完（可能卡在第 2 段）"
    st = engine.status()
    assert st["limit_on"] is True, "播完应停在最后一段，限速保持开启"
