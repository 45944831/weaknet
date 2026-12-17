# -*- coding: utf-8 -*-
"""USB 接管：前态保存 / 不覆盖别人的映射 / 分阶段回滚。

每条用例都在问同一个问题：**这一步失败之后，手机是不是回到了动手之前的
样子？** 全部用假 adb（内存里的 settings + reverse 表），不连真机。

还原归属与守护参数在 `test_unit_usb_takeover_recovery.py`，强杀与残留检测在
`test_unit_usb_takeover_residue.py`；假手机与 dev 夹具在
`tests/_usb_takeover_support.py`。
"""

import pytest

pytestmark = pytest.mark.unit


import usb_phone as UP
from _usb_takeover_support import (  # noqa: F401,E402,F811
    PORT, PROXY, SERIAL, dev,
)

# ------------------------------------------------------------ 前态保存

def test_connect_saves_prev_proxy_and_restores_it(dev):
    """接管前有公司代理 → 断开要还原它，而不是清空。"""
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is True, r
    assert dev.settings["http_proxy"] == PROXY
    rec = UP.record_for(SERIAL)
    assert rec and rec["prev"]["http_proxy"] == "10.0.0.9:3128"
    assert r["restore_to"] == "10.0.0.9:3128"

    r2 = UP.disconnect("adb", SERIAL)
    assert r2["state"] == "restored", r2
    assert dev.settings["http_proxy"] == "10.0.0.9:3128"
    assert UP.record_for(SERIAL) is None


def test_connect_clears_when_no_prev_proxy(dev):
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is True, r
    r2 = UP.disconnect("adb", SERIAL)
    assert r2["state"] == "restored", r2
    assert UP.cleared(dev.settings.get("http_proxy", ""))


def test_connect_removes_compat_fields(dev):
    dev.settings["global_http_proxy_host"] = "10.0.0.9"
    dev.settings["global_http_proxy_port"] = "3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert "global_http_proxy_host" not in dev.settings
    assert "global_http_proxy_port" not in dev.settings


def test_disconnect_restores_compat_fields(dev):
    dev.settings["global_http_proxy_host"] = "10.0.0.9"
    dev.settings["global_http_proxy_port"] = "3128"
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert UP.disconnect("adb", SERIAL)["state"] == "restored"
    assert dev.settings["global_http_proxy_host"] == "10.0.0.9"
    assert dev.settings["global_http_proxy_port"] == "3128"

# ------------------------------------------------------------ 不覆盖别人的映射

def test_connect_refuses_conflicting_reverse(dev):
    """手机 localhost:P 已经指向别处 → 拒绝，且不动代理设置。"""
    dev.reverse = [("tcp:%d" % PORT, "tcp:9999")]
    before = dict(dev.settings)
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is False and r["stage"] == "reverse"
    assert dev.settings == before
    assert UP.record_for(SERIAL) is None


def test_connect_adopts_identical_reverse_without_owning_it(dev):
    """已经存在 tcp:P → tcp:P：沿用，但记下「不是我建的」，断开时不要删。"""
    dev.reverse = [("tcp:%d" % PORT, "tcp:%d" % PORT)]
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is True, r
    assert UP.record_for(SERIAL)["reverse_created"] is False
    UP.disconnect("adb", SERIAL)
    assert ("tcp:%d" % PORT, "tcp:%d" % PORT) in dev.reverse


def test_disconnect_removes_only_own_reverse(dev):
    assert UP.connect("adb", SERIAL, PORT)["ok"] is True
    assert ("tcp:%d" % PORT, "tcp:%d" % PORT) in dev.reverse
    UP.disconnect("adb", SERIAL)
    assert dev.reverse == []

# ------------------------------------------------------------ 分阶段回滚

def test_reverse_list_failure_after_create_rolls_back(dev):
    """映射建好了但回读失败 → 撤掉刚建的映射，别留残骸。"""
    dev.fail.add("reverse_list")
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is False and r["stage"] == "reverse"
    assert dev.reverse == [], "建了又读不回来，必须撤掉"
    assert UP.record_for(SERIAL) is None


def test_settings_failure_rolls_back_proxy_and_reverse(dev):
    """代理写不进去 → 代理字段还原、映射撤掉、记录删掉。"""
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    dev.fail.add("put")
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is False and r["stage"] == "settings"
    assert dev.settings["http_proxy"] == "10.0.0.9:3128"
    assert dev.reverse == []
    assert UP.record_for(SERIAL) is None


def test_verify_failure_rolls_back(dev):
    """写入成功但回读不是它（有的 ROM 会改写值）→ 一样回滚。"""
    dev.settings["http_proxy"] = "10.0.0.9:3128"
    real_run = dev.run
    state = {"written": False}

    def run(adb, args, timeout=20):
        rc, out, err = real_run(adb, args, timeout)
        a = [str(x) for x in args]
        if "put" in a and "http_proxy" in a:
            state["written"] = True          # 只有真正写完之后才谎报回读值
        if state["written"] and a[-1] == "http_proxy" and "get" in a:
            return 0, "127.0.0.1:9999", ""
        return rc, out, err

    UP.run = run
    try:
        r = UP.connect("adb", SERIAL, PORT)
    finally:
        UP.run = real_run
    assert r["ok"] is False and r["stage"] == "verify"
    assert dev.settings["http_proxy"] == "10.0.0.9:3128"
    assert dev.reverse == []


def test_preflight_aborts_without_touching_device(dev):
    """读不到当前设置（设备掉线）→ 什么都不改。"""
    dev.fail.add("get")
    before = dict(dev.settings)
    r = UP.connect("adb", SERIAL, PORT)
    assert r["ok"] is False and r["stage"] == "preflight"
    assert dev.settings == before
    assert dev.reverse == []
