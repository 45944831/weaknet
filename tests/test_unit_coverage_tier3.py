# -*- coding: utf-8 -*-
"""覆盖率第三档（可选补测）：GUI mixin 的纯逻辑与防御分支。

为什么用轻量假对象而不是 `cb` 子进程探针（30.85s fixture）
----------------------------------------------------------
`cb` 探针对「用户点完之后看到什么」做端到端测量，贵且只覆盖成功路径为主。
本文件补的是另一面：把假 widget / 假引擎函数注入 mixin，直接驱动那些
1) 只在异常或空值时走、2) 只做纯状态计算、3) 需要人为制造失败才能到的分支。
两者互补，都不改产品代码。断言的是行为真值（按钮该不该置灰、文案说没说清
失败原因、异常会不会漏出去），不是「调了某函数」。

覆盖范围：gui/notes.py / gui/share.py / gui/usb.py 的缺失分支，
以及 weaknet_gui.py 的 `_set` 增量下发（常驻 500ms 路径的性能契约）。
`main()` 主体（起引擎线程 + tk.mainloop）不在本文件覆盖：强行打桩只会测到
替身本身，且会与 e2e 启动分支用例重复，见 docs/verification.md 的边界说明。
"""
import queue

import pytest

import gui.notes as NOTES
import gui.share as SHARE
import gui.usb as USB
import weaknet as W
import weaknet_gui as GUI

pytestmark = pytest.mark.unit


class _Var:
    """tk.StringVar / BooleanVar 的最小替身：记住 .set() 的值。"""

    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, v):
        self.value = v


class _Widget:
    """可哈希、记录 config 调用的假控件；curselection 由子类/实例覆盖。"""

    def __init__(self, selection=(), config_error=False):
        self._selection = tuple(selection)
        self.configs = []
        self.config_error = config_error
        self.destroyed = False

    def config(self, **kw):
        if self.config_error:
            raise RuntimeError("widget gone")
        self.configs.append(kw)

    configure = config

    def curselection(self):
        return self._selection

    def destroy(self):
        self.destroyed = True

    def last(self, key):
        return [c[key] for c in self.configs if key in c][-1]


class _App:
    """提供 mixin 依赖的 App 侧方法的最小替身。"""

    def __init__(self):
        self._wcache = {}
        self.refreshed = 0
        self.reloads = []

    def _set(self, w, **opts):
        for k, v in opts.items():
            w.config(**{k: v})

    def refresh(self):
        self.refreshed += 1

    def reload_share(self):
        self.reloads.append("share")

    def reload_mine(self):
        self.reloads.append("mine")

    def reload_combo(self):
        self.reloads.append("combo")

    def _run(self, coro):
        if hasattr(coro, "close"):
            coro.close()
        return {"ok": True}

    def _usb_state(self, text, color=None):
        self.last_usb_state = (text, color)

    def _usb_sync_warn(self):
        USB.UsbMixin._usb_sync_warn(self)


def _share_app(sel=(0,), mine=(), combos=(), inbox=()):
    """装配一个能跑 share mixin 方法的假 App。"""
    o = _App()
    o.share_win = _Widget()
    o.share_peer_list = [{"name": "书房", "id": "p1"}]
    o.share_mine_list = [{"name": "环境A", "id": "m1"}]
    o.share_combo_list = [{"name": "组合B", "id": "c1"}]
    o.share_inbox_list = [{"name": "收件X", "id": "i1", "from": "书房"}]
    o.share_peers = _Widget(sel)
    o.share_mine = _Widget(mine)
    o.share_combo = _Widget(combos)
    o.share_inbox = _Widget(inbox)
    o.btn_push = _Widget()
    o.btn_in_over = _Widget()
    o.btn_in_keep = _Widget()
    o.btn_in_save = _Widget()
    o.share_name = _Var()
    o.share_pin = _Var()
    o.share_legacy = _Var(False)
    o.share_include_rules = _Var(False)
    o.lab_share_tip = _Widget()
    return o


# ---------------------------------------------------------------- gui/share.py

def test_share_sync_btns_absent_window_is_noop():
    """共享窗没建出来时同步按钮不能被带崩（关窗过程中会走到）。"""
    o = _share_app()
    o.share_win = None
    SHARE.ShareMixin._share_sync_btns(o)   # 不抛异常即通过


