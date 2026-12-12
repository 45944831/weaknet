# -*- coding: utf-8 -*-
"""GUI 回调探针的第 21 段：启动路径（纯函数）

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
    GUI, HERE, ROOT, W, step, tmp = (ctx.GUI, ctx.HERE, ctx.ROOT, ctx.W, ctx.step, ctx.tmp)

    # ------------------------------------------------------------ 启动路径（纯函数）
    @step("pick_ports_all_free")
    def _():
        real = W.can_bind
        W.can_bind = lambda port, host: True
        try:
            return {"ports": list(GUI.pick_ports(8888, 8899))}
        finally:
            W.can_bind = real

    @step("pick_ports_ctrl_taken_by_us")
    def _():
        real_bind, real_run = W.can_bind, W.is_weaknet_running
        W.can_bind = lambda port, host: port != 8899
        W.is_weaknet_running = lambda port: True
        try:
            return {"ports": list(GUI.pick_ports(8888, 8899))}
        finally:
            W.can_bind, W.is_weaknet_running = real_bind, real_run

    @step("pick_ports_both_shifted")
    def _():
        real_bind = W.can_bind
        real_free = W.find_free_port
        real_run = W.is_weaknet_running
        W.can_bind = lambda port, host: False
        W.find_free_port = lambda port, host, exclude=(): port + 100
        W.is_weaknet_running = lambda port: False
        try:
            return {"ports": list(GUI.pick_ports(8888, 8899))}
        finally:
            W.can_bind = real_bind
            W.find_free_port = real_free
            W.is_weaknet_running = real_run

    @step("pick_ports_excludes_other_port")
    def _():
        # 控制口顺延撞到代理口曾导致 EADDRINUSE：GUI 路径当时没把代理口
        # 传给 find_free_port 的 exclude，产物（EXE 走 GUI）就一直带伤。
        # 这里把 exclude 实参原样回传，断言两个方向的顺延都排除了对方。
        real_bind = W.can_bind
        real_free = W.find_free_port
        real_run = W.is_weaknet_running
        seen = []

        def _free(port, host, exclude=()):
            seen.append((port, list(exclude)))
            return port + 100

        W.can_bind = lambda port, host: False
        W.find_free_port = _free
        W.is_weaknet_running = lambda port: False
        try:
            ports = list(GUI.pick_ports(8888, 8899))
        finally:
            W.can_bind = real_bind
            W.find_free_port = real_free
            W.is_weaknet_running = real_run
        return {"ports": ports, "seen": seen}

    @step("announce_writes_ready_file")
    def _():
        path = str(tmp / "ready.json")
        GUI._announce("READY", {"status": "ready", "pid": 1}, path)
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        GUI._announce("FAILED", {"status": "failed"}, None)   # 没给文件：只打 stdout
        return {"file": data}

    @step("headless_ready_reports")
    def _():
        real = W.is_weaknet_running
        path = str(tmp / "ready2.json")
        W.is_weaknet_running = lambda port: True
        try:
            ok = GUI._headless_ready(8888, 8899, path, timeout=1.0)
        finally:
            W.is_weaknet_running = real
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return {"ok": ok, "status": data.get("status"),
                "ctrl": data.get("ctrl_port")}

    @step("headless_ready_times_out")
    def _():
        real = W.is_weaknet_running
        path = str(tmp / "ready3.json")
        W.is_weaknet_running = lambda port: False
        try:
            ok = GUI._headless_ready(8888, 8899, path, timeout=0.0)
        finally:
            W.is_weaknet_running = real
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return {"ok": ok, "status": data.get("status"),
                "reason": data.get("reason")}

    @step("headless_ready_waits_for_engine")
    def _():
        """引擎比宿主慢半拍是常态：等一轮再报，不能一上来就判失败。"""
        real = W.is_weaknet_running
        calls = []

        def _ready_after_one(port):
            calls.append(port)
            return len(calls) > 1

        W.is_weaknet_running = _ready_after_one
        path = str(tmp / "ready4.json")
        try:
            ok = GUI._headless_ready(8888, 8899, path, timeout=2.0)
        finally:
            W.is_weaknet_running = real
        return {"ok": ok, "calls": len(calls)}

    @step("main_reports_already_running")
    def _():
        """已经有实例在跑时，第二个进程要报 already 并退出，而不是再绑一次端口。"""
        real_argv, real_pick = sys.argv, GUI.pick_ports
        real_headless = GUI._HEADLESS
        path = str(tmp / "already.json")
        sys.argv = ["weaknet_gui.py", "--headless", "--ready-file", path]
        GUI.pick_ports = lambda proxy, ctrl: (None, None)
        try:
            rc = GUI.main()
        finally:
            sys.argv, GUI.pick_ports = real_argv, real_pick
            GUI._HEADLESS = real_headless
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return {"rc": rc, "status": data.get("status"),
                "ctrl": data.get("ctrl_port")}

    # ------------------------------------------------------------ 各处兜底分支
