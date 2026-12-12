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

# 各分节的实现（按分节注释机械拆出，段体逐字保留）。导入放在这里而不是
# main() 内：拆出的模块要在同一进程里共享 support 的覆盖率开关。
from _gui_cb_sections import (  # noqa: E402
    _sec_00, _sec_01, _sec_02, _sec_03, _sec_04, _sec_05, _sec_06, _sec_07,
    _sec_08, _sec_09, _sec_10, _sec_11, _sec_12, _sec_13, _sec_14, _sec_15,
    _sec_16, _sec_17, _sec_18, _sec_19, _sec_20, _sec_21, _sec_22,
)


class _Ctx:
    """把 main() 的闭包名打包传给各分节。

    只是一个属性容器，没有方法 —— 不在这里加逻辑，避免把「传参」变成
    「又一层抽象」。各段需要什么就取什么，写回什么也是显式的 ctx.xxx = ...
    """

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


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

    import wn_preset as P
    import wn_base as WB  # 日志层已下沉：log() 读的是 wn_base 的全局
    import wn_identity as ID
    import weaknet_gui as GUI
    from gui import notes as gui_notes  # messagebox 打桩要打到它
    from gui import share as gui_share

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="wn_cb_"))
    P._PRESET_FILES = [tmp / "weaknet_presets.json"]
    # _settings_file 已下沉到 wn_identity：它内部裸名调用，打门面改不到
    ID._settings_file = lambda: tmp / "weaknet_settings.json"
    W.LOG_FILE = tmp / "weaknet.log"
    W._LOG_SINK = None
    WB.LOG_FILE = tmp / "weaknet.log"
    WB._LOG_SINK = None
    W.G.user_presets = None
    W.G.combos = None

    dialogs = Dialogs()
    dialogs.install(GUI, gui_notes, gui_share)
    # 「另存为」的输入框是模态的：无人值守时不能等它。返回一个固定名字，
    # 断言里核对的就是这个名字有没有真的落成一支新场景。
    gui_share.simpledialog.askstring = lambda *a, **k: "另存的名字"
    # 启动后台任务不进测量。600ms 的真实 adb 刷新可能与后续同步 USB
    # 桩交错，遗留 usb_busy=True，使结果随 CPU 负载/真实设备而变。
    # 先消费启动定时器，再还原真实刷新方法，后续 USB 步骤仍测产品实现。
    _real_usb_refresh = GUI.App.usb_refresh
    GUI.App.usb_refresh = lambda self, quiet=False: None
    # 原实现留一份：后面有一组步骤专门驱动「查一次 → 落到标签」这条链路。
    _real_queue_update = GUI.App._queue_update_check
    GUI.App._queue_update_check = lambda self: None

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    root = tk.Tk()
    root.geometry("880x860%s" % OFFSCREEN)
    try:
        app = GUI.App(root, loop, 18998)
        pump(root, 80)
    finally:
        GUI.App.usb_refresh = _real_usb_refresh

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

    # 185 个 @step 按分节拆到 _gui_cb_sections/。它们共享同一批闭包名
    # （app / W / GUI / dialogs / root / tmp / step ...），用一个简单对象传递：
    # 每段 run(ctx) 开头把需要的名字从 ctx 取回局部，段体与原文件逐字一致。
    #
    # 为什么必须用 ctx 而不是直接搬：实测 185 个 step 里 175 个引用 app、
    # 75 个引用 W、全部引用 step，段间还有几个变量要传递（good / ADB / UP /
    # _usb_state / _without_adb / Broken），段尾会显式写回 ctx。
    ctx = _Ctx(app=app, W=W, GUI=GUI, dialogs=dialogs, root=root, tmp=tmp,
               out_path=out_path, facts=facts, steps=steps, step=step,
               gui_notes=gui_notes, gui_share=gui_share,
               pump=pump, park=park, tk=tk, Dialogs=Dialogs,
               last_config_events=last_config_events,
               _real_queue_update=_real_queue_update,
               OFFSCREEN=OFFSCREEN, HERE=HERE, ROOT=ROOT)

    # ---- 第 1 段（应用场景）
    _sec_00.run(ctx)

    # ---- 第 2 段（组合编辑器）
    _sec_01.run(ctx)

    # ---- 第 3 段（说明窗）
    _sec_02.run(ctx)

    # ---- 第 4 段（环境共享面板）
    _sec_03.run(ctx)

    # ---- 第 5 段（USB 手机弱网）
    _sec_04.run(ctx)

    # ---- 第 6 段（接管成功与各类失败）
    _sec_05.run(ctx)

    # ---- 第 7 段（断开）
    _sec_06.run(ctx)

    # ---- 第 8 段（退出还原 / 后台队列 / 按钮同步）
    _sec_07.run(ctx)

    # ---- 第 9 段（自定义参数）
    _sec_08.run(ctx)

    # ---- 第 10 段（导出报告）
    _sec_09.run(ctx)

    # ---- 第 11 段（系统代理 / 局域网）
    _sec_10.run(ctx)

    # ---- 第 12 段（限速总开关）
    _sec_11.run(ctx)

    # ---- 第 13 段（接管范围）
    _sec_12.run(ctx)

    # ---- 第 14 段（快捷键守卫）
    _sec_13.run(ctx)

    # ---- 第 15 段（左栏滚动）
    _sec_14.run(ctx)

    # ---- 第 16 段（折叠卡片）
    _sec_15.run(ctx)

    # ---- 第 17 段（自定义场景增删）
    _sec_16.run(ctx)

    # ---- 第 18 段（组合编辑器边界）
    _sec_17.run(ctx)

    # ---- 第 19 段（局域网 / 系统代理（边界））
    _sec_18.run(ctx)

    # ---- 第 20 段（刷新兜底）
    _sec_19.run(ctx)

    # ---- 第 21 段（启动路径（纯函数））
    _sec_20.run(ctx)

    # ---- 第 22 段（各处兜底分支）
    _sec_21.run(ctx)

    # ---- 第 23 段（关窗）
    _sec_22.run(ctx)

    # 收尾三件套留在 main：这是探针的生命周期（落盘 / 停覆盖率 / 销毁窗口），
    # 不属于「关窗」这一段的业务逻辑。顺序不能变：先写 JSON 再停覆盖率。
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
