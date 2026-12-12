# -*- coding: utf-8 -*-
"""GUI 回调探针的第 10 段：导出报告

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
    GUI, HERE, ROOT, W, app, dialogs, step, tmp = (ctx.GUI, ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.dialogs, ctx.step, ctx.tmp)

    # ------------------------------------------------------------ 导出报告
    # 报告会被转发给开发、贴进 issue，所以有两条硬约束：默认脱敏、事件里
    # 只记文件名（完整路径含 Windows 用户名）。
    rep_dir = tmp / "reports"
    rep_dir.mkdir(exist_ok=True)
    save_asks = []

    def _stub_save(path):
        def f(**kw):
            save_asks.append(kw.get("initialfile"))
            return str(path)
        return f

    @step("export_cancelled")
    def _():
        p = rep_dir / "cancelled.md"
        gui = GUI
        gui.filedialog.asksaveasfilename = _stub_save(p)
        n = len(save_asks)
        dialogs.answer3 = None                # 用户按了「取消」
        try:
            app.export_report()
        finally:
            dialogs.answer3 = True
        return {"written": p.exists(), "save_asked": len(save_asks) - n}

    @step("export_redacted")
    def _():
        p = rep_dir / "report.md"
        GUI.filedialog.asksaveasfilename = _stub_save(p)
        before = len(W.G.events)
        dialogs.answer3 = True                # 选「是」：脱敏
        dialogs.answer = False                # 「是否现在打开」→ 否
        try:
            app.export_report()
        finally:
            dialogs.answer3 = True
            dialogs.answer = True
        body = p.read_text(encoding="utf-8") if p.exists() else ""
        evs = [e["msg"] for e in list(W.G.events)[before:]
               if e.get("type") == "export"]
        return {"written": p.exists(), "size": len(body),
                "event": evs,
                "full_path_in_event": str(p) in " ".join(evs)}

    @step("export_write_fails")
    def _():
        p = rep_dir / "没有这个目录" / "report.md"
        GUI.filedialog.asksaveasfilename = _stub_save(p)
        dialogs.answer3 = True
        try:
            app.export_report()
        finally:
            dialogs.answer3 = True
        return {"written": p.exists()}

    @step("export_opens_after_save")
    def _():
        p = rep_dir / "open_me.md"
        GUI.filedialog.asksaveasfilename = _stub_save(p)
        opened = []
        real_start = getattr(os, "startfile", None)
        os.startfile = lambda q: opened.append(q)
        try:
            dialogs.answer3 = True
            dialogs.answer = True             # 「是否现在打开」→ 是
            app.export_report()
        finally:
            dialogs.answer3 = True
            dialogs.answer = True
            if real_start is None:
                del os.startfile
            else:
                os.startfile = real_start
        return {"opened": opened, "written": p.exists()}

    # ------------------------------------------------------------ 系统代理 / 局域网
