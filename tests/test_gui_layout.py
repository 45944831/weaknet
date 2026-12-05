# -*- coding: utf-8 -*-
"""GUI 布局快照：主窗真的建出来，量每个控件的实际几何，再断言「排得对」。

为什么要有这一层
----------------
现有 GUI 测试（`test_gui_state.py` / `test_gui_text.py`）断言的是**文案与状态**，
完全不碰 tkinter；`_t_combo_gui.py` 那类探针会建窗口，但只读 `cget("text")`。
于是「控件互相压住」「按钮跑到窗口外」「某块被挤成 1px」这类问题一路没人管 ——
它们不影响任何字符串断言，用户却一眼看见。

这里补的就是「像素」这一层，但只断言**不依赖字体度量的性质**：
  * 每个可见控件都落在窗口客户区内（可滚动区按设计允许纵向溢出）；
  * 同一父容器下的兄弟控件不互相重叠；
  * 按钮 / 标签都有文字、有正尺寸；
  * 顶栏在范围卡上面、范围卡在主体上面，左栏在右栏左边；
  * 折叠「连接与本机设置」后诊断控件出现且仍在窗内。

不断言具体像素：不同 DPI / 字体下 852px 会变成 1065px，那种基线一换机器就红，
最后只会被改成 `assert True`。

人工确认用的快照
----------------
每次运行都会把完整几何写成 `_tmp/gui_layout_snapshot.json`；要图的话：

    WN_GUI_SHOT=1 py -3 -m pytest tests/test_gui_layout.py -q

会在 `_tmp/gui_layout_shot.png` 留一张主窗截图（窗口会短暂移到屏幕左上角）。
"""
import asyncio
import json
import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

pytestmark = pytest.mark.integration

# 窗口放到屏幕外：真实映射（Tk 只在 mapped 状态才算几何），但不抢焦点、不闪。
OFFSCREEN = "+-3200+-3200"
WIN_W, WIN_H = 880, 860


def _pump(root, n=8, delay=0.02):
    for _ in range(n):
        root.update()
        time.sleep(delay)


def _rect(w, ox, oy):
    return (w.winfo_rootx() - ox, w.winfo_rooty() - oy,
            w.winfo_width(), w.winfo_height())


def _label(w):
    """给报错信息用的可读路径：类名 + 文字 + 坐标。"""
    txt = ""
    try:
        txt = str(w.cget("text")).replace("\n", " ")[:18]
    except Exception:
        pass
    return "%s(%r)" % (w.winfo_class(), txt) if txt else w.winfo_class()


def _overlap(a, b, tol=1):
    """两个矩形是否真的重叠（容 1px 的相邻误差）。"""
    return (a[0] < b[0] + b[2] - tol and b[0] < a[0] + a[2] - tol and
            a[1] < b[1] + b[3] - tol and b[1] < a[1] + a[3] - tol)


def _visible_children(w):
    out = []
    for c in w.winfo_children():
        try:
            if c.winfo_ismapped() and c.winfo_width() > 1 and c.winfo_height() > 1:
                out.append(c)
        except Exception:
            pass
    return out


def _inside(rect, w, h, tol=2):
    x, y, ww, hh = rect
    return x >= -tol and y >= -tol and x + ww <= w + tol and y + hh <= h + tol


def _walk(w):
    yield w
    for c in w.winfo_children():
        yield from _walk(c)


def _in_scroll_area(widget, root):
    """该控件是否在 Canvas 里（纵向溢出是滚动区设计的一部分，不算越界）。"""
    p = widget.master
    while p is not None and p is not root:
        if p.winfo_class() == "Canvas":
            return True
        p = p.master
    return False


@pytest.fixture(scope="module")
def win():
    """建一次主窗，整个模块共用（App 构造约 0.4s）。

    这里改的全是**模块级/类级**的东西（messagebox、App 的方法、W.G 的存档引用），
    必须用 MonkeyPatch 逐条 undo：直接赋值会漏到后面的用例里 —— 第一版就是这么
    写的，结果 `test_unit_update.py::test_startup_checks_only_once` 拿到一个
    被换成 lambda 的 `_queue_update_check`，全量跑必红、单跑必绿。
    """
    import weaknet as W
    import weaknet_gui as GUI

    mp = pytest.MonkeyPatch()
    tmp = Path(os.environ.get("PYTEST_TMPDIR") or ROOT / "_tmp")
    store = tmp / "gui_layout_presets.json"
    if store.exists():
        store.unlink()
    mp.setattr(W, "_PRESET_FILES", [store])
    mp.setattr(W.G, "user_presets", None)
    mp.setattr(W.G, "combos", None)

    # 模态框会把人卡在无人值守的窗口上；启动后的两件后台事（adb / 查更新）都不该进测试
    mp.setattr(GUI.messagebox, "showinfo", lambda *a, **k: None)
    mp.setattr(GUI.messagebox, "showerror", lambda *a, **k: None)
    mp.setattr(GUI.messagebox, "askyesno", lambda *a, **k: True)
    mp.setattr(GUI.App, "_queue_update_check", lambda self: None)
    mp.setattr(GUI.App, "usb_refresh", lambda self, **k: None)

    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    root = tk.Tk()
    root.geometry("%dx%d%s" % (WIN_W, WIN_H, OFFSCREEN))
    app = GUI.App(root, loop, 18999)
    _pump(root, 12)
    try:
        yield app, root
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        try:
            loop.call_soon_threadsafe(loop.stop)
        except Exception:
            pass
        mp.undo()


