# -*- coding: utf-8 -*-
"""GUI 回调探针的第 18 段：组合编辑器边界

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
    Broken, HERE, ROOT, W, app, dialogs, good, park, step, tk = (ctx.Broken, ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.dialogs, ctx.good, ctx.park, ctx.step, ctx.tk)

    # ------------------------------------------------------------ 组合编辑器边界
    @step("combo_editor_reentry_new")
    def _():
        app.open_combo_editor()                # 新建模式
        park(app.combo_win)
        win = app.combo_win
        app.combo_name.set("填了一半的组合")
        app._combo_add_row()
        rows_before = len(app._combo_rows)
        app.open_combo_editor()                # 再点一次「＋ 新建组合」
        return {"same": app.combo_win is win, "rows_before": rows_before,
                "rows_after": len(app._combo_rows),
                "name": app.combo_name.get(),
                "title": app.lab_combo_editor_title.cget("text")}

    @step("combo_editor_switch_to_edit")
    def _():
        # 前面几段把 `good` 删掉了，这里现建一支，免得测的是「组合不存在」
        c = W.upsert_combo("换看用的组合", [{"key": "4g", "seconds": 10}])[0]
        win = app.combo_win
        app.open_combo_editor(c["id"])         # 换看另一支：旧编辑器整个重建
        out = {"rebuilt": app.combo_win is not win,
               "editing": app._combo_editing == c["id"],
               "title": app.combo_win.title()}
        park(app.combo_win)
        return out

    @step("combo_editor_notes")
    def _():
        park(app.combo_win)
        app._combo_open_notes()                # 说明窗挂在编辑器下面
        win = getattr(app, "combo_notes_win", None)
        out = {"notes_open": win is not None}
        park(win)
        app.close_combo_notes()
        out["closed"] = getattr(app, "combo_notes_win", None) is None
        real = app.open_combo_notes

        def _boom(*a, **_k):
            # 只让「带 parent」那一次失败：退回去不带 parent 再试一次才是兜底的本意
            if a:
                raise RuntimeError("说明窗打不开")
            return None

        app.open_combo_notes = _boom
        try:
            app._combo_open_notes()            # 带 parent 打不开就退回无 parent
            out["fallback"] = True
        finally:
            app.open_combo_notes = real
            app.close_combo_notes()
        return out

    @step("combo_save_rejects")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        app.combo_name.set("")
        n_before = len(W.get_combos())
        app.save_combo()                       # 没名字
        out = {"no_name": len(W.get_combos()) == n_before}
        app.combo_name.set("测试组合")
        app._combo_rows[0]["cb"].set("")       # 清空选择 → current() 为 -1
        app.save_combo()
        out["no_scene"] = len(W.get_combos()) == n_before
        app._combo_rows = []                   # 一段都没有
        app.save_combo()
        out["no_steps"] = len(W.get_combos()) == n_before
        return out

    @step("combo_save_bad_numbers")
    def _():
        app.open_combo_editor()
        park(app.combo_win)

        def _names():
            return {c["name"] for c in W.get_combos()}

        def _fresh(name, minutes, seconds):
            before = _names()
            app._combo_reset_to_new()
            app.combo_name.set(name)
            row = app._combo_rows[0]
            row["mv"].set(minutes)
            row["sv"].set(seconds)
            app.save_combo()
            return _names() - before

        # 分填了非数字 → 当 0 处理，秒还有 30 秒，仍然能存
        got_min = _fresh("测试组合-分坏", "abc", "30")
        # 秒填了非数字 → 当 0 处理，分还有 1 分，仍然能存
        got_sec = _fresh("测试组合-秒坏", "1", "abc")
        # 分秒都是 0 → 这一段没有时长，必须拦下
        before = _names()
        app._combo_reset_to_new()
        app.combo_name.set("测试组合-零时长")
        app._combo_rows[0]["mv"].set("0")
        app._combo_rows[0]["sv"].set("0")
        app.save_combo()
        got_zero = _names() - before
        return {"min_bad_saved": sorted(got_min),
                "sec_bad_saved": sorted(got_sec),
                "zero_saved": sorted(got_zero)}

    @step("combo_save_placeholder_and_dirty")
    def _():
        before = {c["name"] for c in W.get_combos()}
        # 一行「暂无可用场景」的占位（cb 为 None）：保存时跳过它
        app.open_combo_editor()
        park(app.combo_win)
        app.combo_name.set("测试组合-占位")
        app._combo_rows.append({"frame": tk.Frame(app.combo_steps_box),
                                "cb": None, "keys": [],
                                "mv": tk.StringVar(value="0"),
                                "sv": tk.StringVar(value="0")})
        app.save_combo()
        placeholder = {c["name"] for c in W.get_combos()} - before
        # 旧存档带进来的嵌套组合：拒绝保存，并指明是第几段
        before = {c["name"] for c in W.get_combos()}
        app._combo_reset_to_new()
        app.combo_name.set("测试组合-嵌套")
        row = app._combo_rows[0]
        row["keys"] = [W.COMBO_KEY_PREFIX + good["id"]]
        row["cb"].config(values=["另一个组合"])
        row["cb"].current(0)
        row["mv"].set("0")
        row["sv"].set("30")
        app.save_combo()
        nested = {c["name"] for c in W.get_combos()} - before
        # 旧存档带进来的空 key：save_combo 拦不住（它不是组合前缀），
        # 但 upsert_combo 归一化后一段不剩 —— 不能存一个 0 段的空壳
        before = {c["name"] for c in W.get_combos()}
        app._combo_reset_to_new()
        app.combo_name.set("测试组合-空壳")
        row = app._combo_rows[0]
        row["keys"] = [""]
        row["cb"].config(values=["（空）"])
        row["cb"].current(0)
        row["mv"].set("1")
        row["sv"].set("0")
        app.save_combo()
        empty = {c["name"] for c in W.get_combos()} - before
        return {"placeholder_saved": sorted(placeholder),
                "nested_saved": sorted(nested),
                "empty_saved": sorted(empty)}

    @step("combo_save_then_reset")
    def _():
        app._combo_reset_to_new()
        app.combo_name.set("保存后接着排")
        app.combo_rows_reset = True
        app.save_combo()                       # 存完切成「新建」，可以接着排下一支
        out = {"name": app.combo_name.get(),
               "loop": app.combo_loop.get(),
               "editing": app._combo_editing,
               "title": app.combo_win.title(),
               "lab": app.lab_combo_editor_title.cget("text"),
               "del_btn": bool(app.btn_combo_del_in.winfo_manager()),
               "tip": app.lab_combo_tip.cget("text")}
        return out

    @step("combo_reset_to_new_defensive")
    def _():
        real = {}
        for name in ("combo_name", "combo_win", "lab_combo_editor_title",
                     "btn_combo_del_in", "lab_combo_tip"):
            real[name] = getattr(app, name, None)
        bad_row = {"frame": Broken(), "cb": None, "keys": [],
                   "mv": tk.StringVar(), "sv": tk.StringVar()}
        app._combo_rows.append(bad_row)
        for name in ("combo_name", "combo_win", "lab_combo_editor_title",
                     "btn_combo_del_in", "lab_combo_tip"):
            setattr(app, name, Broken())
        try:
            app._combo_reset_to_new("兜底")    # 控件全坏了也不能抛
            ok = True
        finally:
            for name, val in real.items():
                setattr(app, name, val)
            app._combo_rows = [r for r in app._combo_rows if r is not bad_row]
            app._combo_add_row({"key": "5g", "minutes": 0, "seconds": 30})
        return {"ok": ok}

    @step("combo_entry_points_ignore_plain_scene")
    def _():
        W.G.preset_key = "4g"
        app.edit_combo()                       # 当前选中的不是组合：什么都不做
        app.del_combo()
        return {"preset_key": W.G.preset_key}

    @step("combo_delete_from_main")
    def _():
        c = W.upsert_combo("主界面待删", [{"key": "4g", "seconds": 10}])[0]
        W.G.preset_key = W.COMBO_KEY_PREFIX + c["id"]
        dialogs.answer = False
        app.del_combo()
        cancelled = W.find_combo(c["id"]) is not None
        dialogs.answer = True
        app.del_combo()
        return {"cancelled": cancelled, "gone": W.find_combo(c["id"]) is None}

    @step("combo_delete_missing")
    def _():
        n = len(W.get_combos())
        ok = app.delete_combo_by_id("不存在的组合")
        return {"ok": ok, "combos": len(W.get_combos()), "before": n}

    @step("combo_delete_with_share_open")
    def _():
        c = W.upsert_combo("共享窗待删", [{"key": "4g", "seconds": 10}])[0]
        app.open_share()
        park(app.share_win)
        ok = app.delete_combo_by_id(c["id"], ask=False)
        out = {"ok": ok, "gone": W.find_combo(c["id"]) is None,
               "share_open": app.share_win is not None}
        app.close_share()
        return out

    @step("combo_editor_close")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        app.close_combo_editor()
        return {"win": app.combo_win, "editing": app._combo_editing,
                "rows": len(app._combo_rows)}

    # ------------------------------------------------------------ 局域网 / 系统代理
