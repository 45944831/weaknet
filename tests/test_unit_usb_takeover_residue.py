# -*- coding: utf-8 -*-
"""USB 接管：建映射时被杀（孤儿映射）/ 残留检测。

弱网里最常见的脏状态：进程在半路死掉，留下一条没人认领的 reverse 映射。
这两节锁的是「下次接管能不能把它认出来并收掉」。
前态与回滚在 `test_unit_usb_takeover.py`；假手机在
`tests/_usb_takeover_support.py`。
"""

import pytest

pytestmark = pytest.mark.unit

import usb_phone as UP
from _usb_takeover_support import (  # noqa: F401,E402,F811
    PORT, PROXY, SERIAL, dev,
)

# ------------------------------------------------------------ 建映射时被杀（孤儿映射）

def test_pending_record_lands_before_reverse_is_created(dev, monkeypatch):
    """建映射之前必须先有记录 —— 否则进程死在两步之间，映射就成了永久孤儿。"""
    seen = {}
    real_run = dev.run

    def spy(adb, args, timeout=20):
        a = [str(x) for x in args]
        if "reverse" in a:
            rest = a[a.index("reverse") + 1:]
            if len(rest) == 2:                 # reverse tcp:P tcp:P
                seen["rec"] = UP.record_for(SERIAL)
        return real_run(adb, args, timeout)

    monkeypatch.setattr(UP, "run", spy)
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert seen["rec"] is not None, "建映射时还没有记录，崩溃就没人认领"
    assert seen["rec"].get("pending") is True
    assert seen["rec"]["prev"]["http_proxy"] == "null"


def test_kill_between_mapping_and_record_leaves_cleanable_record(dev, monkeypatch):
    """在「映射已建、正式记录未写」之间被杀：pending 记录还在，下次能发现并清理。"""
    calls = {"list": 0}
    real_run = dev.run

    def spy(adb, args, timeout=20):
        a = [str(x) for x in args]
        if "reverse" in a and a[a.index("reverse") + 1:] == ["--list"]:
            calls["list"] += 1
            if calls["list"] == 2:            # 建完映射后的回读
                raise SystemExit(9)           # 模拟 os._exit：不执行任何 finally/回滚
        return real_run(adb, args, timeout)

    monkeypatch.setattr(UP, "run", spy)
    with pytest.raises(SystemExit):
        UP.connect("adb", SERIAL, PORT)

    rec = UP.record_for(SERIAL)
    assert rec is not None and rec.get("pending") is True, "崩溃窗口里必须留下可清理的记录"
    assert ("tcp:%d" % PORT, "tcp:%d" % PORT) in dev.reverse

    monkeypatch.setattr(UP, "_pid_alive", lambda pid: False)   # 进程已死
    assert [s for s, _ in UP.stale_serials()] == [SERIAL]

    r = UP.disconnect("adb", SERIAL)
    assert r["state"] == "restored", r
    assert dev.reverse == [], "pending 记录对应的映射必须撤掉"
    assert UP.record_for(SERIAL) is None


def test_reconnect_claims_reverse_left_by_pending_record(dev, monkeypatch):
    """上次死在建映射之后：映射是我们的，重连要认领，否则永远撤不掉。"""
    UP._remember(SERIAL, {"port": PORT, "proxy": PROXY,
                          "prev": {"http_proxy": "10.0.0.9:3128"},
                          "reverse_created": False, "pending": True,
                          "at": 1.0, "pid": 999999})
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    dev.reverse = [("tcp:%d" % PORT, "tcp:%d" % PORT)]

    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is True, r
    rec = UP.record_for(SERIAL)
    assert rec.get("reverse_created") is True, "pending 留下的映射没被认领"
    assert rec.get("pending") is None, "接管成功后 pending 标记要消失"
    assert rec["prev"]["http_proxy"] == "10.0.0.9:3128"

    UP.disconnect("adb", SERIAL)
    assert dev.reverse == []


def test_failed_connect_restores_previous_record(dev):
    """第二次接管失败：不能把上一次的正式记录降级成 pending。"""
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    rec1 = UP.record_for(SERIAL)
    dev.fail.add("reverse_list")
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is False and r["stage"] == "reverse"
    assert UP.record_for(SERIAL) == rec1


def test_connect_aborts_when_record_cannot_be_written(dev, monkeypatch):
    """记录写不进去就不动手：没有 prev，断开时只能清空，用户代理永久丢失。"""
    monkeypatch.setattr(UP, "save_state", lambda st: False)
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is False and r["stage"] == "record", r
    assert dev.reverse == []
    assert dev.settings["http_proxy"] == "null"

# ------------------------------------------------------------ 残留检测

def test_stale_serials_skips_live_owner(dev, monkeypatch):
    """记录属于还活着的进程 → 另一个实例正在接管，不能动。"""
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    monkeypatch.setattr(UP, "_pid_alive", lambda pid: True)
    assert UP.stale_serials() == []


def test_stale_serials_reports_dead_owner(dev, monkeypatch):
    """写下记录的进程已经不在了 → 这是需要清理的残留。"""
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    monkeypatch.setattr(UP, "_pid_alive", lambda pid: False)
    stale = UP.stale_serials()
    assert [s for s, _r in stale] == [SERIAL]
    assert stale[0][1]["proxy"] == PROXY


def test_stale_serials_treats_legacy_record_as_stale(dev):
    """旧版本记录没有 pid 字段，无法判活 → 按残留处理（否则永远清不掉）。"""
    UP.save_state({"version": UP.STATE_VERSION, "devices": {
        SERIAL: {"port": PORT, "proxy": PROXY, "prev": {}, "reverse_created": True}}})
    assert [s for s, _r in UP.stale_serials()] == [SERIAL]


def test_connect_records_pid(dev):
    """新记录要带 pid：下次启动靠它区分「自己的残留」和「别人的接管」。"""
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    import os
    assert UP.record_for(SERIAL)["pid"] == os.getpid()


@pytest.mark.parametrize("value,expected", [
    ("10.0.0.9:3128", "10.0.0.9:3128"),
    ("[::1]:8080", "[::1]:8080"),
    ("null", ""),
    (":0", ""),
    ("", ""),
    ("1.2.3.4:80; rm -rf /", ""),      # 不往 adb shell 里拼奇怪的东西
    ("a'b", ""),
])
def test_safe_proxy_value(value, expected):
    assert UP.safe_proxy_value(value) == expected
