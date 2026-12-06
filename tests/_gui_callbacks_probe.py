# -*- coding: utf-8 -*-
"""GUI 回调探针（只由 tests/test_gui_callbacks.py 以子进程调用）。

为什么又是子进程
----------------
和 `_gui_layout_probe.py` 同一个原因：同一进程里先后建两个 Tk 根窗口，在本机
Python 3.10 + Tcl 8.6 上会间歇性失败，而失败会被上层当成「没有可用显示」跳过，
于是用例静默消失、覆盖率假跌。pytest 进程一行 Tk 代码都不执行，最省事。

这个探针量什么
--------------
不量像素，量**用户能看见的结果**：点了「保存组合」之后组合是不是真的进了存档、
名字为空时有没有拦下来、提示文案说的是哪一段、窗口标题从「编辑」变没变成「新建」。
断言全部留在 pytest 里；这里只把观察到的状态原样写进 JSON，避免「探针自己判自己」。

为什么每个窗口建完都要 park()
------------------------------
`open_combo_editor` 居中时会 `max(0, rx + ...)`，主窗在屏幕外（负坐标）时结果被夹到
0，编辑器就会弹在屏幕左上角。测试跑起来一串窗口乱闪既干扰用户，也可能被截图工具
抓到。建完立刻把窗口挪到屏幕外、并且不 pump 事件循环，它就永远不会真的显示出来。

用法
----
    python tests/_gui_callbacks_probe.py <输出.json>
"""
import asyncio
import json
import pathlib
import sys
import tempfile
import threading
import time
import tkinter as tk

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from support import subcov_begin, subcov_end  # noqa: E402

# 父进程在测覆盖率时，把本探针也接进同一条数据流。必须在 import weaknet_gui
# 之前启动：这里要量的正是「点按钮之后跑到的那几千行」，不接进来它们就永远是
# 0 覆盖 —— 看起来像没人测，其实是测了没记账。
_COV = subcov_begin(ROOT)

OFFSCREEN = "+-3200+-3200"


class Dialogs:
    """把 messagebox 换成记录器：断言要判「弹的是哪一句」，不是「弹过没有」。"""

    def __init__(self):
        self.calls = []

    def _rec(self, kind):
        def f(title="", message="", **_k):
            self.calls.append([kind, str(title), str(message)])
            return True
        return f

    def install(self, *modules):
        for m in modules:
            mb = getattr(m, "messagebox", None)
            if mb is None:
                continue
            mb.showinfo = self._rec("info")
            mb.showerror = self._rec("error")
            mb.showwarning = self._rec("warn")
            mb.askyesno = self._rec("askyesno")
            mb.askokcancel = self._rec("askokcancel")

    def take(self):
        out = self.calls[:]
        self.calls.clear()
        return out


def pump(root, n=8, delay=0.01):
    for _ in range(n):
        root.update()
        time.sleep(delay)


def park(*wins):
    """把窗口挪到屏幕外，并且不 pump —— 保证它一次都不会真的显示。"""
    for w in wins:
        if isinstance(w, tk.Misc):
            try:
                w.geometry(OFFSCREEN)
            except Exception:
                pass


def last_config_events(W, n=3):
    return [e["msg"] for e in list(W.G.events)[-n:] if e.get("type") == "config"]


