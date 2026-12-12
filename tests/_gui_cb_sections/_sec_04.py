# -*- coding: utf-8 -*-
"""GUI 回调探针的第 5 段：USB 手机弱网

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
    HERE, ROOT, W, app, step, tmp = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.step, ctx.tmp)

    # ------------------------------------------------------------ USB 手机弱网
    # 这一块（gui_usb.py 327 行）此前只有 21% 覆盖：它几乎全是「把 adb 的结果渲染
    # 成界面状态」，只要能把结果喂进去就能验。真机由 test_device_usb.py 兜底，
    # 这里管的是「拿到各种结果之后，用户看到什么」。
    from gui import usb as gui_usb
    import usb_phone as UP

    ADB = str(ROOT / "adb_fake.exe")
    app.usb_adb = ADB
    # 默认不让后台真的去调 adb（假路径会抛 AdbError）；需要同步取结果的步骤
    # 自己临时换成 `lambda fn, done: done(fn())`。
    app._usb_run = lambda fn, done: None
    # 接管记录必须落到临时目录：`stale_serials()` 会读 ~/.weaknet，
    # 读到本机真实记录会让「有没有残留」的断言随机器而变
    UP._state_file = lambda: str(tmp / "usb_takeover.json")

    def _usb_state():
        return app.usb_state.cget("text")

    _real_find_adb = UP.find_adb

    def _without_adb(fn):
        """临时让「找 adb」失败，跑完立刻还原。

        不能写成 `app._usb_load_adb = lambda: None` —— 那是在实例上留一个属性，
        会把这个方法遮蔽到探针结束，后面的 `usb_stale_hint` 就测不到「读到用户
        选过的路径」这条分支了（本探针最早一版正是这么踩的）。
        """
        UP.find_adb = lambda saved=None: None
        try:
            fn()
        finally:
            UP.find_adb = _real_find_adb

    @step("usb_refresh_no_adb")
    def _():
        app.usb_adb = None
        _without_adb(app.usb_refresh)
        return {"state": _usb_state()}

    @step("usb_refresh_error")
    def _():
        app.usb_adb = ADB
        app.usb_refresh(quiet=False)
        # usb_refresh 会把 list_devices 丢给 _usb_run，同步桩会立刻回调；
        # 这里直接喂一个失败结果，省掉真调 adb
        app._usb_on_devices({"msg": "adb server is out of date.  killing..."})
        return {"state": _usb_state()}

    @step("usb_pick_adb_missing")
    def _():
        gui_usb.filedialog.askopenfilename = lambda **k: str(tmp / "没有这个.exe")
        app.usb_pick_adb()
        return {"adb": app.usb_adb}

    @step("usb_pick_adb_ok")
    def _():
        real = tmp / "adb.exe"
        real.write_text("", encoding="utf-8")
        gui_usb.filedialog.askopenfilename = lambda **k: str(real)
        app.usb_pick_adb()
        return {"adb": app.usb_adb,
                "saved": (W.load_settings() or {}).get("adb_path"),
                "label": app.usb_adb_lab.cget("text")}

    @step("usb_devices_one")
    def _():
        app._usb_on_devices({"devices": [
            {"serial": "AAA", "model": "Redmi", "product": "p", "state": "device"},
            {"serial": "BBB", "model": "", "product": "p", "state": "device"}],
            "blocked": []})
        return {"values": list(app.usb_combo.cget("values")),
                "serial": app.usb_serial,
                "index": app.usb_combo.current(),
                "state": _usb_state()}

    @step("usb_devices_keep_selection")
    def _():
        app.usb_serial = "BBB"
        app._usb_on_devices({"devices": [
            {"serial": "AAA", "model": "Redmi", "state": "device"},
            {"serial": "BBB", "model": "", "state": "device"}], "blocked": []})
        return {"serial": app.usb_serial, "index": app.usb_combo.current()}

    @step("usb_devices_blocked")
    def _():
        app._usb_on_devices({"devices": [],
                             "blocked": [{"serial": "B2", "state": "unauthorized"}]})
        return {"state": _usb_state(), "serial": app.usb_serial}

    @step("usb_devices_empty")
    def _():
        app._usb_on_devices({"devices": [], "blocked": []})
        return {"state": _usb_state()}

    @step("usb_devices_quiet_no_dialog")
    def _():
        app._usb_on_devices({"devices": [], "blocked": []}, quiet=True)
        return {}

    @step("usb_pick_event")
    def _():
        app._usb_on_devices({"devices": [
            {"serial": "AAA", "model": "Redmi", "state": "device"},
            {"serial": "BBB", "model": "", "state": "device"}], "blocked": []})
        app.usb_combo.current(1)
        app._usb_pick()
        return {"serial": app.usb_serial}

    # ---- 接管成功 / 各类失败

    # 跨段输出：后续分节要用，写回 ctx
    ctx.ADB = ADB
    ctx.UP = UP
    ctx._usb_state = _usb_state
    ctx._without_adb = _without_adb
