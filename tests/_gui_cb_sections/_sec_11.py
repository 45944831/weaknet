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
    HERE, ROOT, W, app, dialogs, step = (
        ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.dialogs, ctx.step)

    # ------------------------------------------------------------ 限速总开关
    # 引擎的启停本身由 test_e2e_journey.py 真起真停地验；这里只验 GUI 这一层
    # 的副作用：日志怎么写、按钮怎么变、停的时候有没有顺手还原手机。
    def _stub_limit():
        real = W.set_limit

        async def fake(on):
            W.G.limit_on = bool(on)
            return bool(on)

        return real, fake

    # 开启限速会触发「本机未接管」引导（2026-12-21 新增）。本组用例测的是开关
    # 本身，把接管判定桩成「已接管」，让引导不出现，保持原有断言语义不变。
    # 引导逻辑本身由下面的 run_takeover_prompt* 步骤单独覆盖。
    def _stub_owned():
        real = (W.sysproxy_owned, W.sysproxy_owned_by_this_process, W.tun_is_active)
        W.sysproxy_owned = lambda: True
        W.sysproxy_owned_by_this_process = lambda: True
        W.tun_is_active = lambda: True
        return real

    def _restore_owned(real):
        W.sysproxy_owned, W.sysproxy_owned_by_this_process, W.tun_is_active = real

    @step("run_toggle")
    def _():
        real, fake = _stub_limit()
        owned = _stub_owned()
        W.set_limit = fake
        try:
            W.G.limit_on = False
            app.toggle_run()                  # 开
            on = {"limit": W.G.limit_on, "btn": app.btn_run.cget("text")}
            app.toggle_run()                  # 关
            off = {"limit": W.G.limit_on, "btn": app.btn_run.cget("text")}
        finally:
            W.set_limit = real
            _restore_owned(owned)
        return {"on": on, "off": off}

    @step("stop_all")
    def _():
        real, fake = _stub_limit()
        owned = _stub_owned()
        W.set_limit = fake
        try:
            W.G.limit_on = True
            app.stop_all()
            after = {"limit": W.G.limit_on, "btn": app.btn_run.cget("text")}
        finally:
            W.set_limit = real
            _restore_owned(owned)
        return {"after": after}

    # --- 开启限速时的「本机未接管」引导（新行为） --------------------------------
    # 验证三件事：未接管才问、问了不擅自写（走 toggle_sysproxy 桩）、
    # 用户选「否」时限速照常开且不反问（本轮只问一次）。
    def _stub_takeover_prompt():
        real = (W.set_limit, W.sysproxy_owned,
                W.sysproxy_owned_by_this_process, W.tun_is_active)
        real_toggle = app.toggle_sysproxy
        calls = {"takeover": 0, "toggle": 0}

        async def fake(on):
            W.G.limit_on = bool(on)
            calls["toggle"] += 1
            return bool(on)

        def fake_toggle():
            calls["takeover"] += 1

        W.set_limit = fake
        W.sysproxy_owned = lambda: False
        W.sysproxy_owned_by_this_process = lambda: False
        W.tun_is_active = lambda: False
        app.toggle_sysproxy = fake_toggle
        return real, real_toggle, calls

    def _restore_takeover_prompt(real, real_toggle):
        (W.set_limit, W.sysproxy_owned,
         W.sysproxy_owned_by_this_process, W.tun_is_active) = real
        app.toggle_sysproxy = real_toggle

    @step("run_takeover_prompt_accept")
    def _():
        """未接管 + 答「是」→ 走一键接管桩。"""
        real, real_toggle, calls = _stub_takeover_prompt()
        dialogs.answer = True
        try:
            W.G.limit_on = False
            app._takeover_prompted = False
            app.toggle_run()                  # 开 → 弹引导，答是
        finally:
            _restore_takeover_prompt(real, real_toggle)
            dialogs.answer = True
        return {"takeover": calls["takeover"]}

    @step("run_takeover_prompt_once")
    def _():
        """同一轮里重复点开限速，只问一次（关掉限速才重置、下轮再问）。"""
        real, real_toggle, calls = _stub_takeover_prompt()
        dialogs.answer = True
        try:
            app._takeover_prompted = False
            W.G.limit_on = False
            app.toggle_run()                  # 第一次开 → 问
            W.G.limit_on = False              # 模拟再次点开（不经过停止）
            app.toggle_run()                  # 第二次开 → 不应再问
        finally:
            _restore_takeover_prompt(real, real_toggle)
            dialogs.answer = True
        return {"takeover": calls["takeover"],
                "confirm": [d[0] for d in dialogs.calls]}

    @step("run_takeover_prompt_decline")
    def _():
        """未接管 + 答「否」→ 不接管，但限速照常开。"""
        real, real_toggle, calls = _stub_takeover_prompt()
        dialogs.answer = False
        try:
            W.G.limit_on = False
            app._takeover_prompted = False
            app.toggle_run()
            on = W.G.limit_on
        finally:
            _restore_takeover_prompt(real, real_toggle)
            dialogs.answer = True
        return {"takeover": calls["takeover"], "limit_on": on}

    @step("run_takeover_prompt_already_owned")
    def _():
        """已接管（系统代理是本实例的）→ 不弹引导。"""
        real, real_toggle, calls = _stub_takeover_prompt()
        W.sysproxy_owned = lambda: True
        dialogs.answer = True
        try:
            W.G.limit_on = False
            app._takeover_prompted = False
            app.toggle_run()
        finally:
            _restore_takeover_prompt(real, real_toggle)
            dialogs.answer = True
        return {"takeover": calls["takeover"],
                "confirm": [d[0] for d in dialogs.calls]}

    # ------------------------------------------------------------ 接管范围
