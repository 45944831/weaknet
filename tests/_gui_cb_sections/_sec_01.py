# -*- coding: utf-8 -*-
"""GUI 回调探针的第 2 段：组合编辑器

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
    HERE, ROOT, W, app, good, park, step, tk = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.good, ctx.park, ctx.step, ctx.tk)

    # ------------------------------------------------------------ 组合编辑器
    @step("editor_new")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        return {
            "is_toplevel": isinstance(app.combo_win, tk.Toplevel),
            "title": app.combo_win.title(),
            "rows": len(app._combo_rows),
            "name": app.combo_name.get(),
            "del_btn_visible": bool(app.btn_combo_del_in.winfo_manager()),
        }

    @step("save_no_name")
    def _():
        app.combo_name.set("   ")
        app.save_combo()
        return {"combos": len(W.get_combos())}

    @step("save_no_time")
    def _():
        app.combo_name.set("没时间")
        row = app._combo_rows[0]
        row["mv"].set("0")
        row["sv"].set("0")
        app.save_combo()
        return {"combos": len(W.get_combos())}

    @step("save_ok")
    def _():
        app.combo_name.set("通勤")
        row = app._combo_rows[0]
        row["mv"].set("1")
        row["sv"].set("30")
        app.save_combo()
        names = [c["name"] for c in W.get_combos()]
        return {
            "names": names,
            "editor_reset_name": app.combo_name.get(),
            "editor_reset_rows": len(app._combo_rows),
            "title": app.combo_win.title(),
            "tip": app.lab_combo_tip.cget("text"),
        }

    @step("add_rows_to_cap")
    def _():
        for _i in range(W.MAX_COMBO_STEPS + 2):
            app._combo_add_row()
        return {
            "rows": len(app._combo_rows),
            "add_state": str(app.btn_combo_add.cget("state")),
            "add_text": str(app.btn_combo_add.cget("text")),
        }

    @step("del_row")
    def _():
        app._combo_del_row(app._combo_rows[0])
        return {
            "rows": len(app._combo_rows),
            "add_state": str(app.btn_combo_add.cget("state")),
            "add_text": str(app.btn_combo_add.cget("text")),
        }

    @step("editor_existing")
    def _():
        app.open_combo_editor(good["id"])
        park(app.combo_win)
        return {
            "title": app.combo_win.title(),
            "name": app.combo_name.get(),
            "rows": len(app._combo_rows),
            "del_btn_visible": bool(app.btn_combo_del_in.winfo_manager()),
            "editing": app._combo_editing,
        }

    @step("delete_in_editor")
    def _():
        app._combo_delete_in_editor()
        return {
            "names": [c["name"] for c in W.get_combos()],
            "win": app.combo_win is None,
        }

    # ------------------------------------------------------------ 说明窗
