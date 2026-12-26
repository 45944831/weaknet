# -*- coding: utf-8 -*-
"""GUI 刷新回归：refresh 只在值真的变化时才动控件。

为什么非要起真窗口：脏标记最容易出的错不是「算错」而是「该刷新时没刷新」——
纯函数测试再全也发现不了。这里用真实 Tk 窗口跑 refresh，直接数
`Tk.configure()` 的调用次数：

* 空闲轮（状态没变）必须是 **0 次**，否则就是又退回到「每 500ms 空转」；
* 状态变了必须真的落到控件上，否则就是漏刷。

无显示器的环境（CI / Linux 无 X）自动跳过，不算失败。
"""
import tkinter as tk

import pytest

import weaknet as W
import weaknet_gui as G

pytestmark = pytest.mark.unit

_G_KEYS = ("limit_on", "gate_open", "scope_mode", "preset_key", "proxy_host",
           "proxy_port", "lan_ip", "bytes_down", "bytes_up")


@pytest.fixture(scope="module")
def tk_root():
    """整个模块共用一个 Tk 根窗口。

    每个用例各自 Tk()/destroy() 在本机会偶发 "no display name" 之类的
    TclError（前后窗口销毁与初始化撞车），于是同一个用例有时跳过有时通过。
    共用根窗口、每例只清控件，结果才稳定。
    """
    try:
        root = tk.Tk()
    except tk.TclError as e:
        # 把原始错误带上：只写「没有可用显示」的话，真实原因（例如上一个
        # 用例把 Tk 解释器弄坏了）会被这句通用文案盖住，排查时只能靠猜。
        pytest.skip("没有可用显示，跳过 GUI 冒烟：%s" % e)
    root.withdraw()
    try:
        yield root
    finally:
        try:
            root.destroy()
        except Exception:
            pass


@pytest.fixture
def app(tk_root):
    root = tk_root
    for w in list(root.winfo_children()):
        w.destroy()
    snap = {k: getattr(W.G, k) for k in _G_KEYS}
    snap_scope = list(W.G.scope_list)
    # inbox 是 dict（id → 记录），必须原地清空/回填：换成 list 会让后续用例
    # 在 _inbox_put 里报 "list indices must be integers"
    snap_inbox = dict(W.G.inbox)
    W.G.limit_on = False
    W.G.gate_open = True
    W.G.scope_mode = "all"
    W.G.scope_list = []
    W.G.preset_key = "direct"
    W.G.inbox.clear()
    a = G.App(root, None, 8899)
    try:
        yield a, root
    finally:
        a._closing = True
        for w in list(root.winfo_children()):
            try:
                w.destroy()
            except Exception:
                pass
        for k, v in snap.items():
            setattr(W.G, k, v)
        W.G.scope_list = snap_scope
        W.G.inbox.clear()
        W.G.inbox.update(snap_inbox)


def _tick(a, root, n=1):
    """手动驱动 n 轮 refresh，并把每轮登记的定时器摘掉（不进 mainloop）。"""
    for _ in range(n):
        a.refresh()
        if getattr(a, "_after_id", None):
            try:
                root.after_cancel(a._after_id)
            except Exception:
                pass


@pytest.fixture
def counter(monkeypatch):
    """统计 Tk 真正被下发的 configure 次数。config 与 configure 是两个名字，都要拦。"""
    box = {"n": 0}
    orig = tk.Misc.configure

    def counting(self, cnf=None, **kw):
        box["n"] += 1
        return orig(self, cnf, **kw)

    monkeypatch.setattr(tk.Misc, "configure", counting)
    monkeypatch.setattr(tk.Misc, "config", counting)
    return box


def test_idle_refresh_touches_nothing(app, counter):
    a, root = app
    _tick(a, root, 1)          # 预热：首轮把每项都下发一次，填满缓存
    counter["n"] = 0
    _tick(a, root, 5)
    assert counter["n"] == 0, "空闲轮仍在重配控件，脏标记失效"


