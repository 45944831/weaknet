# -*- coding: utf-8 -*-
"""GUI 回调探针的第 9 段：自定义参数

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
    GUI, HERE, ROOT, W, app, step = (ctx.GUI, ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.step)

    # ------------------------------------------------------------ 自定义参数
    # 这一段测的是「填错了会怎样」。把非法输入当成 0 是最坏的退化：0 是合法
    # 参数，界面上看不出改过，而用户配好的限速被悄悄改成「直连」。
    @step("custom_field_bad_keeps_old_value")
    def _():
        W.G.limit_on = False
        before = app.vars["down_kbps"].get()
        app.vars["down_kbps"].set("abc")      # 不是数字
        prof, bad = app._read_custom_fields()
        return {"bad": bad, "before": before, "kept": prof["down_kbps"],
                "field": app.vars["down_kbps"].get(),
                "err": app.lab_custom_err.cget("text"),
                "err_visible": bool(app.lab_custom_err.winfo_manager())}

    @step("custom_field_fixed_hides_error")
    def _():
        app.vars["down_kbps"].set("500")
        prof, bad = app._read_custom_fields()
        return {"bad": bad, "down": prof["down_kbps"],
                "err_visible": bool(app.lab_custom_err.winfo_manager())}

    @step("custom_apply_zero_means_direct")
    def _():
        W.G.limit_on = False
        for key, _l, _u, _t in GUI.FIELDS:
            app.vars[key].set("0")
        app.apply_custom()
        return {"name": W.G.profile.get("name"),
                "down": W.G.profile.get("down_kbps")}

    @step("custom_apply_only_loss_down")
    def _():
        # 审计② M5：apply_custom 手写字段列表漏判 loss_up_pct / loss_down_pct /
        # jitter_ms / reorder_pct，只填下行丢包会被误标「直连（不限制）」。
        W.G.limit_on = False
        for key, _l, _u, _t in GUI.FIELDS:
            app.vars[key].set("0")
        app.vars["loss_burst_len"].set("1")  # 该项最小 1，设 0 会被判越界
        app.vars["loss_down_pct"].set("15")
        app.apply_custom()
        # 未开启限速时 apply_custom 只记参数不落 W.G.profile（既有契约），
        # 所以从事件文案里看它把这组参数叫什么名字。
        # 只看本步骤最后一条 config 事件：前一步的「直连（不限制）」还留在历史里
        cfgs = [e.get("msg", "") for e in list(W.G.events)
                if isinstance(e, dict) and e.get("type") == "config"]
        return {"name": cfgs[-1] if cfgs else "",
                "loss_down": W.G.profile.get("loss_down_pct")}

    @step("custom_apply_values")
    def _():
        W.G.limit_on = False
        app.vars["down_kbps"].set("1234")
        app.vars["latency_down_ms"].set("250")
        app.apply_custom()
        return {"down": W.G.profile.get("down_kbps"),
                "lat": W.G.profile.get("latency_down_ms"),
                "name": W.G.profile.get("name")}

    # ------------------------------------------------------------ 导出报告
