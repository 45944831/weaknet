# -*- coding: utf-8 -*-
"""GUI 回调探针的第 8 段：退出还原 / 后台队列 / 按钮同步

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
    HERE, ROOT, UP, W, _usb_state, app, step, tmp = (ctx.HERE, ctx.ROOT, ctx.UP, ctx.W, ctx._usb_state, ctx.app, ctx.step, ctx.tmp)

    # ---- 退出还原 / 后台队列 / 按钮同步
    @step("usb_restore_on_close")
    def _():
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "ok": True, "state": "restored", "msg": ""}
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app._usb_restore_on_close("退出程序", budget=5.0)
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_restore_on_close_no_device")
    def _():
        app.usb_on = False
        app.usb_conn_serial = None
        app.usb_serial = None
        before = _usb_state()
        app._usb_restore_on_close()
        return {"unchanged": _usb_state() == before}

    @step("usb_run_real_thread")
    def _():
        del app._usb_run                     # 恢复类上的真实实现
        got = []
        app._usb_run(lambda: {"devices": []}, got.append)
        for _i in range(60):                 # 等后台线程把结果塞进队列
            app._usb_pump()
            if got:
                break
            time.sleep(0.02)
        return {"done": len(got), "busy_after": app.usb_busy,
                "btn_state": app.btn_usb_scan.cget("state")}

    @step("usb_run_wraps_exception")
    def _():
        got = []
        app._usb_run(lambda: (_ for _ in ()).throw(RuntimeError("adb 炸了")), got.append)
        for _i in range(60):
            app._usb_pump()
            if got:
                break
            time.sleep(0.02)
        res = got[0] if got else {}
        return {"stage": res.get("stage"), "msg": res.get("msg")}

    @step("usb_run_busy_is_ignored")
    def _():
        app.usb_busy = True
        app._usb_sync_btns()
        busy = {"state": app.btn_usb_conn.cget("state"),
                "text": app.btn_usb_conn.cget("text"),
                "scan": app.btn_usb_scan.cget("state")}
        app._usb_run(lambda: {"devices": []}, None)   # 忙时不能再起第二个线程
        still = app.usb_busy
        app.usb_busy = False
        app._usb_sync_btns()
        return {"busy_state": busy["state"], "busy_text": busy["text"],
                "scan_state": busy["scan"], "still_busy": still,
                "idle_text": app.btn_usb_conn.cget("text"),
                "idle_state": app.btn_usb_conn.cget("state")}

    @step("usb_stale_hint")
    def _():
        real = tmp / "adb_real.exe"
        real.write_text("", encoding="utf-8")
        app.usb_adb = None
        W.save_settings(dict(W.load_settings() or {}, adb_path=str(real)))
        loaded = app._usb_load_adb()          # 走「用户选过的路径」这条分支

        UP.save_state({"version": UP.STATE_VERSION, "devices": {
            "STALE1": {"port": 1234, "pid": 999999}}})
        app._usb_on_devices({"devices": [
            {"serial": "STALE1", "model": "", "state": "device"}], "blocked": []})
        hot = app._usb_stale_hint([{"serial": "STALE1"}])
        cold = app._usb_stale_hint([{"serial": "OTHER"}])
        UP.save_state({"version": UP.STATE_VERSION, "devices": {}})
        return {"loaded": loaded == str(real),
                "state": _usb_state(),
                "hot": hot[1], "hot_hint": "上次未清理" in hot[0],
                "cold_hint": "插回后会自动还原" in cold[0] and "断开" in cold[0],
                "auto_selected": app.usb_serial}

    @step("usb_run_non_dict_result")
    def _():
        app.usb_busy = False
        got = []
        app._usb_run(lambda: "不是 dict", got.append)
        for _i in range(60):
            app._usb_pump()
            if got:
                break
            time.sleep(0.02)
        return {"ok": (got[0] if got else {}).get("ok"),
                "msg": (got[0] if got else {}).get("msg", "")[:20]}

    # ------------------------------------------------------------ 自定义参数
