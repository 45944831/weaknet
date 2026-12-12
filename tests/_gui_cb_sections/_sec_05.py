# -*- coding: utf-8 -*-
"""GUI 回调探针的第 6 段：接管成功与各类失败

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
    HERE, ROOT, UP, W, _usb_state, app, step = (ctx.HERE, ctx.ROOT, ctx.UP, ctx.W, ctx._usb_state, ctx.app, ctx.step)

    # ---- 接管成功 / 各类失败
    def _pick_device(serial="AAA"):
        app.usb_serial = serial
        app.usb_devices = [{"serial": serial, "model": "Redmi", "state": "device"}]

    def _connect_with(res):
        _pick_device()
        # 每一步都从「未接管」起步：否则上一步的接管会触发「先还原上一台」分支，
        # 后面的用例就测不到自己想测的那条路了
        app.usb_on = False
        app.usb_conn_serial = None
        app.usb_conn_port = None
        app._usb_run = lambda fn, done: done(fn())
        UP.connect = lambda adb, serial, port: res
        app.usb_connect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None
        return app

    @step("usb_connect_ok")
    def _():
        W.G.limit_on = True
        _connect_with({"ok": True, "stage": "done", "serial": "AAA", "port": 18888,
                       "proxy": "127.0.0.1:18888", "watch": True,
                       "restore_to": "10.0.0.1:3128", "persisted": True})
        return {"on": app.usb_on, "conn": app.usb_conn_serial,
                "port": app.usb_conn_port, "proxy_port": W.G.proxy_port,
                "state": _usb_state(), "btn": app.btn_usb_conn.cget("text")}

    @step("usb_connect_ok_but_not_limiting")
    def _():
        W.G.limit_on = False
        _connect_with({"ok": True, "stage": "done", "serial": "AAA",
                       "proxy": "127.0.0.1:18888", "watch": False,
                       "watch_msg": "守护进程未启动", "restore_to": ""})
        return {"state": _usb_state(), "on": app.usb_on}

    @step("usb_connect_rejected")
    def _():
        _connect_with({"ok": False, "stage": "settings",
                       "msg": "写入全局代理被拒绝：SecurityException"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_preflight")
    def _():
        _connect_with({"ok": False, "stage": "preflight", "msg": "读不到手机状态"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_reverse")
    def _():
        _connect_with({"ok": False, "stage": "reverse", "msg": "端口映射未生效"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_unknown_stage")
    def _():
        _connect_with({"ok": False, "msg": "莫名其妙的错误"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_prev_cleanup")
    def _():
        _pick_device("AAA")
        app.usb_on = True
        app.usb_conn_serial = "OLD"
        app.usb_conn_port = 18000
        app._usb_run = lambda fn, done: done(fn())
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "state": "failed", "msg": "还原被拒"}
        app.usb_connect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_prev_pending")
    def _():
        _pick_device("AAA")
        app.usb_on = True
        app.usb_conn_serial = "OLD"
        app.usb_conn_port = 18000
        app._usb_run = lambda fn, done: done(fn())
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "state": "pending", "msg": "读不回来"}
        UP.connect = lambda adb, serial, port: {
            "ok": True, "stage": "done", "serial": "AAA",
            "proxy": "127.0.0.1:18888", "watch": True}
        app.usb_connect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_no_device")
    def _():
        app.usb_serial = None
        app.usb_connect()
        return {"state": _usb_state()}

    # ---- 断开
