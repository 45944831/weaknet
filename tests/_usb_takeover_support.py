# -*- coding: utf-8 -*-
"""USB 接管用例的假手机与 dev 夹具。

从 `tests/test_unit_usb_takeover.py` 原样搬出，函数体未改。
`FakeDevice` 用内存里的 settings + reverse 表模拟一台手机，`fail` 集合可注入
每一步的失败点 —— 「失败之后手机是否回到动手前」这组问题全靠它复现。
"""
import pytest

import usb_phone as UP


import usb_phone as UP

pytestmark = pytest.mark.unit

SERIAL = "TESTSERIAL"
PORT = 8888
PROXY = "127.0.0.1:8888"


class FakeDevice:
    """一台假手机：settings 三个字段 + reverse 映射表 + 可注入的失败点。"""

    def __init__(self, http_proxy="null", host="null", port="null"):
        self.settings = {"http_proxy": http_proxy,
                         "global_http_proxy_host": host,
                         "global_http_proxy_port": port}
        self.reverse = []            # [(local, remote)]
        self.fail = set()            # {"reverse_add", "reverse_list", "put", "get"}
        self.calls = []

    # -- 辅助 --
    def _list_text(self):
        return "\n".join("host-1 %s %s" % (a, b) for a, b in self.reverse)

    def run(self, _adb, args, timeout=20):
        a = [str(x) for x in args]
        self.calls.append(a)
        if "reverse" in a:
            i = a.index("reverse")
            rest = a[i + 1:]
            if rest == ["--list"]:
                if "reverse_list" in self.fail:
                    return 1, "", "error: closed"
                return 0, self._list_text(), ""
            if rest and rest[0] == "--remove":
                want = rest[1]
                if "reverse_remove" in self.fail:
                    return 1, "", "error: not found"
                self.reverse = [p for p in self.reverse if p[0] != want]
                return 0, "", ""
            if len(rest) == 2:
                if "reverse_add" in self.fail:
                    return 1, "", "error: cannot bind listener: address already in use"
                self.reverse = [p for p in self.reverse if p[0] != rest[0]]
                self.reverse.append((rest[0], rest[1]))
                return 0, "", ""
            return 0, "", ""
        if "settings" in a:
            i = a.index("settings")
            rest = a[i + 1:]
            if rest[:2] == ["get", "global"]:
                if "get" in self.fail:
                    return 1, "", "error: closed"
                return 0, self.settings.get(rest[2], "null"), ""
            if rest[:2] == ["put", "global"]:
                if "put" in self.fail:
                    return 1, "", "error: not allowed"
                self.settings[rest[2]] = rest[3]
                return 0, "", ""
            if rest[:2] == ["delete", "global"]:
                self.settings.pop(rest[2], None)
                return 0, "", ""
            return 0, "", ""
        return 0, "", ""


@pytest.fixture
def dev(monkeypatch, tmp_path):
    d = FakeDevice()
    monkeypatch.setattr(UP, "run", d.run)
    monkeypatch.setattr(UP, "_state_file", lambda: str(tmp_path / UP.STATE_NAME))
    monkeypatch.setattr(UP, "start_watch", lambda *a, **k: {"ok": True, "pid": 1})
    monkeypatch.setattr(UP, "stop_watch", lambda *a, **k: {"ok": True})
    return d
