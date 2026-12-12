# -*- coding: utf-8 -*-
"""GUI 回调探针的第 12 段：限速总开关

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

    # ------------------------------------------------------------ 限速总开关
    # 引擎的启停本身由 test_e2e_journey.py 真起真停地验；这里只验 GUI 这一层
    # 的副作用：日志怎么写、按钮怎么变、停的时候有没有顺手还原手机。
    def _stub_limit():
        real = W.set_limit

        async def fake(on):
            W.G.limit_on = bool(on)
            return bool(on)

        return real, fake

    @step("run_toggle")
    def _():
        real, fake = _stub_limit()
        W.set_limit = fake
        try:
            W.G.limit_on = False
            app.toggle_run()                  # 开
            on = {"limit": W.G.limit_on, "btn": app.btn_run.cget("text")}
            app.toggle_run()                  # 关
            off = {"limit": W.G.limit_on, "btn": app.btn_run.cget("text")}
        finally:
            W.set_limit = real
        return {"on": on, "off": off}

    @step("stop_all")
    def _():
        real, fake = _stub_limit()
        W.set_limit = fake
        try:
            W.G.limit_on = True
            app.stop_all()
            after = {"limit": W.G.limit_on, "btn": app.btn_run.cget("text")}
        finally:
            W.set_limit = real
        return {"after": after}

    # ------------------------------------------------------------ 接管范围
