# -*- coding: utf-8 -*-
"""usb_phone 回调用例共享的假 adb 与夹具。

从 `tests/test_unit_usb_phone.py` 原样搬出，函数体未改。
"""
import json
import os
import sys

import pytest

import usb_phone as up

SERIAL = "FAKE1234"

class FakeAdb:
    """按命令行模式返回预设结果的假 adb，同时记下收到的每条命令。

    `writable=False` 模拟缺 `WRITE_SECURE_SETTINGS` 的 ROM（`settings put`
    返回 255）；`writable=True` 才走得到 `connect()` 的成功路径。
    """

    def __init__(self, writable=True, proxy="", devices=None, watch_alive=True):
        self.writable = writable
        self.proxy = dict(proxy or {})
        self.reverses = []            # [(手机侧, 电脑侧)]
        self.calls = []
        self.watch_alive = watch_alive
        self.watch_pid = 4321
        self.reverse_fail = None      # 设成字符串就模拟 `reverse` 建映射失败
        self.fail_on = {}             # 命令片段 -> (rc, out, err) 或 Exception
        self.devices_out = devices if devices is not None else (
            "List of devices attached\n"
            "%s\tdevice product:redmi model:Redmi_Note device:camellia\n" % SERIAL)

    # -- 记录与匹配 --------------------------------------------------

    def __call__(self, adb, args, timeout=None):
        a = [str(x) for x in args]
        self.calls.append(a)
        joined = " ".join(a)
        for pat, res in self.fail_on.items():
            if pat in joined:
                if isinstance(res, Exception):
                    raise res
                return res
        if a == ["devices", "-l"]:
            return 0, self.devices_out, ""
        if a == ["version"]:
            return 0, "Android Debug Bridge version 1.0.41\nVersion 41.0.0\n", ""
        if a and a[0] == "-s":
            return self._device(a[2:])
        return 0, "", ""

    def _device(self, rest):
        if rest[:2] == ["reverse", "--list"]:
            body = "".join("host-%d %s %s\n" % (i, lft, rgt)
                           for i, (lft, rgt) in enumerate(self.reverses))
            return 0, body, ""
        if rest[:2] == ["reverse", "--remove-all"]:
            self.reverses = []
            return 0, "", ""
        if rest[:2] == ["reverse", "--remove"]:
            want = rest[2]
            left = [p for p in self.reverses if p[0] != want]
            if len(left) == len(self.reverses):
                return 1, "", "adb: error: cannot remove listener '%s': not found" % want
            self.reverses = left
            return 0, "", ""
        if rest[:1] == ["reverse"]:
            if self.reverse_fail:
                return 1, "", "adb: error: %s" % self.reverse_fail
            self.reverses.append((rest[1], rest[2]))
            return 0, "", ""
        if rest[:1] == ["push"]:
            return 0, "1 file pushed, 0 skipped.", ""
        if rest[:3] == ["shell", "settings", "get"]:
            # 真实 adb 对未设置的项返回字符串 "null"，不是空串。返回空串会被
            # `connect()` 的 preflight 当成「三个字段全读不到 = 设备已断开」。
            return 0, self.proxy.get(rest[4], "null"), ""
        if rest[:3] == ["shell", "settings", "put"]:
            if not self.writable:
                return 255, "", ("Error: java.lang.SecurityException: "
                                 "Permission denial: writing to settings requires "
                                 "android.permission.WRITE_SECURE_SETTINGS")
            self.proxy[rest[4]] = rest[5]
            return 0, "", ""
        if rest[:3] == ["shell", "settings", "delete"]:
            if not self.writable:
                return 255, "", "Error: java.lang.SecurityException"
            self.proxy.pop(rest[4], None)
            return 0, "", ""
        if rest[:3] == ["shell", "chmod", "755"]:
            return 0, "", ""
        if rest[:2] == ["shell", "cat"]:
            return 0, str(self.watch_pid) if self.watch_alive else "", ""
        if rest[:3] == ["shell", "kill", "-0"]:
            return (0 if self.watch_alive else 1), "", ""
        if rest[:1] == ["shell"]:
            return 0, "", ""
        return 0, "", ""

    # -- 断言辅助 ----------------------------------------------------

    def commands(self, *words):
        """收到过的、同时包含这几个词的命令条数。"""
        return sum(1 for c in self.calls if all(w in c for w in words))

@pytest.fixture
def fake(monkeypatch, tmp_path):
    """把 `usb_phone.run` 换成假手机，并把接管记录落到临时目录。"""
    monkeypatch.setattr(up, "_state_file",
                        lambda: str(tmp_path / "usb_takeover.json"))
    f = FakeAdb()
    monkeypatch.setattr(up, "run", f)
    return f

@pytest.fixture
def fake_rom(fake):
    """同一台假手机，但 ROM 不给写 settings。"""
    fake.writable = False
    return fake

FAKE_SCRIPT = '''\
import sys, time
args = sys.argv[1:]
if args == ["boom"]:
    sys.stderr.write("炸了")
    sys.exit(3)
if args == ["sleep"]:
    time.sleep(5)
print("out:" + " ".join(args))
'''

@pytest.fixture
def fake_exe(tmp_path):
    p = tmp_path / "fake_adb.py"
    p.write_text(FAKE_SCRIPT, encoding="utf-8")
    return sys.executable, str(p)
