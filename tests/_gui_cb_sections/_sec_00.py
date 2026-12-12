# -*- coding: utf-8 -*-
"""GUI 回调探针的第 1 段：应用场景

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
    HERE, ROOT, W, app, step = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.step)

    # ------------------------------------------------------------ 应用场景
    @step("apply_builtin")
    def _():
        app.apply_preset("4g")
        return {"profile": W.G.profile.get("name"), "preset_key": W.G.preset_key}

    @step("apply_missing_combo")
    def _():
        app.apply_preset(W.COMBO_KEY_PREFIX + "__不存在__")
        return {"combo_id": W.G.combo_id}

    # 一支「场景全被删掉」的组合：不能开一个什么都不播的播放器
    dead = W.upsert_combo("已失效组合", [{"key": "no_such_scene", "seconds": 10}])[0]
    @step("apply_dead_combo")
    def _():
        app.apply_preset(W.COMBO_KEY_PREFIX + dead["id"])
        return {"combo_id": W.G.combo_id}

    good = W.upsert_combo("三连", [{"key": "4g", "seconds": 20},
                                   {"key": "wifi", "seconds": 10}])[0]
    @step("apply_good_combo")
    def _():
        app.apply_preset(W.COMBO_KEY_PREFIX + good["id"])
        return {"combo_id": W.G.combo_id, "preset_key": W.G.preset_key}

    # ------------------------------------------------------------ 组合编辑器

    # 跨段输出：后续分节要用，写回 ctx
    ctx.good = good
