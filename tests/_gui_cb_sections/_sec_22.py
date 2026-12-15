# -*- coding: utf-8 -*-
"""GUI 回调探针的第 23 段：关窗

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
    GUI, HERE, ROOT, UP, W, app, facts, out_path, root, tk = (ctx.GUI, ctx.HERE, ctx.ROOT, ctx.UP, ctx.W, ctx.app, ctx.facts, ctx.out_path, ctx.root, ctx.tk)

    # ------------------------------------------------------------ 关窗
    # 必须放在最后：`on_close` 会销毁窗口、停掉事件循环，跑完这一探针就没法
    # 再观察任何东西了。也正因为如此，它才值得单独验 —— 关窗时漏掉任何一项
    # 清理（手机代理、系统代理、定时刷新），用户都要在关掉程序之后才发现。
    close = {}
    real_owned, real_set = W.sysproxy_owned, W.set_sysproxy
    real_by_proc = W.sysproxy_owned_by_this_process
    # 关窗判据是「本进程拥有接管」：G.sysproxy_on 或记录 PID 属于本进程
    W.sysproxy_owned_by_this_process = lambda: True   # 假装本实例接管了系统代理
    W.set_sysproxy = lambda on: close.__setitem__("sysproxy_released", not on) or True
    try:
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app._usb_run = lambda fn, done: done(fn())
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "ok": True, "state": "restored", "msg": ""}
        app.on_close()
        close["usb_on"] = app.usb_on
        close["closing"] = app._closing
        # 再关一次：窗口已销毁，重入必须在碰任何控件之前就返回
        app.on_close()
        close["second_call_ok"] = True
        try:
            close["window_alive"] = bool(root.winfo_exists())
        except Exception:
            close["window_alive"] = False
    except Exception as e:                     # noqa: BLE001
        close["crashed"] = "%s: %s" % (type(e).__name__, e)
    finally:
        W.sysproxy_owned, W.set_sysproxy = real_owned, real_set
        W.sysproxy_owned_by_this_process = real_by_proc
    close["events"] = [e["msg"] for e in list(W.G.events)[-6:]
                       if e.get("type") == "config"]
    facts["close"] = close

    # 退出路径上的兜底：任何一个清理环节自己出错，都不能把「关窗」卡住。
    # 真 App 只能关一次，而这几条分支只有在手机还原、注册表、定时器、事件循环
    # 分别出问题时才走到 —— 用一个只带必要属性的假 self 走一遍最省事，也最确定。
    defensive = {}
    fake = type("FakeApp", (), {})()
    fake._closing = False
    ran = []
    for _name in ("close_share", "close_preset_notes", "close_param_note",
                  "close_combo_editor", "close_shortcuts"):
        setattr(fake, _name, (lambda n: lambda: ran.append(n))(_name))
    fake.usb_busy = True

    def _pump_usb():
        fake.usb_busy = False                  # 第一次就把在途操作落地
        raise RuntimeError("adb 已经断了")       # 收尾那一次失败

    fake._usb_pump = _pump_usb
    fake.usb_on = True

    def _restore(_reason):
        raise RuntimeError("手机已经拔了")

    fake._usb_restore_on_close = _restore
    fake._after_id = "after#1"

    class _Root:
        def after_cancel(self, _aid):
            raise tk.TclError("定时器已经没了")

        def destroy(self):
            defensive["destroyed"] = True

    fake.root = _Root()

    class _Loop:
        def call_soon_threadsafe(self, _fn):
            raise RuntimeError("事件循环已经停了")

    fake.loop = _Loop()

    real_owned2, real_flush = W.sysproxy_owned_by_this_process, W.flush_logs

    def _owned_boom():
        raise OSError("注册表读不出来")

    def _flush_boom():
        raise OSError("日志盘满了")

    W.sysproxy_owned_by_this_process = _owned_boom
    W.flush_logs = _flush_boom
    try:
        GUI.App.on_close(fake)
        defensive["closing"] = fake._closing
        defensive["phases"] = ran
    except Exception as e:                     # noqa: BLE001
        defensive["crashed"] = "%s: %s" % (type(e).__name__, e)
    finally:
        W.sysproxy_owned_by_this_process, W.flush_logs = real_owned2, real_flush
    facts["close_defensive"] = defensive