def main():
    if len(sys.argv) < 2:
        print("用法: python tests/_gui_callbacks_probe.py <out.json>")
        return 2
    out_path = pathlib.Path(sys.argv[1])

    import weaknet as W
    import weaknet_gui as GUI
    import gui_notes  # noqa: F401  （确认模块可导入；messagebox 打桩要打到它）
    import gui_share

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="wn_cb_"))
    W._PRESET_FILES = [tmp / "weaknet_presets.json"]
    W._settings_file = lambda: tmp / "weaknet_settings.json"
    W.LOG_FILE = tmp / "weaknet.log"
    W._LOG_SINK = None
    W.G.user_presets = None
    W.G.combos = None

    dialogs = Dialogs()
    dialogs.install(GUI, gui_notes, gui_share)
    # 「另存为」的输入框是模态的：无人值守时不能等它。返回一个固定名字，
    # 断言里核对的就是这个名字有没有真的落成一支新场景。
    gui_share.simpledialog.askstring = lambda *a, **k: "另存的名字"
    GUI.App._queue_update_check = lambda self: None
    GUI.App.usb_refresh = lambda self, **k: None

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    root = tk.Tk()
    root.geometry("880x860%s" % OFFSCREEN)
    app = GUI.App(root, loop, 18998)
    pump(root)

    facts = {"dialogs": [], "steps": {}}
    steps = facts["steps"]

    def step(name):
        """跑一步并把它弹的窗、记的事件一起收进 facts。"""
        def deco(fn):
            dialogs.take()
            before = len(W.G.events)
            try:
                out = fn() or {}
            except Exception as e:                     # noqa: BLE001
                out = {"crashed": "%s: %s" % (type(e).__name__, e)}
            pump(root, 4)
            out["dialogs"] = dialogs.take()
            out["events"] = [e["msg"] for e in list(W.G.events)[before:]
                             if e.get("type") == "config"]
            steps[name] = out
            return fn
        return deco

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
    @step("editor_new")
    def _():
        app.open_combo_editor()
        park(app.combo_win)
        return {
            "is_toplevel": isinstance(app.combo_win, tk.Toplevel),
            "title": app.combo_win.title(),
            "rows": len(app._combo_rows),
            "name": app.combo_name.get(),
            "del_btn_visible": bool(app.btn_combo_del_in.winfo_manager()),
        }

    @step("save_no_name")
    def _():
        app.combo_name.set("   ")
        app.save_combo()
        return {"combos": len(W.get_combos())}

    @step("save_no_time")
    def _():
        app.combo_name.set("没时间")
        row = app._combo_rows[0]
        row["mv"].set("0")
        row["sv"].set("0")
        app.save_combo()
        return {"combos": len(W.get_combos())}

    @step("save_ok")
    def _():
        app.combo_name.set("通勤")
        row = app._combo_rows[0]
        row["mv"].set("1")
        row["sv"].set("30")
        app.save_combo()
        names = [c["name"] for c in W.get_combos()]
        return {
            "names": names,
            "editor_reset_name": app.combo_name.get(),
            "editor_reset_rows": len(app._combo_rows),
            "title": app.combo_win.title(),
            "tip": app.lab_combo_tip.cget("text"),
        }

    @step("add_rows_to_cap")
    def _():
        for _i in range(W.MAX_COMBO_STEPS + 2):
            app._combo_add_row()
        return {
            "rows": len(app._combo_rows),
            "add_state": str(app.btn_combo_add.cget("state")),
            "add_text": str(app.btn_combo_add.cget("text")),
        }

    @step("del_row")
    def _():
        app._combo_del_row(app._combo_rows[0])
        return {
            "rows": len(app._combo_rows),
            "add_state": str(app.btn_combo_add.cget("state")),
            "add_text": str(app.btn_combo_add.cget("text")),
        }

    @step("editor_existing")
    def _():
        app.open_combo_editor(good["id"])
        park(app.combo_win)
        return {
            "title": app.combo_win.title(),
            "name": app.combo_name.get(),
            "rows": len(app._combo_rows),
            "del_btn_visible": bool(app.btn_combo_del_in.winfo_manager()),
            "editing": app._combo_editing,
        }

    @step("delete_in_editor")
    def _():
        app._combo_delete_in_editor()
        return {
            "names": [c["name"] for c in W.get_combos()],
            "win": app.combo_win is None,
        }

    # ------------------------------------------------------------ 说明窗
    @step("shortcuts_twice")
    def _():
        app.show_shortcuts()
        park(getattr(app, "keys_win", None))
        first = app.keys_win
        app.show_shortcuts()                 # 第二次应当提到前台，而不是再建一个
        park(getattr(app, "keys_win", None))
        return {
            "title": first.title(),
            "same_window": app.keys_win is first,
            "labels": len(first.winfo_children()),
        }

    @step("param_note_toggle")
    def _():
        app.open_param_note("down_kbps")
        park(getattr(app, "param_win", None))
        opened = app.param_win is not None
        title = app.param_win.title() if opened else ""
        app.open_param_note("down_kbps")     # 再点同一个「！」应当收起
        return {"opened": opened, "title": title,
                "closed_by_second_click": app.param_win is None}

    @step("param_note_switch")
    def _():
        app.open_param_note("down_kbps")
        park(getattr(app, "param_win", None))
        first = app.param_win
        app.open_param_note("loss_pct")      # 换一个参数：换成新的，不叠第二个
        park(getattr(app, "param_win", None))
        return {"replaced": app.param_win is not first,
                "title": app.param_win.title() if app.param_win else ""}

    @step("param_note_unknown_key")
    def _():
        before = app.param_win
        app.open_param_note("__没有这个参数__")
        return {"unchanged": app.param_win is before}

    @step("combo_notes")
    def _():
        app.open_combo_notes()
        park(getattr(app, "combo_notes_win", None))
        w = app.combo_notes_win
        return {"title": w.title() if w else "",
                "children": len(w.winfo_children()) if w else 0}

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

    facts["window"] = [root.winfo_width(), root.winfo_height()]
    out_path.write_text(json.dumps(facts, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    subcov_end(_COV)
    root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