def test_limit_switch_is_applied(app):
    a, root = app
    _tick(a, root, 1)
    assert a.btn_run.cget("text") == "▶ 开启限速"

    W.G.limit_on = True
    _tick(a, root, 1)
    assert "停止限速" in a.btn_run.cget("text")
    assert a.dot.cget("text") == "● 限速运行中"

    W.G.gate_open = False
    _tick(a, root, 1)
    assert a.dot.cget("text") == "● 周期断网中"

    W.G.limit_on = False
    _tick(a, root, 1)
    assert a.btn_run.cget("text") == "▶ 开启限速"
    assert a.dot.cget("text") == "● 限速未开启"


def test_scope_summary_and_buttons_follow_state(app):
    a, root = app
    _tick(a, root, 1)
    assert a.lab_scope.cget("text") == "全部程序"

    W.G.scope_mode = "only"
    W.G.scope_list = ["chrome.exe", "wechat.exe"]
    _tick(a, root, 1)
    assert a.lab_scope.cget("text") == "仅接管 2 个程序（chrome.exe, wechat.exe）"
    assert a.scope_open_btn.cget("bg") == G.ACCENT
    assert a.scope_all_btn.cget("bg") == G.BTN2


def test_pending_share_count_is_applied(app):
    a, root = app
    _tick(a, root, 1)
    assert a.btn_share.cget("text") == "🔗 环境共享"

    W.G.inbox["a"] = {"name": "a"}
    W.G.inbox["b"] = {"name": "b"}
    _tick(a, root, 1)
    assert a.btn_share.cget("text") == "🔗 环境共享（2 条待处理）"


def test_tab_paint_follows_switch(app):
    a, root = app
    a.switch_tab("scene")
    assert a.tab_btns["scene"].cget("bg") == G.ACCENT
    assert a.tab_btns["combo"].cget("bg") == G.BTN2
    a.switch_tab("combo")
    assert a.tab_btns["combo"].cget("bg") == G.ACCENT
    assert a.tab_btns["scene"].cget("bg") == G.BTN2


def test_panel_windows_open_and_close(app):
    """面板拆成 mixin 之后的存活检查：方法要能被 App 正常调到，窗口能开能关。"""
    a, _root = app
    a.open_preset_notes()
    assert a.notes_win is not None
    a.close_preset_notes()
    assert a.notes_win is None

    a.open_scope()
    assert a.scope_win is not None
    assert a.close_scope(force=True) is True
    assert a.scope_win is None


def test_set_reports_whether_it_changed(app):
    a, _root = app
    lab = tk.Label(a.root, text="x")
    assert a._set(lab, text="x") is True      # 首次下发：缓存里没有，算变化
    assert a._set(lab, text="x") is False
    assert a._set(lab, text="y") is True
    assert a._set(lab, text="y", fg=G.TEXT) is True   # 新增选项也算变化
    assert a._set(lab, text="y", fg=G.TEXT) is False


def test_diag_title_bold_and_expand_hint_follows_state(app):
    """可展开区标题要加粗，并像左栏折叠卡一样写出「点击展开 / 收起」。"""
    a, _root = app
    assert "bold" in str(a._diag_title.cget("font")), a._diag_title.cget("font")
    assert a._diag_hint.cget("text") == "（点击收起）"   # 默认展开
    a.toggle_diag()
    assert a._diag_arrow.cget("text") == "▸"
    assert a._diag_hint.cget("text") == "（点击展开）"
    a.toggle_diag()
    assert a._diag_arrow.cget("text") == "▾"
    assert a._diag_hint.cget("text") == "（点击收起）"

    # 预设里的分组标题也算标题，不能只有卡片标题加粗
    def _all_labels(widget):
        for child in widget.winfo_children():
            if isinstance(child, tk.Label):
                yield child
            yield from _all_labels(child)

    groups = [w for w in _all_labels(a.root)
              if w.cget("text") in ("常规网络", "弱网环境", "极端环境")]
    assert groups
    for w in groups:
        assert "bold" in str(w.cget("font")), (w.cget("text"), w.cget("font"))


