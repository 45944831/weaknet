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
    # 原实现留一份：后面有一组步骤专门驱动「查一次 → 落到标签」这条链路。
    _real_queue_update = GUI.App._queue_update_check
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

    # ------------------------------------------------------------ 快捷键守卫
    # 这一组量的是「不该触发的时候有没有真的不触发」。快捷键守卫、左栏滚轮的
    # 命中判断、滚动条按需显隐，坏掉都不会崩：只是打字时 Ctrl+R 把限速打开了、
    # 滚右栏日志时左栏跟着跑、小屏上滚动条压住卡片 —— 全得人肉点一遍才发现。
    #
    # 焦点一律用桩代替 `root.focus_get()`：探针窗口在屏幕外，从没拿到过键盘焦点，
    # 真去问只会得到 None，那「焦点在输入框时不劫持」这条就永远测不到。
    def _tops():
        return len([w for w in app.root.winfo_children()
                    if isinstance(w, tk.Toplevel)])

    class Broken:
        """任何属性/方法访问都抛错的占位控件：用来走「控件已销毁」的兜底分支。"""

        def __getattr__(self, name):
            raise RuntimeError("控件已销毁：%s" % name)

    # 前面几段留着说明窗（场景说明 / 参数说明 / 组合说明）没关。它们的「还在不在」
    # 正是 _any_dialog_open 要判的东西 —— 不先收干净，快捷键守卫会一律短路，
    # 后面所有动作都变成「什么都没发生」，测了个寂寞。
    app.close_param_note()
    app.close_preset_notes()
    app.close_combo_notes()
    app.close_combo_editor()
    app.close_shortcuts()
    pump(root, 2)

    @step("shortcut_runs_action")
    def _():
        real = app.root.focus_get
        app.root.focus_get = lambda: None
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 正常路径：动作真的执行了
            mid = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 收回原状，别影响后面的步骤
        finally:
            app.root.focus_get = real
        return {"before": before, "mid": mid,
                "restored": bool(app._diag_body.winfo_manager())}

    @step("shortcut_blocked_in_text")
    def _():
        real = app.root.focus_get
        app.root.focus_get = lambda: app.mine_name_ent
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")
            after = bool(app._diag_body.winfo_manager())
        finally:
            app.root.focus_get = real
        return {"focused_class": app.mine_name_ent.winfo_class(),
                "before": before, "after": after}

    @step("shortcut_focus_error")
    def _():
        def boom():
            raise RuntimeError("没有焦点窗口")
        real = app.root.focus_get
        app.root.focus_get = boom
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 问不到焦点也要照常执行
            after = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")
        finally:
            app.root.focus_get = real
        return {"before": before, "after": after}

    @step("shortcut_unknown_action")
    def _():
        app._shortcut("这个动作不存在")          # 名字对不上：什么都不做，不能抛
        return {"ok": True}

    @step("shortcut_blocked_when_closing")
    def _():
        app._closing = True
        before = bool(app._diag_body.winfo_manager())
        app._shortcut("toggle_diag")
        after = bool(app._diag_body.winfo_manager())
        app._closing = False
        return {"before": before, "after": after}

    @step("dialog_open_blocks_shortcut")
    def _():
        base = app._any_dialog_open()
        still_open = []
        for name in ("notes_win", "param_win", "scope_win", "share_win",
                     "combo_win", "combo_notes_win", "keys_win"):
            win = getattr(app, name, None)
            try:
                if win is not None and win.winfo_exists():
                    still_open.append(name)
            except Exception:
                still_open.append(name + "?")
        app.show_shortcuts()
        park(app.keys_win)
        pump(root, 2)
        with_keys = app._any_dialog_open()
        real = app.root.focus_get
        app.root.focus_get = lambda: None
        try:
            before = bool(app._diag_body.winfo_manager())
            app._shortcut("toggle_diag")       # 说明窗开着：主窗快捷键让路
            blocked = bool(app._diag_body.winfo_manager())
        finally:
            app.root.focus_get = real
        app.close_shortcuts()
        pump(root, 2)
        # 判定不了「窗口还在不在」时不能抛：这时按 F1 应当重建而不是弹异常
        app.scope_win = Broken()
        broken = app._any_dialog_open()
        app.scope_win = None
        return {"base": base, "with_keys": with_keys, "before": before,
                "blocked": blocked, "broken": broken,
                "still_open": still_open,
                "after": app._any_dialog_open()}

    @step("shortcut_window_reentry")
    def _():
        app.show_shortcuts()
        park(app.keys_win)
        win = app.keys_win
        n_before = _tops()
        app.show_shortcuts()                   # 已经开着：提到前台，不建第二个
        out = {"same": app.keys_win is win, "before": n_before,
               "after": _tops(), "title": win.title()}
        app.close_shortcuts()
        return out

    @step("shortcut_window_rebuild")
    def _():
        app.keys_win = Broken()                # 旧窗已被销毁，但引用还留着
        n_before = _tops()
        app.show_shortcuts()                   # 判定失效就重建，而不是把异常抛给用户
        out = {"before": n_before, "after": _tops(),
               "is_toplevel": isinstance(app.keys_win, tk.Toplevel)}
        park(app.keys_win)
        app.close_shortcuts()
        return out

    @step("shortcut_window_close_edges")
    def _():
        app.keys_win = None
        app.close_shortcuts()                  # 没开过：什么都不做
        no_win = app.keys_win is None
        app.show_shortcuts()
        park(app.keys_win)
        win = app.keys_win
        win.winfo_exists = lambda: False        # 被别处销毁了
        app.close_shortcuts()                  # 仍要把引用清掉，否则下次 F1 提空窗
        cleared = app.keys_win is None
        win.destroy()
        return {"no_win": no_win, "cleared": cleared}

    # ------------------------------------------------------------ 左栏滚动
    @step("left_hit")
    def _():
        class _BadMaster:
            @property
            def master(self):
                raise RuntimeError("控件已销毁")

        return {"inner": app._left_hit(app.mine_grid),
                "col": app._left_hit(app.col_left),
                "canvas": app._left_hit(app.left_canvas),
                "canvas_strict": app._left_hit(app.left_canvas,
                                               allow_canvas=False),
                "none": app._left_hit(None),
                "broken": app._left_hit(_BadMaster()),
                "in_left": app._in_left_col(app.mine_grid),
                "logbox": app._left_hit(app.logbox)}

    @step("left_wheel")
    def _():
        class _Ev:
            def __init__(self, widget, delta):
                self.widget, self.delta = widget, delta

        app.switch_tab("scene")
        root.geometry("880x320%s" % OFFSCREEN)     # 压矮窗口，左栏一定装不下
        pump(root, 3)
        canvas = app.left_canvas
        canvas.yview_moveto(0.0)
        pump(root, 1)
        before = canvas.yview()[0]
        app._left_wheel(_Ev(app.mine_grid, -120))  # 指针在左栏：往下翻
        pump(root, 1)
        down = canvas.yview()[0]
        app._left_wheel(_Ev(app.logbox, -120))     # 指针在右栏日志：不许抢
        pump(root, 1)
        after_other = canvas.yview()[0]
        app._left_wheel(_Ev(app.mine_grid, 0))     # 触控板给 0：不动
        pump(root, 1)
        after_zero = canvas.yview()[0]
        real_map = canvas.winfo_ismapped
        canvas.winfo_ismapped = lambda: 0
        try:
            app._left_wheel(_Ev(app.mine_grid, -120))   # 还没显示出来：不翻
            hidden = canvas.yview()[0]
        finally:
            canvas.winfo_ismapped = real_map
        real_scroll = canvas.yview_scroll

        def _dead_scroll(*_a, **_k):
            raise tk.TclError("画布没了")

        canvas.yview_scroll = _dead_scroll
        try:
            app._left_wheel(_Ev(app.mine_grid, -120))   # 翻不动也不能炸
            broken_ok = True
        finally:
            canvas.yview_scroll = real_scroll
        return {"before": before, "down": down, "after_other": after_other,
                "after_zero": after_zero, "hidden": hidden,
                "broken_ok": broken_ok,
                "break_ret": app._left_wheel_break(_Ev(app.mine_grid, 120))}

    @step("left_scrollbar_toggle")
    def _():
        app._left_sb_busy = False
        app._left_scroll_set(0.0, 0.5)          # 装不下：滚动条出现
        shown = bool(app.left_sb.winfo_manager())
        app._left_scroll_set(0.0, 1.0)          # 装得下：收起来
        hidden = not app.left_sb.winfo_manager()
        app._left_scroll_set(0.0, 1.0)          # 已经收着，再调一次也不该重复动
        return {"shown": shown, "hidden": hidden,
                "still_hidden": not app.left_sb.winfo_manager()}

    @step("left_scrollbar_defensive")
    def _():
        class _BadSet:
            def set(self, *a):
                raise tk.TclError("滚动条已销毁")

        class _Stuck:
            def set(self, *a):
                pass

            def winfo_manager(self):
                return "pack"

            def pack_forget(self):
                raise tk.TclError("拆不掉")

        real = app.left_sb
        app.left_sb = _BadSet()
        try:
            app._left_scroll_set(0.0, 0.5)      # 滚动条坏了不能让回调炸掉
            broken_set = True
        finally:
            app.left_sb = real
        app.left_sb.pack_forget()
        app._left_sb_busy = True
        app._left_scroll_set(0.0, 0.5)          # 重入标记：自己调自己直接返回
        blocked = not app.left_sb.winfo_manager()
        app._left_sb_busy = False
        app.left_sb = _Stuck()
        try:
            app._left_scroll_set(0.0, 1.0)      # 收不起来也不能炸
            broken_hide = True
        finally:
            app.left_sb = real
            app._left_sb_busy = False
        return {"broken_set": broken_set, "blocked": blocked,
                "broken_hide": broken_hide}

    @step("left_ensure_visible")
    def _():
        app.switch_tab("scene")
        root.geometry("880x320%s" % OFFSCREEN)
        pump(root, 3)
        canvas = app.left_canvas
        canvas.yview_moveto(0.0)
        pump(root, 1)
        target = app.col_left.winfo_children()[-1]   # 最下面那张卡片
        before = canvas.yview()[0]
        app._left_ensure_visible(target)             # 在可视区外：滚过去
        pump(root, 2)
        moved = canvas.yview()[0]
        app._left_ensure_visible(target)             # 已经可见：不该再动
        pump(root, 2)
        again = canvas.yview()[0]
        app._left_ensure_visible(app.col_left)       # 比可视区还高：对齐顶部
        pump(root, 2)
        top = canvas.yview()[0]
        app._left_ensure_visible(app.logbox)         # 不在左栏：不归它管
        return {"before": before, "moved": moved, "again": again, "top": top,
                "total": app.col_left.winfo_height(),
                "view": canvas.winfo_height()}

    # ------------------------------------------------------------ 折叠卡片
    @step("fold_toggle")
    def _():
        inner = app.custom_fold_inner
        if inner.winfo_manager():
            app.custom_toggle()
        app.custom_toggle()                    # 展开：on_toggle 先跑一次
        expanded = bool(inner.winfo_manager())
        app.custom_toggle()                    # 收起
        collapsed = not inner.winfo_manager()
        real = app.close_param_note

        def _boom():
            raise RuntimeError("小窗已销毁")

        app.close_param_note = _boom
        try:
            app.custom_toggle()                # on_toggle 出错也要照常展开
            after_err = bool(inner.winfo_manager())
        finally:
            app.close_param_note = real
            if inner.winfo_manager():
                app.custom_toggle()            # 收回收起状态
        return {"expanded": expanded, "collapsed": collapsed,
                "after_err": after_err, "restored": not inner.winfo_manager()}

    @step("goto_new_scene")
    def _():
        inner = app.custom_fold_inner
        if inner.winfo_manager():
            app.custom_toggle()
        before = bool(inner.winfo_manager())
        focused = []
        real_focus = app.mine_name_ent.focus_set
        app.mine_name_ent.focus_set = lambda: focused.append(1)
        try:
            app.goto_new_scene()
            pump(root, 8)                      # after(30) / after(60) 要真的跑到
        finally:
            app.mine_name_ent.focus_set = real_focus
        return {"before": before, "after": bool(inner.winfo_manager()),
                "focus_calls": len(focused)}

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
    @step("toggle_lan_on")
    def _():
        real_restart, real_host = W.restart_proxy, W.G.proxy_host

        async def _restart(host):
            return host

        W.restart_proxy = _restart
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = True
        try:
            app.toggle_lan()                   # 确认后切到全网段
            out = {"host_after": W.G.proxy_host}
        finally:
            W.restart_proxy, W.G.proxy_host = real_restart, real_host
            dialogs.answer = True
        return out

    @step("toggle_lan_on_failed")
    def _():
        real_restart, real_host = W.restart_proxy, W.G.proxy_host

        async def _restart(host):
            return "127.0.0.1"                 # 实际没绑上

        W.restart_proxy = _restart
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = True
        try:
            app.toggle_lan()                   # 回读不一致：不能报「已开启」
            out = {"host_after": W.G.proxy_host}
        finally:
            W.restart_proxy, W.G.proxy_host = real_restart, real_host
            dialogs.answer = True
        return out

    @step("toggle_lan_cancel")
    def _():
        real_host = W.G.proxy_host
        W.G.proxy_host = "127.0.0.1"
        dialogs.answer = False
        try:
            app.toggle_lan()                   # 用户点了取消：什么都不改
            out = {"host_after": W.G.proxy_host}
        finally:
            W.G.proxy_host = real_host
            dialogs.answer = True
        return out

    # ------------------------------------------------------------ 刷新兜底
    @step("run_reports_error")
    def _():
        async def boom():
            raise ValueError("引擎拒绝了这次操作")

        out = app._run(boom())                 # 异常要变成弹窗，不能吞掉
        return {"ret": out}

    @step("refresh_closing_returns")
    def _():
        app._closing = True
        before = app._after_id
        app.refresh()                          # 正在关闭：不再排下一轮
        out = {"same": app._after_id is before}
        app._closing = False
        return out

    @step("refresh_tab_follows_user_scene")
    def _():
        item = W.get_user_presets()[0]
        W.G.preset_key = "u:" + item["id"]
        app._last_tab_key = None
        app.switch_tab("combo")
        app.refresh()                          # 选中的是自定义场景：自动翻回场景页
        return {"tab": app.cur_tab, "key": W.G.preset_key}

    @step("refresh_notes_follows_scene")
    def _():
        W.G.preset_key = "4g"
        app.open_preset_notes()
        park(app.notes_win)
        W.G.preset_key = "wifi"
        app.refresh()                          # 说明窗开着：正文里的「当前」要跟着换
        out = {"notes_key": app._notes_key}
        app.close_preset_notes()
        return out

    @step("refresh_inbox_broken")
    def _():
        real = W.G.inbox

        class _BadInbox:
            def __len__(self):
                raise TypeError("收件箱读不出来")

        W.G.inbox = _BadInbox()
        try:
            app.refresh()                      # 收件箱坏了：按钮文案不更新，界面照刷
            ok = True
        finally:
            W.G.inbox = real
        return {"ok": ok}

    @step("refresh_scope_tip_broken")
    def _():
        real = app._scope_tip

        def _boom():
            raise RuntimeError("范围提示算不出来")

        app._scope_tip = _boom
        try:
            app.refresh()
            ok = True
        finally:
            app._scope_tip = real
        return {"ok": ok}

    @step("refresh_presets_broken")
    def _():
        real = W.get_user_presets

        def _boom():
            raise RuntimeError("场景存档读不出来")

        W.get_user_presets = _boom
        try:
            app.refresh()
            ok = True
        finally:
            W.get_user_presets = real
        return {"ok": ok}

    @step("refresh_combos_broken")
    def _():
        real = W.get_combos

        def _boom():
            raise RuntimeError("组合存档读不出来")

        W.get_combos = _boom
        try:
            app.refresh()
            ok = True
        finally:
            W.get_combos = real
        return {"ok": ok}

    @step("refresh_picks_up_new_scene")
    def _():
        before = len(app.mine_btns)
        W.upsert_user_preset("外部新增", W.default_profile("外部新增"))
        app.refresh()                          # 别处新增了场景：按钮要跟着长出来
        return {"before": before, "after": len(app.mine_btns)}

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

    real_owned2, real_flush = W.sysproxy_owned, W.flush_logs

    def _owned_boom():
        raise OSError("注册表读不出来")

    def _flush_boom():
        raise OSError("日志盘满了")

    W.sysproxy_owned = _owned_boom
    W.flush_logs = _flush_boom
    try:
        GUI.App.on_close(fake)
        defensive["closing"] = fake._closing
        defensive["phases"] = ran
    except Exception as e:                     # noqa: BLE001
        defensive["crashed"] = "%s: %s" % (type(e).__name__, e)
    finally:
        W.sysproxy_owned, W.flush_logs = real_owned2, real_flush
    facts["close_defensive"] = defensive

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
