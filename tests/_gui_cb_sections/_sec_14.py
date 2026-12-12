# -*- coding: utf-8 -*-
"""GUI 回调探针的第 15 段：左栏滚动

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
    HERE, OFFSCREEN, ROOT, app, pump, root, step, tk = (ctx.HERE, ctx.OFFSCREEN, ctx.ROOT, ctx.app, ctx.pump, ctx.root, ctx.step, ctx.tk)

    # ------------------------------------------------------------ 左栏滚动
    @step("left_hit")
    def _():
        class _BadMaster:
            @property
            def master(self):
                raise RuntimeError("控件已销毁")

        return {"inner": app._left_hit(app.mine_grid),
                "col": app._left_hit(app.col_left),
                "canvas": app._left_hit(app.left_canvas),
                "canvas_strict": app._left_hit(app.left_canvas,
                                               allow_canvas=False),
                "none": app._left_hit(None),
                "broken": app._left_hit(_BadMaster()),
                "in_left": app._in_left_col(app.mine_grid),
                "logbox": app._left_hit(app.logbox)}

    @step("left_wheel")
    def _():
        class _Ev:
            def __init__(self, widget, delta):
                self.widget, self.delta = widget, delta

        app.switch_tab("scene")
        root.geometry("880x320%s" % OFFSCREEN)     # 压矮窗口，左栏一定装不下
        pump(root, 3)
        canvas = app.left_canvas
        canvas.yview_moveto(0.0)
        pump(root, 1)
        before = canvas.yview()[0]
        app._left_wheel(_Ev(app.mine_grid, -120))  # 指针在左栏：往下翻
        pump(root, 1)
        down = canvas.yview()[0]
        app._left_wheel(_Ev(app.logbox, -120))     # 指针在右栏日志：不许抢
        pump(root, 1)
        after_other = canvas.yview()[0]
        app._left_wheel(_Ev(app.mine_grid, 0))     # 触控板给 0：不动
        pump(root, 1)
        after_zero = canvas.yview()[0]
        real_map = canvas.winfo_ismapped
        canvas.winfo_ismapped = lambda: 0
        try:
            app._left_wheel(_Ev(app.mine_grid, -120))   # 还没显示出来：不翻
            hidden = canvas.yview()[0]
        finally:
            canvas.winfo_ismapped = real_map
        real_scroll = canvas.yview_scroll

        def _dead_scroll(*_a, **_k):
            raise tk.TclError("画布没了")

        canvas.yview_scroll = _dead_scroll
        try:
            app._left_wheel(_Ev(app.mine_grid, -120))   # 翻不动也不能炸
            broken_ok = True
        finally:
            canvas.yview_scroll = real_scroll
        return {"before": before, "down": down, "after_other": after_other,
                "after_zero": after_zero, "hidden": hidden,
                "broken_ok": broken_ok,
                "break_ret": app._left_wheel_break(_Ev(app.mine_grid, 120))}

    @step("left_scrollbar_toggle")
    def _():
        app._left_sb_busy = False
        app._left_scroll_set(0.0, 0.5)          # 装不下：滚动条出现
        shown = bool(app.left_sb.winfo_manager())
        app._left_scroll_set(0.0, 1.0)          # 装得下：收起来
        hidden = not app.left_sb.winfo_manager()
        app._left_scroll_set(0.0, 1.0)          # 已经收着，再调一次也不该重复动
        return {"shown": shown, "hidden": hidden,
                "still_hidden": not app.left_sb.winfo_manager()}

    @step("left_scrollbar_defensive")
    def _():
        class _BadSet:
            def set(self, *a):
                raise tk.TclError("滚动条已销毁")

        class _Stuck:
            def set(self, *a):
                pass

            def winfo_manager(self):
                return "pack"

            def pack_forget(self):
                raise tk.TclError("拆不掉")

        real = app.left_sb
        app.left_sb = _BadSet()
        try:
            app._left_scroll_set(0.0, 0.5)      # 滚动条坏了不能让回调炸掉
            broken_set = True
        finally:
            app.left_sb = real
        app.left_sb.pack_forget()
        app._left_sb_busy = True
        app._left_scroll_set(0.0, 0.5)          # 重入标记：自己调自己直接返回
        blocked = not app.left_sb.winfo_manager()
        app._left_sb_busy = False
        app.left_sb = _Stuck()
        try:
            app._left_scroll_set(0.0, 1.0)      # 收不起来也不能炸
            broken_hide = True
        finally:
            app.left_sb = real
            app._left_sb_busy = False
        return {"broken_set": broken_set, "blocked": blocked,
                "broken_hide": broken_hide}

    @step("left_ensure_visible")
    def _():
        app.switch_tab("scene")
        root.geometry("880x320%s" % OFFSCREEN)
        pump(root, 3)
        canvas = app.left_canvas
        canvas.yview_moveto(0.0)
        pump(root, 1)
        target = app.col_left.winfo_children()[-1]   # 最下面那张卡片
        before = canvas.yview()[0]
        app._left_ensure_visible(target)             # 在可视区外：滚过去
        pump(root, 2)
        moved = canvas.yview()[0]
        app._left_ensure_visible(target)             # 已经可见：不该再动
        pump(root, 2)
        again = canvas.yview()[0]
        app._left_ensure_visible(app.col_left)       # 比可视区还高：对齐顶部
        pump(root, 2)
        top = canvas.yview()[0]
        app._left_ensure_visible(app.logbox)         # 不在左栏：不归它管
        return {"before": before, "moved": moved, "again": again, "top": top,
                "total": app.col_left.winfo_height(),
                "view": canvas.winfo_height()}

    # ------------------------------------------------------------ 折叠卡片
