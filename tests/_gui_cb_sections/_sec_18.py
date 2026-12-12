# -*- coding: utf-8 -*-
"""GUI 回调探针的第 19 段：局域网 / 系统代理（边界）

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

    # ------------------------------------------------------------ 局域网 / 系统代理
    @step("toggle_lan_on")
    def _():
        real_restart, real_host = W.restart_proxy, W.G.proxy_host

        async def _restart(host):
            return host

        W.restart_proxy = _restart
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = True
        try:
            app.toggle_lan()                   # 确认后切到全网段
            out = {"host_after": W.G.proxy_host}
        finally:
            W.restart_proxy, W.G.proxy_host = real_restart, real_host
            dialogs.answer = True
        return out

    @step("toggle_lan_on_failed")
    def _():
        real_restart, real_host = W.restart_proxy, W.G.proxy_host

        async def _restart(host):
            return "127.0.0.1"                 # 实际没绑上

        W.restart_proxy = _restart
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = True
        try:
            app.toggle_lan()                   # 回读不一致：不能报「已开启」
            out = {"host_after": W.G.proxy_host}
        finally:
            W.restart_proxy, W.G.proxy_host = real_restart, real_host
            dialogs.answer = True
        return out

    @step("toggle_lan_cancel")
    def _():
        real_host = W.G.proxy_host
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = False
        try:
            app.toggle_lan()                   # 用户点了取消：什么都不改
            out = {"host_after": W.G.proxy_host}
        finally:
            W.G.proxy_host = real_host
            dialogs.answer = True
        return out

    # ------------------------------------------------------------ 刷新兜底