def _snapshot(app, root):
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    items = []
    for w in _walk(root):
        try:
            if not w.winfo_ismapped():
                continue
        except Exception:
            continue
        items.append({
            "class": w.winfo_class(),
            "text": (str(w.cget("text"))[:40] if w.winfo_class() in
                     ("Label", "Button") else ""),
            "rect": list(_rect(w, ox, oy)),
        })
    data = {"window": [root.winfo_width(), root.winfo_height()],
            "widgets": items}
    try:
        out = ROOT / "_tmp" / "gui_layout_snapshot.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    except Exception:
        pass
    return data


# ---------------------------------------------------------------- 断言

def test_key_regions_are_inside_window_and_ordered(win):
    """顶栏 → 接管范围 → 主体；左栏在右栏左边，主按钮在顶栏里。"""
    app, root = win
    w, h = root.winfo_width(), root.winfo_height()
    assert (w, h) == (WIN_W, WIN_H), "窗口尺寸不是设定值：%dx%d" % (w, h)

    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    header = app.lab_proxy.master.master            # diag → top(CARD)
    scope = app.lab_scope
    body = app.col_left.master.master.master        # canvas→wrap→body
    rh = _rect(header, ox, oy)
    rs = _rect(scope, ox, oy)
    rb = _rect(body, ox, oy)
    assert _inside(rh, w, h), "顶栏越界：%s" % (rh,)
    assert _inside(rb, w, h), "主体越界：%s" % (rb,)
    assert rh[1] + rh[3] <= rs[1] + 1, "顶栏没有压在范围卡上方：%s vs %s" % (rh, rs)
    assert rs[1] + rs[3] <= rb[1] + 1, "范围卡没有压在主体上方：%s vs %s" % (rs, rb)

    left = _rect(app.col_left.master.master, ox, oy)   # left_wrap
    right = _rect(app.col_right, ox, oy)
    assert left[0] + left[2] <= right[0] + 1, "左栏与右栏重叠：%s vs %s" % (left, right)
    assert right[2] >= 240, "右栏（日志）被挤窄了：%d" % right[2]
    assert rb[3] >= 300, "主体高度被挤没了：%d" % rb[3]

    br = _rect(app.btn_run, ox, oy)
    assert _inside(br, w, h), "限速总开关不在窗口内：%s" % (br,)
    assert br[2] >= 80 and br[3] >= 28, "限速总开关太小：%s" % (br,)
    assert "限速" in str(app.btn_run.cget("text"))


def test_no_sibling_widgets_overlap(win):
    """同一父容器下的兄弟控件不得互相压住。

    滚动区（Canvas 内部）单独排除：那里的内容是「一张比视口高的长图」，
    与视口重叠是设计，不是 bug。
    """
    app, root = win
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    bad = []
    for parent in _walk(root):
        kids = _visible_children(parent)
        if len(kids) < 2:
            continue
        rects = [(k, _rect(k, ox, oy)) for k in kids]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, ra = rects[i]
                b, rb = rects[j]
                if _overlap(ra, rb):
                    bad.append("%s 内：%s@%s 压住 %s@%s" % (
                        _label(parent), _label(a), ra[:2], _label(b), rb[:2]))
    assert not bad, "控件重叠 %d 处：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_visible_widgets_stay_inside_window(win):
    """除滚动区内容外，所有可见控件都在客户区内（不越右边界、不越下边界）。"""
    app, root = win
    w, h = root.winfo_width(), root.winfo_height()
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    bad = []
    for node in _walk(root):
        try:
            if not node.winfo_ismapped():
                continue
        except Exception:
            continue
        if node is root or _in_scroll_area(node, root):
            continue
        r = _rect(node, ox, oy)
        if r[2] <= 1 or r[3] <= 1:
            continue
        if not _inside(r, w, h):
            bad.append("%s @%s %dx%d" % (_label(node), r[:2], r[2], r[3]))
    assert not bad, "越界控件 %d 个：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_children_stay_within_parent(win):
    """子控件不得溢出父容器。

    这条抓的是「文字变长把控件顶出卡片」那类问题：兄弟之间可能并不重叠
    （各自在自己父容器里排得好好的），但其中一个已经溢出到卡片外面去了。
    滚动区（Canvas 里的长图）按设计比视口高，排除。
    """
    app, root = win
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    bad = []
    for node in _walk(root):
        if node is root or not node.winfo_ismapped() or _in_scroll_area(node, root):
            continue
        parent = node.master
        if parent is None or parent is root:
            continue
        rn = _rect(node, ox, oy)
        if rn[2] <= 1 or rn[3] <= 1:
            continue
        rp = _rect(parent, ox, oy)
        if (rn[0] < rp[0] - 2 or rn[1] < rp[1] - 2 or
                rn[0] + rn[2] > rp[0] + rp[2] + 2 or
                rn[1] + rn[3] > rp[1] + rp[3] + 2):
            bad.append("%s@%s 溢出 %s@%s" % (
                _label(node), rn, _label(parent), rp))
    assert not bad, "溢出父容器的控件 %d 个：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_buttons_have_text_and_usable_size(win):
    """可见按钮必须有文字、尺寸够点。空文字按钮是「图标没加载出来」的典型症状。"""
    app, root = win
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    bad = []
    count = 0
    for node in _walk(root):
        if node.winfo_class() != "Button":
            continue
        try:
            if not node.winfo_ismapped():
                continue
        except Exception:
            continue
        count += 1
        r = _rect(node, ox, oy)
        txt = str(node.cget("text")).strip()
        if not txt:
            bad.append("空文字按钮 @%s" % (r[:2],))
        if r[2] < 24 or r[3] < 18:
            bad.append("按钮过小 %r %dx%d" % (txt, r[2], r[3]))
    assert count >= 15, "可见按钮只有 %d 个，界面大概没建全" % count
    assert not bad, "按钮异常：\n  %s" % "\n  ".join(bad[:12])


