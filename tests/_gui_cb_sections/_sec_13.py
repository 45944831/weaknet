# -*- coding: utf-8 -*-
"""GUI 回调探针的第 14 段：快捷键守卫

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
    HERE, ROOT, app, park, pump, root, step, tk = (ctx.HERE, ctx.ROOT, ctx.app, ctx.park, ctx.pump, ctx.root, ctx.step, ctx.tk)

    # ------------------------------------------------------------ 快捷键守卫
    # 这一组量的是「不该触发的时候有没有真的不触发」。快捷键守卫、左栏滚轮的
    # 命中判断、滚动条按需显隐，坏掉都不会崩：只是打字时 Ctrl+R 把限速打开了、
    # 滚右栏日志时左栏跟着跑、小屏上滚动条压住卡片 —— 全得人肉点一遍才发现。
    #
    # 焦点一律用桩代替 `root.focus_get()`：探针窗口在屏幕外，从没拿到过键盘焦点，
    # 真去问只会得到 None，那「焦点在输入框时不劫持」这条就永远测不到。
    def _tops():
        return len([w for w in app.root.winfo_children()
                    if isinstance(w, tk.Toplevel)])

    class Broken:
        """任何属性/方法访问都抛错的占位控件：用来走「控件已销毁」的兜底分支。"""

        def __getattr__(self, name):
            raise RuntimeError("控件已销毁：%s" % name)

    # 前面几段留着说明窗（场景说明 / 参数说明 / 组合说明）没关。它们的「还在不在」
    # 正是 _any_dialog_open 要判的东西 —— 不先收干净，快捷键守卫会一律短路，
    # 后面所有动作都变成「什么都没发生」，测了个寂寞。
    app.close_param_note()
    app.close_preset_notes()
    app.close_combo_notes()
    app.close_combo_editor()
    app.close_shortcuts()
    pump(root, 2)

    @step("shortcut_runs_action")
    def _():
        real = app.root.focus_get
        app.root.focus_get = lambda: None
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 正常路径：动作真的执行了
            mid = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 收回原状，别影响后面的步骤
        finally:
            app.root.focus_get = real
        return {"before": before, "mid": mid,
                "restored": bool(app._diag_body.winfo_manager())}

    @step("shortcut_blocked_in_text")
    def _():
        real = app.root.focus_get
        app.root.focus_get = lambda: app.mine_name_ent
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")
            after = bool(app._diag_body.winfo_manager())
        finally:
            app.root.focus_get = real
        return {"focused_class": app.mine_name_ent.winfo_class(),
                "before": before, "after": after}

    @step("shortcut_focus_error")
    def _():
        def boom():
            raise RuntimeError("没有焦点窗口")
        real = app.root.focus_get
        app.root.focus_get = boom
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 问不到焦点也要照常执行
            after = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")
        finally:
            app.root.focus_get = real
        return {"before": before, "after": after}

    @step("shortcut_unknown_action")
    def _():
        app._shortcut("这个动作不存在")          # 名字对不上：什么都不做，不能抛
        return {"ok": True}

    @step("shortcut_blocked_when_closing")
    def _():
        app._closing = True
        before = bool(app._diag_body.winfo_manager())
        app._shortcut("toggle_diag")
        after = bool(app._diag_body.winfo_manager())
        app._closing = False
        return {"before": before, "after": after}

    @step("dialog_open_blocks_shortcut")
    def _():
        base = app._any_dialog_open()
        still_open = []
        for name in ("notes_win", "param_win", "scope_win", "share_win",
                     "combo_win", "combo_notes_win", "keys_win"):
            win = getattr(app, name, None)
            try:
                if win is not None and win.winfo_exists():
                    still_open.append(name)
            except Exception:
                still_open.append(name + "?")
        app.show_shortcuts()
        park(app.keys_win)
        pump(root, 2)
        with_keys = app._any_dialog_open()
        real = app.root.focus_get
        app.root.focus_get = lambda: None
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 说明窗开着：主窗快捷键让路
            blocked = bool(app._diag_body.winfo_manager())
        finally:
            app.root.focus_get = real
        app.close_shortcuts()
        pump(root, 2)
        # 判定不了「窗口还在不在」时不能抛：这时按 F1 应当重建而不是弹异常
        app.scope_win = Broken()
        broken = app._any_dialog_open()
        app.scope_win = None
        return {"base": base, "with_keys": with_keys, "before": before,
                "blocked": blocked, "broken": broken,
                "still_open": still_open,
                "after": app._any_dialog_open()}

    @step("shortcut_window_reentry")
    def _():
        app.show_shortcuts()
        park(app.keys_win)
        win = app.keys_win
        n_before = _tops()
        app.show_shortcuts()                   # 已经开着：提到前台，不建第二个
        out = {"same": app.keys_win is win, "before": n_before,
               "after": _tops(), "title": win.title()}
        app.close_shortcuts()
        return out

    @step("shortcut_window_rebuild")
    def _():
        app.keys_win = Broken()                # 旧窗已被销毁，但引用还留着
        n_before = _tops()
        app.show_shortcuts()                   # 判定失效就重建，而不是把异常抛给用户
        out = {"before": n_before, "after": _tops(),
               "is_toplevel": isinstance(app.keys_win, tk.Toplevel)}
        park(app.keys_win)
        app.close_shortcuts()
        return out

    @step("shortcut_window_close_edges")
    def _():
        app.keys_win = None
        app.close_shortcuts()                  # 没开过：什么都不做
        no_win = app.keys_win is None
        app.show_shortcuts()
        park(app.keys_win)
        win = app.keys_win
        win.winfo_exists = lambda: False        # 被别处销毁了
        app.close_shortcuts()                  # 仍要把引用清掉，否则下次 F1 提空窗
        cleared = app.keys_win is None
        win.destroy()
        return {"no_win": no_win, "cleared": cleared}

    # ------------------------------------------------------------ 左栏滚动

    # 跨段输出：后续分节要用，写回 ctx
    ctx.Broken = Broken
