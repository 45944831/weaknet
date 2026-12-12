# -*- coding: utf-8 -*-
"""GUI 回调探针的第 7 段：断开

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
    ADB, HERE, ROOT, UP, _usb_state, _without_adb, app, step = (ctx.ADB, ctx.HERE, ctx.ROOT, ctx.UP, ctx._usb_state, ctx._without_adb, ctx.app, ctx.step)

    # ---- 断开
    def _disconnect_with(res):
        UP.disconnect = lambda adb, serial, port, timeout=None: res
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app._usb_run = lambda fn, done: done(fn())
        app.usb_disconnect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None

    @step("usb_disconnect_restored")
    def _():
        _disconnect_with({"ok": True, "state": "restored", "msg": "已恢复手机直连"})
        return {"on": app.usb_on, "state": _usb_state(),
                "btn": app.btn_usb_conn.cget("text")}

    @step("usb_disconnect_pending")
    def _():
        _disconnect_with({"ok": False, "state": "pending", "msg": "无法回读确认"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_disconnect_failed")
    def _():
        _disconnect_with({"ok": False, "state": "failed", "msg": "代理字段仍残留"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_disconnect_no_adb")
    def _():
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_adb = None
        _without_adb(app.usb_disconnect)
        return {"state": _usb_state()}

    @step("usb_disconnect_wait_sync")
    def _():
        app.usb_adb = ADB
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "ok": True, "state": "restored", "msg": ""}
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app.usb_disconnect(wait=True)
        return {"on": app.usb_on, "state": _usb_state()}

    # ---- 退出还原 / 后台队列 / 按钮同步
