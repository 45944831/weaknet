# -*- coding: utf-8 -*-
"""GUI 回调探针的第 22 段：各处兜底分支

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
    GUI, HERE, OFFSCREEN, ROOT, W, _real_queue_update, app, facts, park, pump, root, step, tk, tmp = (ctx.GUI, ctx.HERE, ctx.OFFSCREEN, ctx.ROOT, ctx.W, ctx._real_queue_update, ctx.app, ctx.facts, ctx.park, ctx.pump, ctx.root, ctx.step, ctx.tk, ctx.tmp)

    # ------------------------------------------------------------ 各处兜底分支
    # 剩下的这些只在「控件已经没了 / 存档被别处改了」时走到。它们不改变正常行为，
    # 但少了它们，一次意外就会变成用户看得见的异常弹窗或者关不掉的窗口。
    @step("announce_survives_io_failure")
    def _():
        import builtins
        real_print = builtins.print

        def _boom(*a, **k):
            raise OSError("stdout 关了")

        builtins.print = _boom
        try:
            GUI._announce("READY", {"a": 1}, None)   # --windowed 没有控制台
            print_ok = True
        finally:
            builtins.print = real_print
        # 写文件失败（目录不存在）也不能抛：文件通道是打包后唯一可靠的那条
        GUI._announce("READY", {"a": 1}, str(tmp / "no_such_dir" / "x.json"))
        return {"print_ok": print_ok, "file_ok": True}

    @step("tone_none_keeps_color")
    def _():
        return {"none": app._tone(None), "accent": app._tone("accent")}

    @step("build_stats_is_noop")
    def _():
        app._build_stats()                     # 实时状态已并入顶栏，这里只是保留入口
        return {"ok": True}

    @step("switch_tab_edges")
    def _():
        real_pages = app.tab_pages
        app.tab_pages = None
        try:
            app.switch_tab("scene")            # 标签页还没建出来：直接返回
            no_pages = True
        finally:
            app.tab_pages = real_pages
        app.switch_tab("scene", manual=True)   # 用户自己点的：记住这一页
        return {"no_pages": no_pages, "tab": app.cur_tab,
                "last": app._last_tab_key}

    @step("left_resize_errors")
    def _():
        canvas = app.left_canvas
        real_cfg, real_item = canvas.configure, canvas.itemconfigure

        def _boom(*a, **k):
            raise tk.TclError("画布没了")

        canvas.configure = _boom
        try:
            app._left_inner_resize()           # 内容尺寸变了但画布没了
            inner_ok = True
        finally:
            canvas.configure = real_cfg
        canvas.itemconfigure = _boom
        try:
            app._left_canvas_resize(type("E", (), {"width": 100})())
            canvas_ok = True
        finally:
            canvas.itemconfigure = real_item
        return {"inner": inner_ok, "canvas": canvas_ok}

    @step("left_wheel_unmapped_error")
    def _():
        canvas = app.left_canvas
        real = canvas.winfo_ismapped

        def _boom():
            raise tk.TclError("画布没了")

        canvas.winfo_ismapped = _boom
        try:
            app._left_wheel(type("E", (), {"widget": app.mine_grid,
                                           "delta": -120})())
            ok = True
        finally:
            canvas.winfo_ismapped = real
        return {"ok": ok}

    @step("left_ensure_visible_edges")
    def _():
        canvas = app.left_canvas
        # 内容装得下时不该动视图。低分辨率 runner 会把主窗高度夹到约 678px，
        # 靠 geometry("880x1600") 制造「装得下」在 CI 上不成立；直接让视口
        # 高度大于内容高度，测的仍是「total <= view_h 就早退」这一段逻辑。
        real_h = canvas.winfo_height
        try:
            canvas.winfo_height = lambda: app.col_left.winfo_height() + 100
            canvas.yview_moveto(0.0)
            before = canvas.yview()[0]
            app._left_ensure_visible(app.mine_grid)
            pump(root, 1)
            fits = canvas.yview()[0] == before
        finally:
            canvas.winfo_height = real_h
        # 画布自己出错时不能把调用方带崩（点开折叠卡片就会走到这儿）
        root.geometry("880x320%s" % OFFSCREEN)
        pump(root, 3)
        real = canvas.update_idletasks

        def _boom():
            raise tk.TclError("画布没了")

        canvas.update_idletasks = _boom
        try:
            app._left_ensure_visible(app.mine_grid)
            broken = True
        finally:
            canvas.update_idletasks = real
        return {"fits": fits, "broken": broken}

    @step("shortcut_window_geometry_error")
    def _():
        real = app.root.winfo_rootx

        def _boom():
            raise tk.TclError("主窗没了")

        app.root.winfo_rootx = _boom
        try:
            app.show_shortcuts()               # 算不出居中位置也要把窗开出来
            ok = isinstance(app.keys_win, tk.Toplevel)
        finally:
            app.root.winfo_rootx = real
        park(app.keys_win)
        app.close_shortcuts()
        return {"ok": ok}

    @step("fold_card_variants")
    def _():
        """默认展开的卡片 + on_toggle 抛异常：两者都不能让折叠条失灵。"""
        def _boom():
            raise RuntimeError("on_toggle 炸了")

        inner = app._card_fold(app.col_left, "临时折叠卡片", collapsed=False,
                               on_toggle=_boom)
        card = app.root.nametowidget(inner.winfo_parent())
        outer = app.root.nametowidget(card.winfo_parent())
        out = {"expanded": bool(inner.winfo_manager())}
        app._last_fold_toggle()                # on_toggle 抛异常也要能收起
        out["collapsed"] = not inner.winfo_manager()
        app._last_fold_toggle()                # 再展开：toggle 本身没被异常打断
        out["reexpanded"] = bool(inner.winfo_manager())
        outer.destroy()
        return out

    @step("focus_mine_name_edges")
    def _():
        real = app.mine_name_ent
        del app.mine_name_ent
        try:
            app._focus_mine_name()             # 输入框还没建出来：直接返回
            missing = True
        finally:
            app.mine_name_ent = real
        real_ensure = app._left_ensure_visible

        def _boom(*_a, **_k):
            raise RuntimeError("滚不动")

        app._left_ensure_visible = _boom
        try:
            app._focus_mine_name()             # 滚不动也不能抛
            broken = True
        finally:
            app._left_ensure_visible = real_ensure
        return {"missing": missing, "broken": broken}

    @step("sync_combo_bar_without_bar")
    def _():
        real = app.combo_edit_bar
        del app.combo_edit_bar
        try:
            app._sync_combo_bar()              # 按钮行还没建出来：直接返回
            ok = True
        finally:
            app.combo_edit_bar = real
        return {"ok": ok}

    @step("sync_run_btn_without_button")
    def _():
        real = app.btn_run
        del app.btn_run
        try:
            app._sync_run_btn()                # 按钮还没建出来：直接返回
            ok = True
        finally:
            app.btn_run = real
        return {"ok": ok}

    @step("run_survives_dialog_failure")
    def _():
        real = GUI.messagebox.showerror

        def _boom(*a, **k):
            raise RuntimeError("弹窗都弹不出来")

        GUI.messagebox.showerror = _boom
        try:
            async def boom():
                raise ValueError("引擎拒绝了这次操作")

            out = app._run(boom())             # 连弹窗都失败也不能再抛
            ok = out is None
        finally:
            GUI.messagebox.showerror = real
        return {"ok": ok}

    @step("refresh_header_defensive")
    def _():
        real = W.sysproxy_owned

        def _boom():
            raise OSError("注册表读不出来")

        W.sysproxy_owned = _boom
        try:
            app.refresh_header()               # 读不到接管状态就按「没接管」显示
            ok = True
        finally:
            W.sysproxy_owned = real
        return {"ok": ok, "text": app.btn_sys.cget("text")}

    @step("refresh_notes_error")
    def _():
        app.open_preset_notes()
        park(app.notes_win)
        real = app._fill_preset_notes

        def _boom():
            raise RuntimeError("说明画不出来")

        app._fill_preset_notes = _boom
        app._notes_key = "别的场景"
        try:
            app.refresh()                      # 说明窗画不出来不能拖垮整轮刷新
            ok = True
        finally:
            app._fill_preset_notes = real
            app.close_preset_notes()
        return {"ok": ok}

    @step("combo_edit_from_main")
    def _():
        c = W.upsert_combo("主界面编辑", [{"key": "4g", "seconds": 10}])[0]
        W.G.preset_key = W.COMBO_KEY_PREFIX + c["id"]
        app.edit_combo()
        out = {"opened": app.combo_win is not None,
               "editing": app._combo_editing == c["id"],
               "title": app.combo_win.title() if app.combo_win else None}
        park(app.combo_win)
        app.close_combo_editor()
        W.delete_combo(c["id"])
        app.reload_combo()
        return out

    @step("combo_editor_reopen_same_combo_keeps_form")
    def _():
        c = W.upsert_combo("重复打开", [{"key": "4g", "seconds": 10}])[0]
        app.open_combo_editor(c["id"])
        park(app.combo_win)
        win = app.combo_win
        app.combo_name.set("改了一半")
        app.open_combo_editor(c["id"])         # 同一支：只提前台，不清表单
        out = {"same": app.combo_win is win,
               "name": app.combo_name.get()}
        app.close_combo_editor()
        W.delete_combo(c["id"])
        app.reload_combo()
        return out

    @step("combo_editor_reset_failure_still_raises_window")
    def _():
        app.open_combo_editor()                # 新建模式
        park(app.combo_win)
        real = app._combo_reset_to_new

        def _boom(*_a, **_k):
            raise RuntimeError("清不干净")

        app._combo_reset_to_new = _boom
        try:
            app.open_combo_editor()            # 清不干净也要把窗提到前台
            ok = app.combo_win is not None
        finally:
            app._combo_reset_to_new = real
        app.close_combo_editor()
        return {"ok": ok}

    @step("combo_editor_geometry_errors")
    def _():
        real_transient = tk.Toplevel.transient
        real_update = app.root.update_idletasks

        def _boom_t(*a, **k):
            raise tk.TclError("挂不上父窗")

        def _boom_u(*a, **k):
            raise tk.TclError("主窗没了")

        tk.Toplevel.transient = _boom_t
        app.root.update_idletasks = _boom_u
        try:
            app.open_combo_editor()            # 挂不上父窗、算不出居中位置：照样要开
            ok = isinstance(app.combo_win, tk.Toplevel)
        finally:
            tk.Toplevel.transient = real_transient
            app.root.update_idletasks = real_update
        park(app.combo_win)
        app.close_combo_editor()
        return {"ok": ok}

    @step("combo_editor_with_nested_steps")
    def _():
        # 旧存档里可能带着嵌套组合的段（加载时会被清掉，这里直接塞进内存缓存模拟）
        raw = {"id": "dirty01", "name": "带嵌套的组合", "loop": False,
               "steps": [{"key": "4g", "minutes": 0, "seconds": 10},
                         {"key": W.COMBO_KEY_PREFIX + "zzz",
                          "minutes": 0, "seconds": 10}]}
        combos = W.get_combos()
        combos.append(raw)
        try:
            app.open_combo_editor("dirty01")
            park(app.combo_win)
            pump(root, 12)                     # after(80) 的提示要真的跑到
            out = {"rows": len(app._combo_rows),
                   "title": app.combo_win.title()}
            app.close_combo_editor()
        finally:
            combos.remove(raw)
            app.reload_combo()
        return out

    @step("combo_row_without_scenes")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        real = app._scene_options
        app._scene_options = lambda: ([], [])
        try:
            app._combo_add_row()               # 一支场景都没有：给一行占位提示
            row = app._combo_rows[-1]
            texts = [w.cget("text") for w in row["frame"].winfo_children()
                     if isinstance(w, tk.Label)]
            out = {"cb": row["cb"], "texts": texts,
                   "add_btn": app.btn_combo_add.cget("state")}
        finally:
            app._scene_options = real
        app.close_combo_editor()
        return out

    @step("combo_del_row_edges")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        app._combo_add_row()
        row = app._combo_rows[-1]
        row["frame"].destroy()                 # 已经被别处销毁了
        app._combo_del_row(row)                # 不能再抛
        gone = row not in app._combo_rows
        app._combo_del_row(row)                # 再删一次：已经不在列表里
        out = {"gone": gone, "rows": len(app._combo_rows)}
        app.close_combo_editor()
        return out

    @step("combo_delete_in_editor_without_target")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        app._combo_editing = None
        app._combo_delete_in_editor()          # 新建模式：没有可删的
        out = {"win": app.combo_win is not None}
        app.close_combo_editor()
        return out

    @step("combo_editor_close_notes_error")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        real = app.close_combo_notes

        def _boom():
            raise RuntimeError("说明窗关不掉")

        app.close_combo_notes = _boom
        try:
            app.close_combo_editor()           # 说明窗关不掉也要把编辑器关掉
            ok = app.combo_win is None
        finally:
            app.close_combo_notes = real
        return {"ok": ok}

    @step("update_check_and_pump")
    def _():
        """查一次新版本 → 结果经队列回到主线程 → 落到版本号标签上。"""
        real_check = GUI.UC.check
        GUI.UC.check = lambda ver, **k: {"has_new": True, "latest": "9.9.9",
                                     "page": "https://example.invalid/new"}
        try:
            app._update_done = False
            _real_queue_update(app)            # 后台线程去查
            for _ in range(100):               # 等结果进队列再 pump 到标签
                app._update_pump()
                if app._update_state:
                    break
                time.sleep(0.02)
            out = {"state": app._update_state,
                   "label": app.lab_version.cget("text"),
                   "fg": str(app.lab_version.cget("fg"))}
        finally:
            GUI.UC.check = real_check
        _real_queue_update(app)                # 已经查过：再调也不重查
        out["done"] = app._update_done
        return out

    @step("version_click_opens_page")
    def _():
        real_open = GUI.webbrowser.open
        opened = []

        def _ok(url):
            opened.append(url)
            return True

        try:
            GUI.webbrowser.open = _ok
            app._update_state = {"has_new": True,
                                 "page": "https://example.invalid/new"}
            app._on_version_click()            # 有新版本：跳那一页
            app._update_state = {"has_new": False}
            app._on_version_click()            # 没新版本：跳最新发布页
            out = {"opened": list(opened)}
            # 浏览器起不来时至少把链接摆出来，否则 EXE 下点了毫无反应
            GUI.webbrowser.open = lambda url: False
            app._on_version_click()
        finally:
            GUI.webbrowser.open = real_open
            app._update_state = None
        return out

    root.geometry("880x860%s" % OFFSCREEN)
    pump(root, 3)
    facts["window"] = [root.winfo_width(), root.winfo_height()]

    # ------------------------------------------------------------ 关窗