def test_share_sync_btns_disables_push_without_selection(monkeypatch):
    o = _share_app(sel=())
    SHARE.ShareMixin._share_sync_btns(o)
    assert o.btn_push.last("state") == "disabled"


def test_share_sync_btns_enables_push_when_peer_and_combo_selected():
    o = _share_app(sel=(0,), combos=(0,))
    SHARE.ShareMixin._share_sync_btns(o)
    assert o.btn_push.last("state") == "normal"


def test_share_sync_btns_inbox_buttons_follow_inbox_selection():
    o = _share_app(inbox=(0,))
    SHARE.ShareMixin._share_sync_btns(o)
    for b in (o.btn_in_over, o.btn_in_keep, o.btn_in_save):
        assert b.last("state") == "normal"


def test_share_sync_btns_stale_index_is_ignored():
    """列表刷新后旧选中索引可能越界，不能拿越界项把按钮点亮。"""
    o = _share_app(sel=(9,))
    SHARE.ShareMixin._share_sync_btns(o)
    assert o.btn_push.last("state") == "disabled"


def test_save_share_pin_ok_and_rejected(monkeypatch):
    calls = []

    def fake(pin=None, refresh=False):
        calls.append((pin, refresh))
        return {"ok": True, "pin": "4821"} if pin == "4821" else {"ok": False}

    monkeypatch.setattr(W, "set_share_pin", fake)
    o = _share_app()
    o.share_pin = _Var("bad")
    SHARE.ShareMixin.save_share_pin(o)
    assert "4 位数字" in o.lab_share_tip.last("text")
    o.share_pin = _Var("4821")
    SHARE.ShareMixin.save_share_pin(o)
    assert o.share_pin.get() == "4821"
    assert "PIN 已保存" in o.lab_share_tip.last("text")


def test_refresh_share_pin_updates_only_on_ok(monkeypatch):
    def fake(pin=None, refresh=False):
        return {"ok": True, "pin": "9000"} if refresh else {"ok": False}

    monkeypatch.setattr(W, "set_share_pin", fake)
    o = _share_app()
    o.share_pin = _Var("1234")
    SHARE.ShareMixin.refresh_share_pin(o)
    assert o.share_pin.get() == "9000"
    assert "已换新 PIN" in o.lab_share_tip.last("text")
    assert o.reloads == ["share"]


def test_toggle_share_legacy_feedback(monkeypatch):
    seen = []
    monkeypatch.setattr(W, "set_allow_legacy", lambda on: seen.append(on))
    o = _share_app()
    o.share_legacy = _Var(True)
    SHARE.ShareMixin.toggle_share_legacy(o)
    assert seen == [True]
    assert "已允许旧版" in o.lab_share_tip.last("text")
    o.share_legacy = _Var(False)
    SHARE.ShareMixin.toggle_share_legacy(o)
    assert seen == [True, False]
    assert "已拒绝旧版" in o.lab_share_tip.last("text")


def test_push_share_ignores_missing_selection():
    o = _share_app(sel=())
    SHARE.ShareMixin.push_share(o)
    assert not o.lab_share_tip.configs, "没选中目标却报了推送结果"


def test_push_share_reports_pending_and_dropped(monkeypatch):
    monkeypatch.setattr(W, "push_to_peer", lambda *a, **kw: object())
    o = _share_app(sel=(0,), mine=(0,), combos=(0,))
    o._run = lambda coro: {"ok": True, "to": "书房", "pending": True,
                           "dropped": [{"name": "收不下"}]}
    SHARE.ShareMixin.push_share(o)
    txt = o.lab_share_tip.last("text")
    assert "已推送给" in txt and "等他确认" in txt and "收不下" in txt
    assert o.refreshed == 1 and o.reloads == ["share"]


