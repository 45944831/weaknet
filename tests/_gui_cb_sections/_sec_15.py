# -*- coding: utf-8 -*-
"""GUI 回调探针的第 16 段：折叠卡片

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
    HERE, ROOT, app, pump, root, step = (ctx.HERE, ctx.ROOT, ctx.app, ctx.pump, ctx.root, ctx.step)

    # ------------------------------------------------------------ 折叠卡片
    @step("fold_toggle")
    def _():
        inner = app.custom_fold_inner
        if inner.winfo_manager():
            app.custom_toggle()
        app.custom_toggle()                    # 展开：on_toggle 先跑一次
        expanded = bool(inner.winfo_manager())
        app.custom_toggle()                    # 收起
        collapsed = not inner.winfo_manager()
        real = app.close_param_note

        def _boom():
            raise RuntimeError("小窗已销毁")

        app.close_param_note = _boom
        try:
            app.custom_toggle()                # on_toggle 出错也要照常展开
            after_err = bool(inner.winfo_manager())
        finally:
            app.close_param_note = real
            if inner.winfo_manager():
                app.custom_toggle()            # 收回收起状态
        return {"expanded": expanded, "collapsed": collapsed,
                "after_err": after_err, "restored": not inner.winfo_manager()}

    @step("goto_new_scene")
    def _():
        inner = app.custom_fold_inner
        if inner.winfo_manager():
            app.custom_toggle()
        before = bool(inner.winfo_manager())
        focused = []
        real_focus = app.mine_name_ent.focus_set
        app.mine_name_ent.focus_set = lambda: focused.append(1)
        try:
            app.goto_new_scene()
            pump(root, 8)                      # after(30) / after(60) 要真的跑到
        finally:
            app.mine_name_ent.focus_set = real_focus
        return {"before": before, "after": bool(inner.winfo_manager()),
                "focus_calls": len(focused)}

    # ------------------------------------------------------------ 自定义场景增删
