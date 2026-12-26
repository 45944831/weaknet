# -*- coding: utf-8 -*-
"""GUI 回调探针的第 4 段：环境共享面板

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
    HERE, ROOT, W, app, park, step, tk = (ctx.HERE, ctx.ROOT, ctx.W, ctx.app, ctx.park, ctx.step, ctx.tk)

    # ------------------------------------------------------------ 环境共享面板
    # 这一整块（gui_share.py 256 行）此前一条用例都没执行过：只在用户点「环境共享」
    # 时才跑到。下面按用户真实操作顺序走一遍，全程不连外网、不连真实对端。
    @step("share_open")
    def _():
        app.open_share()
        park(getattr(app, "share_win", None))
        w = app.share_win
        return {
            "is_toplevel": isinstance(w, tk.Toplevel),
            "title": w.title() if w else "",
            "lists": [n for n in ("share_peers", "share_mine", "share_combo",
                                  "share_inbox") if hasattr(app, n)],
        }

    @step("share_reopen")
    def _():
        first = app.share_win
        app.open_share()                      # 再点一次应当提到前台，不重复建
        park(getattr(app, "share_win", None))
        return {"same_window": app.share_win is first}

    @step("share_peers")
    def _():
        now = time.time()
        W.G.peers["peer-1"] = {"id": "peer-1", "name": "书房的台式机",
                               "ip": "127.0.0.1", "port": 1,
                               "platform": "Windows", "at": now}
        # 超过 TTL 的必须从列表里消失：留着只会让人对着已关机的机器点推送
        W.G.peers["peer-stale"] = {"id": "peer-stale", "name": "早就关机的机器",
                                   "ip": "127.0.0.1", "port": 1,
                                   "at": now - W.PEER_TTL - 5}
        app.reload_share()
        n = app.share_peers.size()
        return {"count": n, "names": [app.share_peers.get(i) for i in range(n)]}

    @step("share_name")
    def _():
        app.share_name.set("我的笔记本")
        app.save_share_name()
        return {"user_name": W.G.user_name, "field": app.share_name.get()}

    @step("share_pin")
    def _():
        app.share_pin.set("12")               # 不足 4 位：要拦下来
        app.save_share_pin()
        bad = app.lab_share_tip.cget("text")
        app.share_pin.set("1234")
        app.save_share_pin()
        good = app.lab_share_tip.cget("text")
        return {"bad_tip": bad, "good_tip": good, "pin": app.share_pin.get()}

    @step("share_legacy")
    def _():
        app.share_legacy.set(True)
        app.toggle_share_legacy()
        on = app.lab_share_tip.cget("text")
        app.share_legacy.set(False)
        app.toggle_share_legacy()
        return {"on_tip": on, "off_tip": app.lab_share_tip.cget("text"),
                "allow": W.G.allow_legacy}

    @step("share_sync_buttons")
    def _():
        app.share_peers.selection_clear(0, "end")
        app.share_mine.selection_clear(0, "end")
        app._share_sync_btns()
        off = str(app.btn_push.cget("state"))
        app.share_peers.selection_set(0)
        app.share_mine.selection_set(0)
        app._share_sync_btns()
        return {"without_selection": off,
                "with_selection": str(app.btn_push.cget("state")),
                "inbox_buttons": str(app.btn_in_keep.cget("state"))}

    @step("share_push_unreachable")
    def _():
        app.share_peers.selection_clear(0, "end")
        app.share_mine.selection_clear(0, "end")
        app.share_peers.selection_set(0)
        app.share_mine.selection_set(0)
        app.push_share()                      # 对端端口是 1，连不上
        return {"tip": app.lab_share_tip.cget("text"),
                "btn_text": str(app.btn_push.cget("text"))}

    @step("share_push_ok")
    def _():
        # 真的连一台对端要起服务、等广播，太重；这里只验「拿到成功结果之后
        # 那句话怎么说」。对方同时存在同名内容、且收不下一部分，是最难说清的
        # 一种组合 —— 三种情况都得出现在同一句提示里。
        real_push = W.push_to_peer

        async def fake_push(peer, ids, cids, include_rules=False):
            # 必须是协程：`push_share` 把它交给 `_run` 丢进事件循环，
            # 直接返回 dict 会得到「A coroutine object is required」
            return {"ok": True, "to": peer.get("name"), "pending": True,
                    "dropped": [{"name": "塞不下的那支"}]}

        W.push_to_peer = fake_push
        try:
            app.share_peers.selection_clear(0, "end")
            app.share_mine.selection_clear(0, "end")
            app.share_combo.selection_clear(0, "end")
            app.share_peers.selection_set(0)
            app.share_mine.selection_set(0)
            app.share_combo.selection_set(0)
            app.push_share()
        finally:
            W.push_to_peer = real_push
        return {"tip": app.lab_share_tip.cget("text"),
                "btn_text": str(app.btn_push.cget("text")),
                "btn_state": str(app.btn_push.cget("state"))}

    @step("share_pin_refresh")
    def _():
        before = W.G.share_pin
        app.refresh_share_pin()               # 换一个新 PIN
        return {"changed": W.G.share_pin != before,
                "field": app.share_pin.get(),
                "tip": app.lab_share_tip.cget("text")}

    def _collide(name, local_down=100, pushed_down=777):
        """造一条「和本地同名」的推送：本机先有这个名字，邻居再推一个同名的过来。

        每一步用不同的名字：`upsert_user_preset` 撞名会自动加「(2)」，共用名字
        会让后一步选中的是前一步留下的条子，断言看着过其实测的是别的对象。
        """
        W.upsert_user_preset(name, {"down_kbps": local_down})
        W.receive_share({"from": "邻居的电脑", "from_id": "p2",
                         "items": [{"name": name,
                                    "profile": {"down_kbps": pushed_down}}]})
        app.reload_share()
        app.share_inbox.selection_clear(0, "end")
        app.share_inbox.selection_set(0)

    def _local_down(name):
        hit = [p for p in W.get_user_presets() if p["name"] == name]
        return hit[0]["profile"]["down_kbps"] if hit else None

    # 收件箱的 Listbox 空着时会插一行「（收件箱为空…）」占位，`size()` 恒 >= 1，
    # 所以计数一律看 `share_inbox_list`（真实条目），不看控件行数。
    @step("share_inbox_keep")
    def _():
        _collide("撞名-保留")
        before = len(app.share_inbox_list)
        app.resolve_share("keep")
        return {"inbox_before": before, "inbox_after": len(app.share_inbox_list),
                "local_down": _local_down("撞名-保留"),
                "tip": app.lab_share_tip.cget("text")}

    @step("share_inbox_overwrite")
    def _():
        _collide("撞名-覆盖")
        app.resolve_share("overwrite")
        return {"local_down": _local_down("撞名-覆盖"),
                "inbox_after": len(app.share_inbox_list),
                "tip": app.lab_share_tip.cget("text")}

    @step("share_inbox_rename")
    def _():
        _collide("撞名-另存")
        app.resolve_share("rename")           # askstring 已打桩成「另存的名字」
        names = [p["name"] for p in W.get_user_presets()]
        return {"names": names, "inbox_after": len(app.share_inbox_list),
                "local_down": _local_down("撞名-另存"),
                "tip": app.lab_share_tip.cget("text")}

    @step("share_inbox_nothing_selected")
    def _():
        app.share_inbox.selection_clear(0, "end")
        tip = app.lab_share_tip.cget("text")
        app.resolve_share("keep")             # 没选中：什么都不该发生
        return {"unchanged": app.lab_share_tip.cget("text") == tip}

    @step("share_close")
    def _():
        r = app.close_share()
        return {"returned": r, "win": getattr(app, "share_win", None) is None}

    # ------------------------------------------------------------ USB 手机弱网
