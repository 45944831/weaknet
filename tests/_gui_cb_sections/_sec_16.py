# -*- coding: utf-8 -*-
"""GUI 回调探针的第 17 段：自定义场景增删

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
    HERE, ROOT, W, app, dialogs, step = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.dialogs, ctx.step)

    # ------------------------------------------------------------ 自定义场景增删
    @step("save_mine_rejects_empty_name")
    def _():
        app.mine_name.set("   ")               # 全是空格 = 没填
        n_before = len(W.get_user_presets())
        app.save_mine()
        return {"count": len(W.get_user_presets()), "before": n_before}

    @step("save_mine_ok")
    def _():
        app.mine_name.set("自动化场景")
        app.save_mine()
        return {"names": [it["name"] for it in W.get_user_presets()],
                "name_cleared": app.mine_name.get() == "",
                "preset_key": W.G.preset_key}

    @step("sync_mine_del_without_button")
    def _():
        real = app.btn_mine_del
        del app.btn_mine_del
        try:
            app._sync_mine_del()               # 按钮还没建出来：直接返回
            ok = True
        finally:
            app.btn_mine_del = real
        return {"ok": ok}

    @step("sync_mine_del_selected")
    def _():
        item = W.upsert_user_preset("待删除场景",
                                    W.default_profile("待删除场景"))[0]
        app.reload_mine()
        W.G.preset_key = "u:" + item["id"]
        app._sync_mine_del()
        return {"btn": app.btn_mine_del.cget("text"),
                "packed": bool(app.btn_mine_del.winfo_manager()),
                "lab": app.lab_mine.cget("text")}

    @step("del_mine_not_custom")
    def _():
        W.G.preset_key = "4g"
        app.del_mine()                         # 选中的是内置场景：按钮本该是收起的
        return {"count": len(W.get_user_presets())}

    @step("del_mine_missing")
    def _():
        W.G.preset_key = "u:不存在的id"
        app.del_mine()                         # 场景已在别处被删：只刷新，不弹窗
        return {"count": len(W.get_user_presets())}

    @step("del_mine_cancel")
    def _():
        item = W.get_user_presets()[0]
        W.G.preset_key = "u:" + item["id"]
        dialogs.answer = False
        app.del_mine()
        dialogs.answer = True
        return {"count": len(W.get_user_presets()), "name": item["name"]}

    @step("del_mine_ok")
    def _():
        item = W.get_user_presets()[0]
        W.G.preset_key = "u:" + item["id"]
        app.del_mine()
        return {"count": len(W.get_user_presets()),
                "preset_key": W.G.preset_key,
                "profile": W.G.profile.get("name")}

    @step("apply_missing_user_scene")
    def _():
        app.apply_preset("u:不存在的id")
        return {"preset_key": W.G.preset_key}

    @step("apply_combo_with_dead_step")
    def _():
        item = W.upsert_user_preset("临时场景",
                                    W.default_profile("临时场景"))[0]
        c = W.upsert_combo("半失效组合",
                           [{"key": "4g", "seconds": 10},
                            {"key": "u:" + item["id"], "seconds": 10}])[0]
        W.delete_user_preset(item["id"])       # 场景没了，组合里那一段就成空段
        app.apply_preset(W.COMBO_KEY_PREFIX + c["id"])
        out = {"steps": len(c["steps"]),
               "playable": len(W.combo_playable_steps(c)),
               "combo_id": W.G.combo_id}
        W.delete_combo(c["id"])
        app.reload_combo()
        return out

    # ------------------------------------------------------------ 组合编辑器边界