def test_preset_buttons_do_not_overlap_each_other(win):
    """预设按钮是最容易挤成一团的地方（名字长短不一 + 自动换行）。"""
    app, root = win
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    btns = [b for b in app.preset_btns.values() if b.winfo_ismapped()]
    assert len(btns) >= 10, "预设按钮只有 %d 个" % len(btns)
    rects = [(_label(b), _rect(b, ox, oy)) for b in btns]
    bad = []
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            if _overlap(rects[i][1], rects[j][1]):
                bad.append("%s 压住 %s" % (rects[i][0], rects[j][0]))
    assert not bad, "预设按钮重叠 %d 处：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_expanding_diag_keeps_layout_sane(win):
    """展开「连接与本机设置」后：诊断控件出现、仍在窗内、且不压住统计行。"""
    app, root = win
    w, h = root.winfo_width(), root.winfo_height()
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    try:
        assert not app.lab_proxy.winfo_ismapped(), "诊断区默认应当是收起的"
        app.toggle_diag()
        _pump(root, 10)
        assert app.lab_proxy.winfo_ismapped(), "展开后代理地址没出现"
        assert "127.0.0.1:" in str(app.lab_proxy.cget("text"))
        assert "控制接口" in str(app.lab_ctrl.cget("text"))

        for name in ("lab_proxy", "lab_ctrl", "btn_sys", "btn_lan"):
            node = getattr(app, name)
            r = _rect(node, ox, oy)
            assert _inside(r, w, h), "%s 展开后越界：%s" % (name, r)
        # 诊断区（含两个按钮）必须在统计行上方，不能被统计行盖住
        diag_bottom = _rect(app.btn_sys, ox, oy)[1] + _rect(app.btn_sys, ox, oy)[3]
        stat_top = _rect(app.stat["scene"], ox, oy)[1]
        assert diag_bottom <= stat_top + 1, \
            "诊断按钮压到统计行：按钮底 %d / 统计顶 %d" % (diag_bottom, stat_top)
    finally:
        if app.lab_proxy.winfo_ismapped():
            app.toggle_diag()
            _pump(root, 6)


def test_snapshot_is_written_for_human_review(win):
    """快照落盘：几何 JSON 每次都写，截图只在 WN_GUI_SHOT=1 时抓。"""
    app, root = win
    data = _snapshot(app, root)
    assert data["window"] == [WIN_W, WIN_H]
    assert len(data["widgets"]) >= 40, "可见控件只有 %d 个" % len(data["widgets"])
    assert (ROOT / "_tmp" / "gui_layout_snapshot.json").exists()

    if os.environ.get("WN_GUI_SHOT") != "1":
        pytest.skip("要截图请设 WN_GUI_SHOT=1")

    from PIL import ImageGrab
    root.geometry("%dx%d+0+0" % (WIN_W, WIN_H))
    root.lift()
    root.attributes("-topmost", True)
    _pump(root, 12, 0.05)
    x, y = root.winfo_rootx(), root.winfo_rooty()
    img = ImageGrab.grab(bbox=(x, y, x + WIN_W, y + WIN_H))
    out = ROOT / "_tmp" / "gui_layout_shot.png"
    img.save(out)
    root.attributes("-topmost", False)
    root.geometry("%dx%d%s" % (WIN_W, WIN_H, OFFSCREEN))
    assert out.exists() and out.stat().st_size > 8000, "截图太小，可能是全白"