def _assert_centered(a, win, anchor=None):
    """弹窗必须既 transient 到 anchor，又居中压在其上（不能丢到屏幕角落）。"""
    anchor = anchor or a.root
    win.update_idletasks()
    anchor.update_idletasks()
    pos = win.geometry().split("+")[1:]
    x, y = int(pos[0]), int(pos[1])
    w = win.winfo_reqwidth() if win.winfo_width() <= 1 else win.winfo_width()
    h = win.winfo_reqheight() if win.winfo_height() <= 1 else win.winfo_height()
    ax, ay = anchor.winfo_rootx(), anchor.winfo_rooty()
    aw, ah = anchor.winfo_width(), anchor.winfo_height()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    cx = max(0, min(ax + (aw - w) // 2, sw - w))
    cy = max(0, min(ay + (ah - h) // 2, sh - h))
    assert str(win.wm_transient()) == str(anchor), (win.title(), "transient 不对")
    assert abs(x - cx) <= 4, (win.title(), x, cx, ax, aw, w)
    assert abs(y - cy) <= 4, (win.title(), y, cy, ay, ah, h)


def test_secondary_windows_center_on_main(app):
    """所有二级弹窗都必须居中压在主窗口之上，不许被系统丢到屏幕左上角。

    回归「Wi-Fi 手动代理」说明窗：只设 transient 不设坐标，Windows 会把新
    Toplevel 放到 (0,0) 附近，用户从右栏点开却要跑到左上角去找。
    """
    a, root = app
    a._usb_wifi_help()
    tops = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
    assert tops
    _assert_centered(a, tops[-1])
    tops[-1].destroy()

    a.open_chart()
    _assert_centered(a, a._chart_win)
    a.close_chart()
    a.open_rules()
    _assert_centered(a, a.rules_win)
    a.close_rules()
    a.open_scope()
    _assert_centered(a, a.scope_win)
    a.close_scope(force=True)
    a.open_share()
    _assert_centered(a, a.share_win)
    a.close_share()
    a.open_preset_notes()
    _assert_centered(a, a.notes_win)
    a.close_preset_notes()
    a.show_shortcuts()
    _assert_centered(a, a.keys_win)
    a.close_shortcuts()
    a.open_combo_editor()
    _assert_centered(a, a.combo_win)
    a.close_combo_editor()
    a.open_config_tpl()
    _assert_centered(a, a.tpl_win)
    a.close_config_tpl()


def test_all_secondary_windows_use_center_popup():
    """源码契约：每个二级弹窗（含新增入口）都必须经过 center_popup 居中。

    真实 Tk 用例逐条点开会随弹窗数量线性增长；这条守卫保证任何新增 Toplevel
    要么调用 center_popup，要么显式登记为已知例外（如全屏/拖拽浮层），不会静默漏掉。
    """
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    files = list((root / "gui").glob("*.py")) + [root / "weaknet_gui.py"]
    # 已知不走 center_popup 的 Toplevel（若有，在此登记并说明）
    known_exempt = set()
    found = []
    for p in files:
        src = p.read_text(encoding="utf-8")
        if "tk.Toplevel(" not in src:
            continue
        assert "center_popup(" in src, "%s 建了 Toplevel 却没居中" % p.name
        found.append(p.name)
    assert {"chart.py", "comboeditor.py", "configtpl.py", "notes.py",
            "rules.py", "scope.py", "share.py", "usb.py", "weaknet_gui.py"} <= set(found)
    assert not known_exempt


def test_combo_notes_centers_on_editor(app):
    """从组合编辑器点开的说明窗，应居中压在编辑器上而非主窗口或屏幕角落。"""
    a, root = app
    root.geometry("+-3000+-3000")
    root.deiconify()                 # 临时映射，让编辑器有真实尺寸可作 anchor
    try:
        a.open_combo_editor()
        a.combo_win.geometry("700x520")
        a.combo_win.update_idletasks()
        a.open_combo_notes(a.combo_win)
        _assert_centered(a, a.combo_notes_win, a.combo_win)
        a.close_combo_notes()
        a.close_combo_editor()
    finally:
        root.withdraw()
