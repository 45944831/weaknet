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
import os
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
        self.answer = True          # askyesno 的返回值；用例可以临时改成 False
        self.answer3 = True         # askyesnocancel（三态）的返回值，None = 取消

    def _rec(self, kind):
        def f(title="", message="", **_k):
            self.calls.append([kind, str(title), str(message)])
            if kind == "askyesnocancel":
                return self.answer3
            return self.answer if kind == "askyesno" else True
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
            mb.askyesnocancel = self._rec("askyesnocancel")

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
    # 启动后的两件后台事（adb 刷新 / 查更新）不进测量；USB 面板要自己驱动，
    # 所以只关掉查更新，`usb_refresh` 保持真实实现。
    GUI.App._queue_update_check = lambda self: None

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

    @step("share_push_ok")
    def _():
        # 真的连一台对端要起服务、等广播，太重；这里只验「拿到成功结果之后
        # 那句话怎么说」。对方同时存在同名内容、且收不下一部分，是最难说清的
        # 一种组合 —— 三种情况都得出现在同一句提示里。
        real_push = W.push_to_peer

        async def fake_push(peer, ids, cids):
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
    # 这一块（gui_usb.py 327 行）此前只有 21% 覆盖：它几乎全是「把 adb 的结果渲染
    # 成界面状态」，只要能把结果喂进去就能验。真机由 test_device_usb.py 兜底，
    # 这里管的是「拿到各种结果之后，用户看到什么」。
    import gui_usb
    import usb_phone as UP

    ADB = str(ROOT / "adb_fake.exe")
    app.usb_adb = ADB
    # 默认不让后台真的去调 adb（假路径会抛 AdbError）；需要同步取结果的步骤
    # 自己临时换成 `lambda fn, done: done(fn())`。
    app._usb_run = lambda fn, done: None
    # 接管记录必须落到临时目录：`stale_serials()` 会读 ~/.weaknet，
    # 读到本机真实记录会让「有没有残留」的断言随机器而变
    UP._state_file = lambda: str(tmp / "usb_takeover.json")

    def _usb_state():
        return app.usb_state.cget("text")

    _real_find_adb = UP.find_adb

    def _without_adb(fn):
        """临时让「找 adb」失败，跑完立刻还原。

        不能写成 `app._usb_load_adb = lambda: None` —— 那是在实例上留一个属性，
        会把这个方法遮蔽到探针结束，后面的 `usb_stale_hint` 就测不到「读到用户
        选过的路径」这条分支了（本探针最早一版正是这么踩的）。
        """
        UP.find_adb = lambda saved=None: None
        try:
            fn()
        finally:
            UP.find_adb = _real_find_adb

    @step("usb_refresh_no_adb")
    def _():
        app.usb_adb = None
        _without_adb(app.usb_refresh)
        return {"state": _usb_state()}

    @step("usb_refresh_error")
    def _():
        app.usb_adb = ADB
        app.usb_refresh(quiet=False)
        # usb_refresh 会把 list_devices 丢给 _usb_run，同步桩会立刻回调；
        # 这里直接喂一个失败结果，省掉真调 adb
        app._usb_on_devices({"msg": "adb server is out of date.  killing..."})
        return {"state": _usb_state()}

    @step("usb_pick_adb_missing")
    def _():
        gui_usb.filedialog.askopenfilename = lambda **k: str(tmp / "没有这个.exe")
        app.usb_pick_adb()
        return {"adb": app.usb_adb}

    @step("usb_pick_adb_ok")
    def _():
        real = tmp / "adb.exe"
        real.write_text("", encoding="utf-8")
        gui_usb.filedialog.askopenfilename = lambda **k: str(real)
        app.usb_pick_adb()
        return {"adb": app.usb_adb,
                "saved": (W.load_settings() or {}).get("adb_path"),
                "label": app.usb_adb_lab.cget("text")}

    @step("usb_devices_one")
    def _():
        app._usb_on_devices({"devices": [
            {"serial": "AAA", "model": "Redmi", "product": "p", "state": "device"},
            {"serial": "BBB", "model": "", "product": "p", "state": "device"}],
            "blocked": []})
        return {"values": list(app.usb_combo.cget("values")),
                "serial": app.usb_serial,
                "index": app.usb_combo.current(),
                "state": _usb_state()}

    @step("usb_devices_keep_selection")
    def _():
        app.usb_serial = "BBB"
        app._usb_on_devices({"devices": [
            {"serial": "AAA", "model": "Redmi", "state": "device"},
            {"serial": "BBB", "model": "", "state": "device"}], "blocked": []})
        return {"serial": app.usb_serial, "index": app.usb_combo.current()}

    @step("usb_devices_blocked")
    def _():
        app._usb_on_devices({"devices": [],
                             "blocked": [{"serial": "B2", "state": "unauthorized"}]})
        return {"state": _usb_state(), "serial": app.usb_serial}

    @step("usb_devices_empty")
    def _():
        app._usb_on_devices({"devices": [], "blocked": []})
        return {"state": _usb_state()}

    @step("usb_devices_quiet_no_dialog")
    def _():
        app._usb_on_devices({"devices": [], "blocked": []}, quiet=True)
        return {}

    @step("usb_pick_event")
    def _():
        app._usb_on_devices({"devices": [
            {"serial": "AAA", "model": "Redmi", "state": "device"},
            {"serial": "BBB", "model": "", "state": "device"}], "blocked": []})
        app.usb_combo.current(1)
        app._usb_pick()
        return {"serial": app.usb_serial}

    # ---- 接管成功 / 各类失败
    def _pick_device(serial="AAA"):
        app.usb_serial = serial
        app.usb_devices = [{"serial": serial, "model": "Redmi", "state": "device"}]

    def _connect_with(res):
        _pick_device()
        # 每一步都从「未接管」起步：否则上一步的接管会触发「先还原上一台」分支，
        # 后面的用例就测不到自己想测的那条路了
        app.usb_on = False
        app.usb_conn_serial = None
        app.usb_conn_port = None
        app._usb_run = lambda fn, done: done(fn())
        UP.connect = lambda adb, serial, port: res
        app.usb_connect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None
        return app

    @step("usb_connect_ok")
    def _():
        W.G.limit_on = True
        _connect_with({"ok": True, "stage": "done", "serial": "AAA", "port": 18888,
                       "proxy": "127.0.0.1:18888", "watch": True,
                       "restore_to": "10.0.0.1:3128", "persisted": True})
        return {"on": app.usb_on, "conn": app.usb_conn_serial,
                "port": app.usb_conn_port, "proxy_port": W.G.proxy_port,
                "state": _usb_state(), "btn": app.btn_usb_conn.cget("text")}

    @step("usb_connect_ok_but_not_limiting")
    def _():
        W.G.limit_on = False
        _connect_with({"ok": True, "stage": "done", "serial": "AAA",
                       "proxy": "127.0.0.1:18888", "watch": False,
                       "watch_msg": "守护进程未启动", "restore_to": ""})
        return {"state": _usb_state(), "on": app.usb_on}

    @step("usb_connect_rejected")
    def _():
        _connect_with({"ok": False, "stage": "settings",
                       "msg": "写入全局代理被拒绝：SecurityException"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_preflight")
    def _():
        _connect_with({"ok": False, "stage": "preflight", "msg": "读不到手机状态"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_reverse")
    def _():
        _connect_with({"ok": False, "stage": "reverse", "msg": "端口映射未生效"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_unknown_stage")
    def _():
        _connect_with({"ok": False, "msg": "莫名其妙的错误"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_prev_cleanup")
    def _():
        _pick_device("AAA")
        app.usb_on = True
        app.usb_conn_serial = "OLD"
        app.usb_conn_port = 18000
        app._usb_run = lambda fn, done: done(fn())
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "state": "failed", "msg": "还原被拒"}
        app.usb_connect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_prev_pending")
    def _():
        _pick_device("AAA")
        app.usb_on = True
        app.usb_conn_serial = "OLD"
        app.usb_conn_port = 18000
        app._usb_run = lambda fn, done: done(fn())
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "state": "pending", "msg": "读不回来"}
        UP.connect = lambda adb, serial, port: {
            "ok": True, "stage": "done", "serial": "AAA",
            "proxy": "127.0.0.1:18888", "watch": True}
        app.usb_connect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_connect_no_device")
    def _():
        app.usb_serial = None
        app.usb_connect()
        return {"state": _usb_state()}

    # ---- 断开
    def _disconnect_with(res):
        UP.disconnect = lambda adb, serial, port, timeout=None: res
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app._usb_run = lambda fn, done: done(fn())
        app.usb_disconnect()
        app._usb_pump()
        app._usb_run = lambda fn, done: None

    @step("usb_disconnect_restored")
    def _():
        _disconnect_with({"ok": True, "state": "restored", "msg": "已恢复手机直连"})
        return {"on": app.usb_on, "state": _usb_state(),
                "btn": app.btn_usb_conn.cget("text")}

    @step("usb_disconnect_pending")
    def _():
        _disconnect_with({"ok": False, "state": "pending", "msg": "无法回读确认"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_disconnect_failed")
    def _():
        _disconnect_with({"ok": False, "state": "failed", "msg": "代理字段仍残留"})
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_disconnect_no_adb")
    def _():
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_adb = None
        _without_adb(app.usb_disconnect)
        return {"state": _usb_state()}

    @step("usb_disconnect_wait_sync")
    def _():
        app.usb_adb = ADB
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "ok": True, "state": "restored", "msg": ""}
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app.usb_disconnect(wait=True)
        return {"on": app.usb_on, "state": _usb_state()}

    # ---- 退出还原 / 后台队列 / 按钮同步
    @step("usb_restore_on_close")
    def _():
        UP.disconnect = lambda adb, serial, port, timeout=None: {
            "ok": True, "state": "restored", "msg": ""}
        app.usb_on = True
        app.usb_conn_serial = "AAA"
        app.usb_conn_port = 18888
        app._usb_restore_on_close("退出程序", budget=5.0)
        return {"on": app.usb_on, "state": _usb_state()}

    @step("usb_restore_on_close_no_device")
    def _():
        app.usb_on = False
        app.usb_conn_serial = None
        app.usb_serial = None
        before = _usb_state()
        app._usb_restore_on_close()
        return {"unchanged": _usb_state() == before}

    @step("usb_run_real_thread")
    def _():
        del app._usb_run                     # 恢复类上的真实实现
        got = []
        app._usb_run(lambda: {"devices": []}, got.append)
        for _i in range(60):                 # 等后台线程把结果塞进队列
            app._usb_pump()
            if got:
                break
            time.sleep(0.02)
        return {"done": len(got), "busy_after": app.usb_busy,
                "btn_state": app.btn_usb_scan.cget("state")}

    @step("usb_run_wraps_exception")
    def _():
        got = []
        app._usb_run(lambda: (_ for _ in ()).throw(RuntimeError("adb 炸了")), got.append)
        for _i in range(60):
            app._usb_pump()
            if got:
                break
            time.sleep(0.02)
        res = got[0] if got else {}
        return {"stage": res.get("stage"), "msg": res.get("msg")}

    @step("usb_run_busy_is_ignored")
    def _():
        app.usb_busy = True
        app._usb_sync_btns()
        busy = {"state": app.btn_usb_conn.cget("state"),
                "text": app.btn_usb_conn.cget("text"),
                "scan": app.btn_usb_scan.cget("state")}
        app._usb_run(lambda: {"devices": []}, None)   # 忙时不能再起第二个线程
        still = app.usb_busy
        app.usb_busy = False
        app._usb_sync_btns()
        return {"busy_state": busy["state"], "busy_text": busy["text"],
                "scan_state": busy["scan"], "still_busy": still,
                "idle_text": app.btn_usb_conn.cget("text"),
                "idle_state": app.btn_usb_conn.cget("state")}

    @step("usb_stale_hint")
    def _():
        real = tmp / "adb_real.exe"
        real.write_text("", encoding="utf-8")
        app.usb_adb = None
        W.save_settings(dict(W.load_settings() or {}, adb_path=str(real)))
        loaded = app._usb_load_adb()          # 走「用户选过的路径」这条分支

        UP.save_state({"version": UP.STATE_VERSION, "devices": {
            "STALE1": {"port": 1234, "pid": 999999}}})
        app._usb_on_devices({"devices": [
            {"serial": "STALE1", "model": "", "state": "device"}], "blocked": []})
        hot = app._usb_stale_hint([{"serial": "STALE1"}])
        cold = app._usb_stale_hint([{"serial": "OTHER"}])
        UP.save_state({"version": UP.STATE_VERSION, "devices": {}})
        return {"loaded": loaded == str(real),
                "state": _usb_state(),
                "hot": hot[1], "hot_hint": "上次未清理" in hot[0],
                "cold_hint": "插回后点" in cold[0],
                "auto_selected": app.usb_serial}

    @step("usb_run_non_dict_result")
    def _():
        app.usb_busy = False
        got = []
        app._usb_run(lambda: "不是 dict", got.append)
        for _i in range(60):
            app._usb_pump()
            if got:
                break
            time.sleep(0.02)
        return {"ok": (got[0] if got else {}).get("ok"),
                "msg": (got[0] if got else {}).get("msg", "")[:20]}

    # ------------------------------------------------------------ 自定义参数
    # 这一段测的是「填错了会怎样」。把非法输入当成 0 是最坏的退化：0 是合法
    # 参数，界面上看不出改过，而用户配好的限速被悄悄改成「直连」。
    @step("custom_field_bad_keeps_old_value")
    def _():
        W.G.limit_on = False
        before = app.vars["down_kbps"].get()
        app.vars["down_kbps"].set("abc")      # 不是数字
        prof, bad = app._read_custom_fields()
        return {"bad": bad, "before": before, "kept": prof["down_kbps"],
                "field": app.vars["down_kbps"].get(),
                "err": app.lab_custom_err.cget("text"),
                "err_visible": bool(app.lab_custom_err.winfo_manager())}

    @step("custom_field_fixed_hides_error")
    def _():
        app.vars["down_kbps"].set("500")
        prof, bad = app._read_custom_fields()
        return {"bad": bad, "down": prof["down_kbps"],
                "err_visible": bool(app.lab_custom_err.winfo_manager())}

    @step("custom_apply_zero_means_direct")
    def _():
        W.G.limit_on = False
        for key, _l, _u, _t in GUI.FIELDS:
            app.vars[key].set("0")
        app.apply_custom()
        return {"name": W.G.profile.get("name"),
                "down": W.G.profile.get("down_kbps")}

    @step("custom_apply_values")
    def _():
        W.G.limit_on = False
        app.vars["down_kbps"].set("1234")
        app.vars["latency_down_ms"].set("250")
        app.apply_custom()
        return {"down": W.G.profile.get("down_kbps"),
                "lat": W.G.profile.get("latency_down_ms"),
                "name": W.G.profile.get("name")}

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
    # 这两处都会改本机真实状态（注册表、监听地址），探针里一律换成桩：
    # 这里要验的是「失败时会不会谎报成功」，不是 WinINET 本身。
    @step("sysproxy_unsupported_platform")
    def _():
        real = sys.platform
        sys.platform = "linux"
        try:
            app.toggle_sysproxy()
        finally:
            sys.platform = real
        return {}

    @step("sysproxy_on_then_off")
    def _():
        owned = {"v": False}
        real_owned, real_set = W.sysproxy_owned, W.set_sysproxy
        W.sysproxy_owned = lambda: owned["v"]
        W.set_sysproxy = lambda on: owned.__setitem__("v", bool(on)) or True
        try:
            app.toggle_sysproxy()
            on = owned["v"]
            app.toggle_sysproxy()
            off = owned["v"]
        finally:
            W.sysproxy_owned, W.set_sysproxy = real_owned, real_set
        return {"on": on, "off": off}

    @step("sysproxy_failure_explained")
    def _():
        real_owned, real_set = W.sysproxy_owned, W.set_sysproxy
        W.sysproxy_owned = lambda: False
        W.set_sysproxy = lambda on: False
        try:
            app.toggle_sysproxy()
        finally:
            W.sysproxy_owned, W.set_sysproxy = real_owned, real_set
        return {}

    @step("lan_declined")
    def _():
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = False                # 用户在「对同网段开放」上点了「否」
        try:
            app.toggle_lan()
        finally:
            dialogs.answer = True
        return {"host": W.G.proxy_host}

    @step("lan_back_to_local")
    def _():
        W.G.proxy_host = "0.0.0.0"
        real = W.restart_proxy

        async def fake_restart(host):
            return host

        W.restart_proxy = fake_restart
        try:
            app.toggle_lan()
        finally:
            W.restart_proxy = real
        return {"host": W.G.proxy_host}

    @step("lan_switch_failed")
    def _():
        W.G.proxy_host = "0.0.0.0"
        real = W.restart_proxy

        async def fake_restart(host):
            return "0.0.0.0"                  # 回读还是旧地址：等于没切成功

        W.restart_proxy = fake_restart
        try:
            app.toggle_lan()
        finally:
            W.restart_proxy = real
        return {"host": W.G.proxy_host}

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
    # gui_scope.py 的二级窗口此前一次都没被执行过。它管的是「哪些程序进弱网」：
    # 勾错或保存错都不会崩，但会把某些程序静默排除在测试之外 —— 报告里看不出来，
    # 只有人肉对比才发现。
    #
    # 候选程序来自真实进程列表，直接读会随「本机此刻开了什么程序」而变。这里换成
    # 固定三个名字，断言才能写死；`list_procs` 一并换掉，免得真去枚举进程。
    import gui_scope

    _real_list_procs = W.list_procs
    W.list_procs = lambda: []
    W.G.scope_seen = {"alpha.exe": 1, "beta.exe": 1, "gamma.exe": 1}
    W.set_scope("all", [])

    def _scope_view():
        return list(app.scope_box.get(0, "end"))

    @step("scope_initial")
    def _():
        return {"mode": W.G.scope_mode,
                "lab": app.lab_scope.cget("text"),
                "all_btn": app.scope_all_btn.cget("text"),
                "open_btn": app.scope_open_btn.cget("text")}

    @step("scope_all_noop")
    def _():
        # 引擎已经是 all，再点一次「接管一切」不该多写一条日志
        app.scope_all()
        return {"mode": W.G.scope_mode}

    @step("scope_open")
    def _():
        app.open_scope()
        park(app.scope_win)
        return {"title": app.scope_win.title(),
                "is_toplevel": isinstance(app.scope_win, tk.Toplevel),
                "view": _scope_view(),
                "count": app.lab_scope_count.cget("text"),
                "label": app.lab_scope_list.cget("text"),
                "mode": app.scope_mode.get(),
                "dirty": app._scope_dirty()}

    @step("scope_open_again")
    def _():
        win = app.scope_win

        def tops():
            return len([w for w in app.root.winfo_children()
                        if isinstance(w, tk.Toplevel)])
        before = tops()
        app.open_scope()                     # 已经开着：提到前台，不重复建
        return {"same": app.scope_win is win, "before": before, "after": tops()}

    @step("scope_select")
    def _():
        app.scope_box.selection_set(0)
        app._scope_on_select()
        return {"sel": sorted(app.scope_sel),
                "count": app.lab_scope_count.cget("text"),
                "dirty": app._scope_dirty()}

    @step("scope_search")
    def _():
        app.scope_search.set("et")
        app._scope_fill()
        return {"view": _scope_view(),
                "label": app.lab_scope_list.cget("text"),
                "kept": sorted(app.scope_sel)}

    @step("scope_all_filtered")
    def _():
        app._scope_all(True)                 # 全选只作用于筛出来的那部分
        return {"sel": sorted(app.scope_sel),
                "count": app.lab_scope_count.cget("text")}

    @step("scope_clear_filtered")
    def _():
        app._scope_all(False)
        return {"sel": sorted(app.scope_sel)}

    @step("scope_clear_all")
    def _():
        app.scope_search.set("")
        app._scope_fill()
        app.clear_scope()
        return {"sel": sorted(app.scope_sel), "view": len(_scope_view())}

    @step("scope_close_dirty_keep")
    def _():
        app.scope_box.selection_set(0)
        app._scope_on_select()               # 制造未保存改动
        dialogs.answer = False               # 用户在确认框上选「否」
        try:
            r = app.close_scope()
        finally:
            dialogs.answer = True
        return {"returned": r, "win": app.scope_win is not None,
                "mode": app.scope_mode.get()}

    @step("scope_close_dirty_discard")
    def _():
        r = app.close_scope()                # 这次选「是」：放弃改动
        return {"returned": r, "win": app.scope_win is None,
                "mode": app.scope_mode.get(), "sel": sorted(app.scope_sel)}

    @step("scope_close_when_closed")
    def _():
        return {"returned": app.close_scope()}

    @step("scope_close_clean")
    def _():
        app.open_scope()
        park(app.scope_win)
        r = app.close_scope()                # 没有改动：不该弹确认框
        return {"returned": r, "win": app.scope_win is None}

    @step("scope_sync_count_no_win")
    def _():
        # 窗口关掉之后，`lab_scope_count` 是个已销毁的控件。`_scope_sync_count`
        # 必须在碰它之前就返回 —— 否则主界面每次刷新都会抛 TclError。
        app._scope_sync_count()
        return {"win": app.scope_win is None}

    @step("scope_apply_only")
    def _():
        app.open_scope()
        park(app.scope_win)
        app.scope_mode.set("only")
        app.scope_box.selection_set(0)
        app.scope_box.selection_set(1)
        app._scope_on_select()
        app.apply_scope()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "win": app.scope_win is None,
                "lab": app.lab_scope.cget("text"),
                "all_btn": app.scope_all_btn.cget("text"),
                "open_btn": app.scope_open_btn.cget("text")}

    @step("scope_apply_exclude")
    def _():
        app.open_scope()
        park(app.scope_win)
        app.scope_mode.set("exclude")
        app.scope_box.selection_set(2)
        app._scope_on_select()
        app.apply_scope()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "lab": app.lab_scope.cget("text")}

    @step("scope_apply_empty_only")
    def _():
        app.open_scope()
        park(app.scope_win)
        app.scope_mode.set("only")
        app.clear_scope()
        app.apply_scope()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "lab": app.lab_scope.cget("text")}

    @step("scope_all_from_only")
    def _():
        app.scope_all()
        return {"mode": W.G.scope_mode, "list": list(W.G.scope_list),
                "lab": app.lab_scope.cget("text"),
                "all_btn": app.scope_all_btn.cget("text"),
                "open_btn": app.scope_open_btn.cget("text")}

    @step("scope_all_with_win_open")
    def _():
        W.set_scope("only", ["alpha.exe"])
        app.scope_mode.set("only")
        app.open_scope()
        park(app.scope_win)
        app.scope_all()                      # 窗口开着时也要把列表重画一遍
        view = _scope_view()
        app.close_scope(force=True)
        return {"mode": W.G.scope_mode, "view": view,
                "sel": sorted(app.scope_sel)}

    @step("scope_reload_with_win")
    def _():
        app.open_scope()
        park(app.scope_win)
        W.G.scope_seen["delta.exe"] = 1
        app.reload_scope()
        view = _scope_view()
        app.close_scope(force=True)
        W.G.scope_seen.pop("delta.exe", None)
        return {"view": view}

    W.list_procs = _real_list_procs

    facts["window"] = [root.winfo_width(), root.winfo_height()]

    # ------------------------------------------------------------ 关窗
    # 必须放在最后：`on_close` 会销毁窗口、停掉事件循环，跑完这一探针就没法
    # 再观察任何东西了。也正因为如此，它才值得单独验 —— 关窗时漏掉任何一项
    # 清理（手机代理、系统代理、定时刷新），用户都要在关掉程序之后才发现。
    close = {}
    real_owned, real_set = W.sysproxy_owned, W.set_sysproxy
    W.sysproxy_owned = lambda: True           # 假装本实例接管了系统代理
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
    close["events"] = [e["msg"] for e in list(W.G.events)[-6:]
                       if e.get("type") == "config"]
    facts["close"] = close

    out_path.write_text(json.dumps(facts, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    subcov_end(_COV)
    try:
        root.destroy()                         # on_close 里已经销毁过，重复调用会抛
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