def test_push_share_survives_engine_exception(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("网络炸了")

    monkeypatch.setattr(W, "push_to_peer", boom)
    o = _share_app(sel=(0,), mine=(0,))
    SHARE.ShareMixin.push_share(o)
    assert "推送失败" in o.lab_share_tip.last("text")


def test_resolve_share_no_selection_is_noop():
    o = _share_app(inbox=())
    SHARE.ShareMixin.resolve_share(o, "keep")
    assert not o.lab_share_tip.configs


def test_resolve_share_reports_success_and_failure(monkeypatch):
    answers = []

    def fake(it, action, name):
        answers.append(action)
        return {"ok": True, "name": "收件X"} if action == "keep" else {"ok": False, "error": "冲突"}

    monkeypatch.setattr(W, "resolve_inbox", fake)
    o = _share_app(inbox=(0,))
    SHARE.ShareMixin.resolve_share(o, "keep")
    assert "已处理" in o.lab_share_tip.last("text") and "保留本地版本" in o.lab_share_tip.last("text")
    assert o.reloads == ["share", "mine", "combo"]
    SHARE.ShareMixin.resolve_share(o, "overwrite")
    assert "处理失败" in o.lab_share_tip.last("text")


def test_resolve_share_rename_cancel_does_not_call_engine(monkeypatch):
    calls = []
    monkeypatch.setattr(W, "resolve_inbox", lambda *a: calls.append(a) or {"ok": True})
    monkeypatch.setattr(SHARE.simpledialog, "askstring", lambda *a, **k: "")
    o = _share_app(inbox=(0,))
    SHARE.ShareMixin.resolve_share(o, "rename")
    assert calls == [], "取消另存为却仍然改了收件箱"


def test_close_share_no_window_returns_false():
    o = _share_app()
    o.share_win = None
    assert SHARE.ShareMixin.close_share(o) is False


def test_close_share_cancels_timer_destroy_and_survives_errors():
    o = _share_app()
    cancelled = []
    o.share_after = object()
    win = o.share_win
    win.after_cancel = lambda h: cancelled.append(h)
    assert SHARE.ShareMixin.close_share(o) is True
    assert len(cancelled) == 1 and win.destroyed
    assert o.share_win is None and o.share_after is None
    # destroy / after_cancel 抛错都不能漏出去
    o2 = _share_app()
    o2.share_after = object()
    o2.share_win.after_cancel = lambda h: (_ for _ in ()).throw(RuntimeError("x"))
    o2.share_win.config_error = True
    o2.share_win.destroy = lambda: (_ for _ in ()).throw(RuntimeError("y"))
    assert SHARE.ShareMixin.close_share(o2) is True


# ---------------------------------------------------------------- gui/notes.py

def test_close_param_note_without_window_clears_key():
    o = _App()
    o.param_win = None
    o._param_key = "latency_down_ms"
    NOTES.NotesMixin.close_param_note(o)
    assert o.param_win is None and o._param_key is None


def test_close_param_note_survives_destroy_error():
    o = _App()
    win = _Widget()
    win.destroy = lambda: (_ for _ in ()).throw(RuntimeError("gone"))
    o.param_win = win
    o._param_key = "k"
    NOTES.NotesMixin.close_param_note(o)
    assert o.param_win is None, "控件销毁失败后状态没清，后续再也打不开说明窗"


def test_place_param_note_flips_left_and_clamps_to_screen(monkeypatch):
    """右边放不下翻到左侧；底部放不下夹到任务栏上方；取不到按钮时用窗口默认位。"""
    win = _Widget()

    def geometry(s):
        win.configs.append({"geometry": s})

    win.geometry = geometry
    win.winfo_reqheight = lambda: 100
    win.update_idletasks = lambda: None
    win.winfo_screenwidth = lambda: 1000
    win.winfo_screenheight = lambda: 800
    btn = _Widget()
    btn.winfo_ismapped = lambda: True
    btn.winfo_rootx = lambda: 900
    btn.winfo_rooty = lambda: 700
    btn.winfo_width = lambda: 40
    o = _App()
    o.param_btns = {"k": btn}
    o.root = _Widget()
    NOTES.NotesMixin._place_param_note(o, win, "k")
    g = win.configs[-1]["geometry"]
    _, xy = g.split("+", 1)
    x, y = (int(v) for v in xy.split("+"))
    assert x < 900, "右边放不下应当翻到按钮左侧"
    assert y <= 800 - 48 - 100, "底部没给任务栏留位置"


def test_place_param_note_survives_broken_widget():
    o = _App()
    o.param_btns = {}
    o.root = _Widget()
    win = _Widget()
    win.update_idletasks = lambda: (_ for _ in ()).throw(RuntimeError("gone"))
    NOTES.NotesMixin._place_param_note(o, win, "k")   # 不抛异常


# ---------------------------------------------------------------- gui/usb.py

def test_usb_state_survives_config_error():
    o = _App()
    o.usb_state = _Widget(config_error=True)
    USB.UsbMixin._usb_state(o, "已接管", "green")   # 不抛异常


def test_usb_sync_btns_without_busy_flag_is_noop():
    o = _App()
    # 属性从未设置：_usb_sync_btns 的 try/getattr 兜底应当直接返回
    assert "usb_busy" not in o.__dict__
    USB.UsbMixin._usb_sync_btns(o)   # 不抛异常


def test_usb_sync_btns_busy_disables_and_relabels():
    o = _App()
    o.usb_busy = True
    o.usb_on = False
    for n in ("btn_usb_scan", "btn_usb_conn", "btn_usb_cut", "btn_usb_adb"):
        setattr(o, n, _Widget())
    USB.UsbMixin._usb_sync_btns(o)
    assert o.btn_usb_scan.last("state") == "disabled"
    assert o.btn_usb_conn.last("text") == "连接中…"
    o.usb_busy = False
    USB.UsbMixin._usb_sync_btns(o)
    assert o.btn_usb_conn.last("text") == "连接手机"


def test_usb_pump_runs_done_callback_and_ignores_empty(monkeypatch):
    o = _App()
    q = queue.Queue()
    results = []
    q.put(({"ok": True}, lambda r: results.append(r)))
    o.usb_q = q
    o.usb_busy = True
    o._usb_sync_btns = lambda: None
    USB.UsbMixin._usb_pump(o)
    assert results == [{"ok": True}] and o.usb_busy is False
    # 队列空 / 回调抛错都不能把主线程 pump 带崩
    q.put(({"ok": False}, lambda r: (_ for _ in ()).throw(RuntimeError("cb"))))
    USB.UsbMixin._usb_pump(o)


def test_usb_restore_on_close_without_serial_is_noop(monkeypatch):
    o = _App()
    o.usb_on = False
    o.usb_conn_serial = None
    o.usb_serial = None
    USB.UsbMixin._usb_restore_on_close(o)   # 不抛异常、不碰 adb


def test_usb_restore_on_close_reports_missing_adb(monkeypatch):
    o = _App()
    o.usb_on = True
    o.usb_conn_serial = "SER"
    o.usb_conn_port = 8888
    o.usb_adb = None
    o._usb_load_adb = lambda: None
    o.usb_state = _Widget()
    events = []
    monkeypatch.setattr(W, "log_event", lambda *a: events.append(a))
    USB.UsbMixin._usb_restore_on_close(o)
    assert any("找不到 adb" in str(e) for e in events)


def test_usb_restore_on_close_timeout_is_nonfatal(monkeypatch):
    """还原进程卡住时只记事件、不阻塞退出（budget 到点即返回）。"""
    o = _App()
    o.usb_on = True
    o.usb_conn_serial = "SER"
    o.usb_conn_port = 8888
    o.usb_adb = "adb.exe"
    events = []
    monkeypatch.setattr(W, "log_event", lambda *a: events.append(a))

    class _Th:
        def __init__(self, target, daemon=False):
            self.target = target

        def start(self):
            pass

        def join(self, budget):
            pass

        def is_alive(self):
            return True

    monkeypatch.setattr(USB.threading, "Thread", _Th)
    USB.UsbMixin._usb_restore_on_close(o, budget=0.01)
    assert any("超过" in str(e) for e in events)


# ------------------------------------------------------------- weaknet_gui._set

def test_app_set_only_dispatches_changed_options():
    """常驻 500ms 路径：同值不下发，变化值才下发（省掉 Tk 空转重绘）。"""
    app = GUI.App.__new__(GUI.App)
    app._wcache = {}
    w = _Widget()
    assert app._set(w, text="a") is True
    assert w.last("text") == "a"
    assert app._set(w, text="a") is False
    assert len(w.configs) == 1
    assert app._set(w, text="b") is True
    assert w.last("text") == "b" and len(w.configs) == 2
