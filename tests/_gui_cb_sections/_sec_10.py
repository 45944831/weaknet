# -*- coding: utf-8 -*-
"""GUI 回调探针的第 11 段：系统代理 / 局域网

从 `_gui_callbacks_probe.py` 按分节拆出。原文件 2645 行的 `main()` 里塞了
185 个 `@step`，改一处回调要读整个文件；拆开后按分节读。

`run(ctx)` 从 ctx 取出本段依赖的闭包名（app / W / step 等），段体与原文件
逐字一致。**不要在这里改断言** —— 探针的输出 JSON 被
`test_gui_callbacks.py` 的 181 条用例消费，任何语义变化都会被它抓到。
"""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import tkinter as tk

# 路径不要在这里算：本文件在 tests/_gui_cb_sections/ 下，__file__ 的
# parent.parent 是 tests/ 不是仓库根。HERE/ROOT/sys.path 全由主文件的
# 模块级代码设置，段体直接用 `pathlib` 等标准库即可。


def run(ctx):
    HERE, ROOT, W, app, dialogs, step = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.dialogs, ctx.step)

    # ------------------------------------------------------------ 系统代理 / 局域网
    # 这两处都会改本机真实状态（注册表、监听地址），探针里一律换成桩：
    # 这里要验的是「失败时会不会谎报成功」，不是 WinINET 本身。
    @step("sysproxy_unsupported_platform")
    def _():
        real = sys.platform
        sys.platform = "linux"
        try:
            app.toggle_sysproxy()
        finally:
            sys.platform = real
        return {}

    @step("sysproxy_on_then_off")
    def _():
        owned = {"v": False}
        real_owned, real_set = W.sysproxy_owned, W.set_sysproxy
        W.sysproxy_owned = lambda: owned["v"]
        W.set_sysproxy = lambda on: owned.__setitem__("v", bool(on)) or True
        try:
            app.toggle_sysproxy()
            on = owned["v"]
            app.toggle_sysproxy()
            off = owned["v"]
        finally:
            W.sysproxy_owned, W.set_sysproxy = real_owned, real_set
        return {"on": on, "off": off}

    @step("sysproxy_failure_explained")
    def _():
        real_owned, real_set = W.sysproxy_owned, W.set_sysproxy
        W.sysproxy_owned = lambda: False
        W.set_sysproxy = lambda on: False
        try:
            app.toggle_sysproxy()
        finally:
            W.sysproxy_owned, W.set_sysproxy = real_owned, real_set
        return {}

    @step("lan_declined")
    def _():
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = False                # 用户在「对同网段开放」上点了「否」
        try:
            app.toggle_lan()
        finally:
            dialogs.answer = True
        return {"host": W.G.proxy_host}

    @step("lan_back_to_local")
    def _():
        W.G.proxy_host = "0.0.0.0"
        real = W.restart_proxy

        async def fake_restart(host):
            return host

        W.restart_proxy = fake_restart
        try:
            app.toggle_lan()
        finally:
            W.restart_proxy = real
        return {"host": W.G.proxy_host}

    @step("lan_switch_failed")
    def _():
        W.G.proxy_host = "0.0.0.0"
        real = W.restart_proxy

        async def fake_restart(host):
            return "0.0.0.0"                  # 回读还是旧地址：等于没切成功

        W.restart_proxy = fake_restart
        try:
            app.toggle_lan()
        finally:
            W.restart_proxy = real
        return {"host": W.G.proxy_host}

    # ------------------------------------------------------------ 限速总开关
