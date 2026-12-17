# -*- coding: utf-8 -*-
"""USB 接管：还原归属 / 守护脚本参数 / 强杀后重连。

检查反向映射与代理设置最后归谁、守护脚本拿到什么参数，以及进程被强杀后
重连是否还能恢复。前态保存 / 回滚在 `test_unit_usb_takeover.py`。
假手机与 dev 夹具在 `tests/_usb_takeover_support.py`。
"""

import pytest

pytestmark = pytest.mark.unit


import usb_phone as UP
from _usb_takeover_support import (  # noqa: F401,E402,F811
    PORT, PROXY, SERIAL, dev,
)

# ------------------------------------------------------------ 还原归属

def test_disconnect_preserves_proxy_changed_by_others(dev):
    """接管后别的程序把代理改走了 → 不抢，保留现状。"""
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    dev.settings["http_proxy"] = "192.168.1.5:8080"
    r = UP.disconnect("adb", SERIAL)
    assert r["state"] == "restored", r
    assert dev.settings["http_proxy"] == "192.168.1.5:8080"
    assert "保留现状" in r["msg"]


def test_disconnect_pending_when_readback_impossible(dev):
    """手机已经拔掉，读不回确认 → 三态里的「待重连确认」，记录留着。"""
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    dev.fail.add("get")
    r = UP.disconnect("adb", SERIAL)
    assert r["state"] == "pending", r
    assert UP.record_for(SERIAL) is not None, "没能确认就不能丢掉记录"


def test_disconnect_failed_keeps_record(dev):
    """回读成功但仍残留 → failed，记录保留以便下次再清。"""
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    dev.fail.add("put")
    r = UP.disconnect("adb", SERIAL)
    assert r["state"] == "failed", r
    assert UP.record_for(SERIAL) is not None


def test_disconnect_without_record_clears_legacy_residue(dev):
    """老版本接管留下的残留（没有记录）→ 只能按清空处理。"""
    dev.settings["http_proxy"] = PROXY
    dev.reverse = [("tcp:%d" % PORT, "tcp:%d" % PORT)]
    r = UP.disconnect("adb", SERIAL, PORT)
    assert r["state"] == "restored", r
    assert UP.cleared(dev.settings.get("http_proxy", ""))
    assert dev.reverse == []


def test_disconnect_uses_recorded_port_when_port_unknown(dev):
    """界面不知道端口时（重启后），按记录里的端口撤映射。"""
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    r = UP.disconnect("adb", SERIAL, None)
    assert r["state"] == "restored", r
    assert dev.reverse == []

# ------------------------------------------------------------ 守护脚本参数

def test_watch_restores_prev_not_clear(dev, monkeypatch):
    """守护脚本必须拿到接管前的值，否则拔线后会把公司代理清掉。"""
    seen = {}

    def fake_start(adb, serial, port, prev="", timeout=20):
        seen["prev"] = prev
        return {"ok": True, "pid": 1}

    monkeypatch.setattr(UP, "start_watch", fake_start)
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert seen["prev"] == "10.0.0.9:3128"

# ------------------------------------------------------------ 强杀后重连（跨进程）

def test_reconnect_after_kill_keeps_original_prev(dev):
    """上次接管被强杀后直接重连：不能把「我们自己写的值」当成用户原值。

    这是系统代理那条 ``if sysproxy_owned(): prev = 旧 prev`` 的手机版。
    少了它，重连一次就把 127.0.0.1:P 存成 prev，断开时还原成死端口 ——
    用户真正的公司代理在这条路径上永久丢失，而且现象是「断开后手机没网」。
    """
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert dev.settings["http_proxy"] == PROXY

    r2 = UP.connect("adb", SERIAL, PORT)          # 模拟重启后直接再连
    assert r2["ok"] is True, r2
    assert UP.record_for(SERIAL)["prev"]["http_proxy"] == "10.0.0.9:3128", \
        "第二次接管必须沿用最初的原始快照"

    assert UP.disconnect("adb", SERIAL)["state"] == "restored"
    assert dev.settings["http_proxy"] == "10.0.0.9:3128"


def test_reconnect_after_kill_claims_own_reverse(dev):
    """上次建的映射还在 → 要认领，否则断开时不撤，留一条没人管的映射。"""
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert ("tcp:%d" % PORT, "tcp:%d" % PORT) in dev.reverse
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert UP.record_for(SERIAL)["reverse_created"] is True, "自己上次建的映射要认领"
    UP.disconnect("adb", SERIAL)
    assert dev.reverse == []


def test_reconnect_keeps_adopted_reverse_unowned(dev):
    """本来就有的映射（别人建的）→ 重连后仍然不认领。"""
    dev.reverse = [("tcp:%d" % PORT, "tcp:%d" % PORT)]
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert UP.record_for(SERIAL)["reverse_created"] is False
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert UP.record_for(SERIAL)["reverse_created"] is False
    UP.disconnect("adb", SERIAL)
    assert ("tcp:%d" % PORT, "tcp:%d" % PORT) in dev.reverse
