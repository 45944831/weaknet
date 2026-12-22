# -*- coding: utf-8 -*-
"""GUI 布局测量探针（只由 tests/test_gui_layout.py 以子进程调用）。

为什么要在子进程里建窗口
------------------------
同一进程里先后建两个 Tk 根窗口，在本机的 Python 3.10 + Tcl 8.6 上会**间歇性**
失败：第二次 `tk.Tk()` 报 `couldn't read file "D:/python/tcl/tcl8.6/auto.tcl":
no such file or directory`（该文件其实存在）。而 `test_gui_refresh.py` 恰好把
TclError 当成「没有可用显示」跳过 —— 于是它那 7 个用例会静默消失，覆盖率从
63% 掉到 23%，整套仍然是绿的。

把测量放进子进程后，pytest 进程一行 Tk 代码都不执行，既不会污染别的用例，
也不会被别的用例污染。

用法
----
    python tests/_gui_layout_probe.py <输出.json> [tk_scaling]

第二个参数可选：给 `tk scaling` 设值（1.0 / 1.25 / 1.5 / 2.0 等），用来验
高 DPI / 系统字体放大后布局是否还成立。不传就沿用系统默认，保持老行为。
必须在 Tk 建根窗口之后、App 建控件之前设 —— 控件尺寸按当时的字体度量算。

输出结构（所有坐标都是相对窗口客户区左上角）
--------------------------------------------
    {"window": [w, h],
     "states": {
        "collapsed": {"widgets": [{"id":0,"parent":-1,"cls":"Tk",
                                   "text":"","role":"","scroll":false,
                                   "rect":[x,y,w,h]} ...]},
        "expanded":  {...}}}

`role` 只给断言要用的那几个关键控件打标（btn_run / lab_scope / col_left ...），
其余为空。`parent` 是父控件在数组里的下标（根为 -1），用来判「子控件是否溢出
父容器」；`scroll` 标记该控件是否位于 Canvas 滚动区内（那里纵向溢出是设计）。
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
# 之前启动，否则模块级代码与建窗过程都记不到 —— 那正是这个探针存在的意义。
_COV = subcov_begin(ROOT)

WIN_W = 880
# CI runner 的屏幕只有 1024x768，Tk 会把请求的 860 高夹到约 678。本机屏幕够高时
# 这条路径永远走不到，所以留一个覆盖口：`WN_GUI_H=678` 就能在本地复现 runner
# 的可用高度，不必等推上去才看见红。
WIN_H = int(os.environ.get("WN_GUI_H") or 860)
OFFSCREEN = "+-3200+-3200"

ROLES = (
    "btn_run", "lab_scope", "lab_proxy", "lab_ctrl", "btn_sys", "btn_lan",
    "col_left", "col_right", "left_canvas", "left_sb", "logbox",
)


def pump(root, n=12, delay=0.02):
    for _ in range(n):
        root.update()
        time.sleep(delay)


def walk(root):
    """先序遍历，返回 [(widget, parent_index)]；根的下标是 0。"""
    out = [(root, -1)]

    def rec(w, idx):
        for c in w.winfo_children():
            out.append((c, idx))
            rec(c, len(out) - 1)

    rec(root, 0)
    return out


def snapshot(root, app):
    ox, oy = root.winfo_rootx(), root.winfo_rooty()
    nodes = walk(root)
    index = {id(w): i for i, (w, _p) in enumerate(nodes)}

    roles = {}
    for name in ROLES:
        w = getattr(app, name, None)
        if isinstance(w, tk.Misc):
            roles[id(w)] = name
    # 统计行的「当前场景」值也打个标：它和诊断区按钮的上下关系是被断言的
    scene = (getattr(app, "stat", None) or {}).get("scene")
    if isinstance(scene, tk.Misc):
        roles[id(scene)] = "stat_scene"

    items = []
    for i, (w, pidx) in enumerate(nodes):
        try:
            mapped = bool(w.winfo_ismapped())
        except Exception:
            mapped = False
        if not mapped:
            continue
        # 祖先里有没有 Canvas（滚动区）
        scroll = False
        p = w.master
        while p is not None:
            if p.winfo_class() == "Canvas":
                scroll = True
                break
            p = p.master
        text = ""
        if w.winfo_class() in ("Label", "Button"):
            try:
                text = str(w.cget("text"))[:40]
            except Exception:
                pass
        items.append({
            "id": index[id(w)],
            "parent": pidx,
            "cls": w.winfo_class(),
            "text": text,
            "role": roles.get(id(w), ""),
            "scroll": scroll,
            "rect": [w.winfo_rootx() - ox, w.winfo_rooty() - oy,
                     w.winfo_width(), w.winfo_height()],
        })
    return items


def main():
    if len(sys.argv) < 2:
        print("用法: python tests/_gui_layout_probe.py <out.json>")
        return 2
    out_path = pathlib.Path(sys.argv[1])
    scaling = sys.argv[2] if len(sys.argv) > 2 else None

    import weaknet as W

    import wn_preset as P
    import wn_base as WB  # 日志层已下沉：log() 读的是 wn_base 的全局
    import wn_identity as ID
    import weaknet_gui as GUI

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="wn_layout_"))
    P._PRESET_FILES = [tmp / "weaknet_presets.json"]
    # _settings_file 已下沉到 wn_identity：它内部裸名调用，打门面改不到
    ID._settings_file = lambda: tmp / "weaknet_settings.json"
    W.LOG_FILE = tmp / "weaknet.log"
    W._LOG_SINK = None
    WB.LOG_FILE = tmp / "weaknet.log"
    WB._LOG_SINK = None
    W.G.user_presets = None
    W.G.combos = None
    # 模态框会把人卡在无人值守的窗口上；启动后的两件后台事（adb / 查更新）不进测量
    GUI.messagebox.showinfo = lambda *a, **k: None
    GUI.messagebox.showerror = lambda *a, **k: None
    GUI.messagebox.askyesno = lambda *a, **k: True
    GUI.App._queue_update_check = lambda self: None
    GUI.App.usb_refresh = lambda self, **k: None

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    root = tk.Tk()
    if scaling is not None:
        root.tk.call("tk", "scaling", scaling)
    root.geometry("%dx%d%s" % (WIN_W, WIN_H, OFFSCREEN))
    app = GUI.App(root, loop, 18999)
    # App 会按屏幕重新算一次 geometry/minsize（本机屏幕高，会直接给到 860）。
    # 要复现 runner 的 678 可用高度，必须在这一步之后强行夹下来，否则覆盖无效。
    if os.environ.get("WN_GUI_H"):
        root.minsize(1, 1)
        root.geometry("%dx%d%s" % (WIN_W, WIN_H, OFFSCREEN))
    pump(root)

    # 诊断区自 2026-12-21 起默认展开。按**状态**而非切换顺序采集，
    # 保证 collapsed / expanded 两个键的语义与布局测试的断言一致。
    if app._diag_body.winfo_manager():     # 当前展开 → 先收起
        app.toggle_diag()
    pump(root, 10)
    data = {"window": [root.winfo_width(), root.winfo_height()],
            "states": {"collapsed": {"widgets": snapshot(root, app)}}}

    app.toggle_diag()                      # 展开
    pump(root, 10)
    data["states"]["expanded"] = {"widgets": snapshot(root, app)}
    app.toggle_diag()                      # 回到默认（展开）
    pump(root, 6)

    if os.environ.get("WN_GUI_SHOT") == "1":
        try:
            from PIL import ImageGrab
            root.geometry("%dx%d+0+0" % (WIN_W, WIN_H))
            root.lift()
            root.attributes("-topmost", True)
            pump(root, 12, 0.05)
            x, y = root.winfo_rootx(), root.winfo_rooty()
            img = ImageGrab.grab(bbox=(x, y, x + WIN_W, y + WIN_H))
            img.save(out_path.with_name("gui_layout_shot.png"))
            root.attributes("-topmost", False)
            root.geometry("%dx%d%s" % (WIN_W, WIN_H, OFFSCREEN))
            pump(root, 4)
        except Exception as e:
            data["shot_error"] = str(e)

    out_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    subcov_end(_COV)
    root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
