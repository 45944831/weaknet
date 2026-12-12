# -*- coding: utf-8 -*-
"""系统代理接调用例共享的假注册表、假内核句柄与 env 夹具。

从 `tests/test_unit_sysproxy.py` 原样搬出，函数体未改。
"""
import sys
import types

import pytest

import weaknet as W
import wn_sysproxy as sysproxy

class FakeReg:
    """内存注册表：values = {name: (value, type)}"""

    def __init__(self, values=None):
        self.values = dict(values or {})
        self.fail_on = set()        # 写这些字段时抛 OSError（模拟权限/磁盘失败）
        self.fail_delete = set()    # 删这些字段时抛 PermissionError（策略锁定）
        self.fail_after = None      # 第 N 次写之后全部失败（模拟写到一半磁盘坏掉）
        self.n_writes = 0
        self.writes = []            # [(name, value)]，按发生顺序

    def query(self, _k, name):
        if name not in self.values:
            raise OSError("no such value")
        return self.values[name]

    def set_value(self, _k, name, _reserved, typ, val):
        self.n_writes += 1
        if self.fail_after is not None and self.n_writes > self.fail_after:
            raise OSError("磁盘错误")
        if name in self.fail_on:
            raise OSError("access denied")
        self.writes.append((name, val))
        self.values[name] = (val, typ)

    def delete_value(self, _k, name):
        if name in self.fail_delete:
            raise PermissionError("access denied")
        if name not in self.values:
            # 与 winreg 一致：值不存在抛 ERROR_FILE_NOT_FOUND，被映射成
            # FileNotFoundError。用裸 OSError 会掩盖「权限被拒」和「本来没有」
            # 的区别，而这两者该走的路径完全不同。
            raise FileNotFoundError("no such value")
        self.values.pop(name)

    def namespace(self):
        return types.SimpleNamespace(
            HKEY_CURRENT_USER=1, REG_DWORD=4, REG_SZ=1,
            KEY_READ=0x20019, KEY_WRITE=0x20006, KEY_SET_VALUE=0x0002,
            OpenKey=lambda *a, **k: object(),
            CloseKey=lambda k: None,
            QueryValueEx=self.query,
            SetValueEx=self.set_value,
            DeleteValue=self.delete_value,
        )

CORP = {"ProxyEnable": (1, 4),
        "ProxyServer": ("10.0.0.9:3128", 1),
        "ProxyOverride": ("*.corp;10.*", 1)}

@pytest.fixture
def env(monkeypatch, tmp_path):
    """装好假注册表 + 临时记账目录，返回 (reg, state_path, lock_path)。"""
    reg = FakeReg(CORP)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", reg.namespace())
    monkeypatch.setattr(sysproxy, "log", lambda *a, **k: None)
    monkeypatch.setattr(sysproxy, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(sysproxy, "can_bind", lambda p, h: True)
    state = tmp_path / W.SYSPROXY_STATE_NAME
    lock = tmp_path / W.SYSPROXY_LOCK_NAME
    monkeypatch.setattr(sysproxy, "_sysproxy_sidecar",
                        lambda name: tmp_path / name)
    monkeypatch.setattr(W.G, "proxy_port", 8888, raising=False)
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    return reg, state, lock

PAC = {"ProxyEnable": (1, 4),
       "ProxyServer": ("10.0.0.9:3128", 1),
       "ProxyOverride": ("*.corp;10.*", 1),
       "AutoConfigURL": ("http://pac.corp/proxy.pac", 1),
       "AutoDetect": (1, 4)}

class FakeK32:
    """假 kernel32：只实现 _pid_exe_name 用到的那三个入口。"""

    def __init__(self, handle=123, ok=True, raise_open=False, raise_close=False):
        self.handle = handle
        self.ok = ok
        self.raise_open = raise_open
        self.raise_close = raise_close
        self.closed = []

    def OpenProcess(self, access, inherit, pid):
        if self.raise_open:
            raise OSError("拒绝访问")
        return self.handle

    def QueryFullProcessImageNameW(self, h, flags, buf, size):
        if not self.ok:
            return 0
        buf.value = r"C:\Program Files\Some App\app.exe"
        return 1

    def CloseHandle(self, h):
        self.closed.append(h)
        if self.raise_close:
            raise OSError("无效句柄")

def _winreg_with(reg, **over):
    ns = reg.namespace()
    for k, v in over.items():
        setattr(ns, k, v)
    return ns
