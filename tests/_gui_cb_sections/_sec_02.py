# -*- coding: utf-8 -*-
"""GUI 回调探针的第 3 段：说明窗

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
    HERE, ROOT, app, park, step = (ctx.HERE, ctx.ROOT, ctx.app, ctx.park, ctx.step)

    # ------------------------------------------------------------ 说明窗
    @step("shortcuts_twice")
    def _():
        app.show_shortcuts()
        park(getattr(app, "keys_win", None))
        first = app.keys_win
        app.show_shortcuts()                 # 第二次应当提到前台，而不是再建一个
        park(getattr(app, "keys_win", None))
        return {
            "title": first.title(),
            "same_window": app.keys_win is first,
            "labels": len(first.winfo_children()),
        }

    @step("param_note_toggle")
    def _():
        app.open_param_note("down_kbps")
        park(getattr(app, "param_win", None))
        opened = app.param_win is not None
        title = app.param_win.title() if opened else ""
        app.open_param_note("down_kbps")     # 再点同一个「！」应当收起
        return {"opened": opened, "title": title,
                "closed_by_second_click": app.param_win is None}

    @step("param_note_switch")
    def _():
        app.open_param_note("down_kbps")
        park(getattr(app, "param_win", None))
        first = app.param_win
        app.open_param_note("loss_pct")      # 换一个参数：换成新的，不叠第二个
        park(getattr(app, "param_win", None))
        return {"replaced": app.param_win is not first,
                "title": app.param_win.title() if app.param_win else ""}

    @step("param_note_unknown_key")
    def _():
        before = app.param_win
        app.open_param_note("__没有这个参数__")
        return {"unchanged": app.param_win is before}

    @step("combo_notes")
    def _():
        app.open_combo_notes()
        park(getattr(app, "combo_notes_win", None))
        w = app.combo_notes_win
        return {"title": w.title() if w else "",
                "children": len(w.winfo_children()) if w else 0}

    # ------------------------------------------------------------ 环境共享面板
