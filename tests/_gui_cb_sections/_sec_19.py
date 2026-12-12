# -*- coding: utf-8 -*-
"""GUI 回调探针的第 20 段：刷新兜底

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
    HERE, ROOT, W, app, park, step = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.park, ctx.step)

    # ------------------------------------------------------------ 刷新兜底
    @step("run_reports_error")
    def _():
        async def boom():
            raise ValueError("引擎拒绝了这次操作")

        out = app._run(boom())                 # 异常要变成弹窗，不能吞掉
        return {"ret": out}

    @step("refresh_closing_returns")
    def _():
        app._closing = True
        before = app._after_id
        app.refresh()                          # 正在关闭：不再排下一轮
        out = {"same": app._after_id is before}
        app._closing = False
        return out

    @step("refresh_tab_follows_user_scene")
    def _():
        item = W.get_user_presets()[0]
        W.G.preset_key = "u:" + item["id"]
        app._last_tab_key = None
        app.switch_tab("combo")
        app.refresh()                          # 选中的是自定义场景：自动翻回场景页
        return {"tab": app.cur_tab, "key": W.G.preset_key}

    @step("refresh_notes_follows_scene")
    def _():
        W.G.preset_key = "4g"
        app.open_preset_notes()
        park(app.notes_win)
        W.G.preset_key = "wifi"
        app.refresh()                          # 说明窗开着：正文里的「当前」要跟着换
        out = {"notes_key": app._notes_key}
        app.close_preset_notes()
        return out

    @step("refresh_inbox_broken")
    def _():
        real = W.G.inbox

        class _BadInbox:
            def __len__(self):
                raise TypeError("收件箱读不出来")

        W.G.inbox = _BadInbox()
        try:
            app.refresh()                      # 收件箱坏了：按钮文案不更新，界面照刷
            ok = True
        finally:
            W.G.inbox = real
        return {"ok": ok}

    @step("refresh_scope_tip_broken")
    def _():
        real = app._scope_tip

        def _boom():
            raise RuntimeError("范围提示算不出来")

        app._scope_tip = _boom
        try:
            app.refresh()
            ok = True
        finally:
            app._scope_tip = real
        return {"ok": ok}

    @step("refresh_presets_broken")
    def _():
        real = W.get_user_presets

        def _boom():
            raise RuntimeError("场景存档读不出来")

        W.get_user_presets = _boom
        try:
            app.refresh()
            ok = True
        finally:
            W.get_user_presets = real
        return {"ok": ok}

    @step("refresh_combos_broken")
    def _():
        real = W.get_combos

        def _boom():
            raise RuntimeError("组合存档读不出来")

        W.get_combos = _boom
        try:
            app.refresh()
            ok = True
        finally:
            W.get_combos = real
        return {"ok": ok}

    @step("refresh_picks_up_new_scene")
    def _():
        before = len(app.mine_btns)
        W.upsert_user_preset("外部新增", W.default_profile("外部新增"))
        app.refresh()                          # 别处新增了场景：按钮要跟着长出来
        return {"before": before, "after": len(app.mine_btns)}

    # ------------------------------------------------------------ 启动路径（纯函数）
