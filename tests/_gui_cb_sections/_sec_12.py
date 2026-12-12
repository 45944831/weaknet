# -*- coding: utf-8 -*-
"""GUI 回调探针的第 13 段：接管范围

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
    HERE, ROOT, W, app, dialogs, park, step, tk = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.dialogs, ctx.park, ctx.step, ctx.tk)

    # ------------------------------------------------------------ 接管范围
    # gui_scope.py 的二级窗口此前一次都没被执行过。它管的是「哪些程序进弱网」：
    # 勾错或保存错都不会崩，但会把某些程序静默排除在测试之外 —— 报告里看不出来，
    # 只有人肉对比才发现。
    #
    # 候选程序来自真实进程列表，直接读会随「本机此刻开了什么程序」而变。这里换成
    # 固定三个名字，断言才能写死；`list_procs` 一并换掉，免得真去枚举进程。
    from gui import scope as gui_scope

    _real_list_procs = W.list_procs
    W.list_procs = lambda: []
    W.G.scope_seen = {"alpha.exe": 1, "beta.exe": 1, "gamma.exe": 1}
    W.set_scope("all", [])

    def _scope_view():
        return list(app.scope_box.get(0, "end"))

    @step("scope_initial")
    def _():
        return {"mode": W.G.scope_mode,
                "lab": app.lab_scope.cget("text"),
                "all_btn": app.scope_all_btn.cget("text"),
                "open_btn": app.scope_open_btn.cget("text")}

    @step("scope_all_noop")
    def _():
        # 引擎已经是 all，再点一次「接管一切」不该多写一条日志
        app.scope_all()
        return {"mode": W.G.scope_mode}

    @step("scope_open")
    def _():
        app.open_scope()
        park(app.scope_win)
        return {"title": app.scope_win.title(),
                "is_toplevel": isinstance(app.scope_win, tk.Toplevel),
                "view": _scope_view(),
                "count": app.lab_scope_count.cget("text"),
                "label": app.lab_scope_list.cget("text"),
                "mode": app.scope_mode.get(),
                "dirty": app._scope_dirty()}

    @step("scope_open_again")
    def _():
        win = app.scope_win

        def tops():
            return len([w for w in app.root.winfo_children()
                        if isinstance(w, tk.Toplevel)])
        before = tops()
        app.open_scope()                     # 已经开着：提到前台，不重复建
        return {"same": app.scope_win is win, "before": before, "after": tops()}

    @step("scope_select")
    def _():
        app.scope_box.selection_set(0)
        app._scope_on_select()
        return {"sel": sorted(app.scope_sel),
                "count": app.lab_scope_count.cget("text"),
                "dirty": app._scope_dirty()}

    @step("scope_search")
    def _():
        app.scope_search.set("et")
        app._scope_fill()
        return {"view": _scope_view(),
                "label": app.lab_scope_list.cget("text"),
                "kept": sorted(app.scope_sel)}

    @step("scope_all_filtered")
    def _():
        app._scope_all(True)                 # 全选只作用于筛出来的那部分
        return {"sel": sorted(app.scope_sel),
                "count": app.lab_scope_count.cget("text")}

    @step("scope_clear_filtered")
    def _():
        app._scope_all(False)
        return {"sel": sorted(app.scope_sel)}

    @step("scope_clear_all")
    def _():
        app.scope_search.set("")
        app._scope_fill()
        app.clear_scope()
        return {"sel": sorted(app.scope_sel), "view": len(_scope_view())}

    @step("scope_close_dirty_keep")
    def _():
        app.scope_box.selection_set(0)
        app._scope_on_select()               # 制造未保存改动
        dialogs.answer = False               # 用户在确认框上选「否」
        try:
            r = app.close_scope()
        finally:
            dialogs.answer = True
        return {"returned": r, "win": app.scope_win is not None,
                "mode": app.scope_mode.get()}

    @step("scope_close_dirty_discard")
    def _():
        r = app.close_scope()                # 这次选「是」：放弃改动
        return {"returned": r, "win": app.scope_win is None,
                "mode": app.scope_mode.get(), "sel": sorted(app.scope_sel)}

    @step("scope_close_when_closed")
    def _():
        return {"returned": app.close_scope()}

    @step("scope_close_clean")
    def _():
        app.open_scope()
        park(app.scope_win)
        r = app.close_scope()                # 没有改动：不该弹确认框
        return {"returned": r, "win": app.scope_win is None}

    @step("scope_sync_count_no_win")
    def _():
        # 窗口关掉之后，`lab_scope_count` 是个已销毁的控件。`_scope_sync_count`
        # 必须在碰它之前就返回 —— 否则主界面每次刷新都会抛 TclError。
        app._scope_sync_count()
        return {"win": app.scope_win is None}

    @step("scope_apply_only")
    def _():
        app.open_scope()
        park(app.scope_win)
        app.scope_mode.set("only")
        app.scope_box.selection_set(0)
        app.scope_box.selection_set(1)
        app._scope_on_select()
        app.apply_scope()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "win": app.scope_win is None,
                "lab": app.lab_scope.cget("text"),
                "all_btn": app.scope_all_btn.cget("text"),
                "open_btn": app.scope_open_btn.cget("text")}

    @step("scope_apply_exclude")
    def _():
        app.open_scope()
        park(app.scope_win)
        app.scope_mode.set("exclude")
        app.scope_box.selection_set(2)
        app._scope_on_select()
        app.apply_scope()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "lab": app.lab_scope.cget("text")}

    @step("scope_apply_empty_only")
    def _():
        app.open_scope()
        park(app.scope_win)
        app.scope_mode.set("only")
        app.clear_scope()
        app.apply_scope()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "lab": app.lab_scope.cget("text")}

    @step("scope_all_from_only")
    def _():
        app.scope_all()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "lab": app.lab_scope.cget("text"),
                "all_btn": app.scope_all_btn.cget("text"),
                "open_btn": app.scope_open_btn.cget("text")}

    @step("scope_all_with_win_open")
    def _():
        W.set_scope("only", ["alpha.exe"])
        app.scope_mode.set("only")
        app.open_scope()
        park(app.scope_win)
        app.scope_all()                      # 窗口开着时也要把列表重画一遍
        view = _scope_view()
        app.close_scope(force=True)
        return {"mode": W.G.scope_mode, "view": view,
                "sel": sorted(app.scope_sel)}

    @step("scope_reload_with_win")
    def _():
        app.open_scope()
        park(app.scope_win)
        W.G.scope_seen["delta.exe"] = 1
        app.reload_scope()
        view = _scope_view()
        app.close_scope(force=True)
        W.G.scope_seen.pop("delta.exe", None)
        return {"view": view}

    W.list_procs = _real_list_procs

    # ------------------------------------------------------------ 快捷键守卫
