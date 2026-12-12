# -*- coding: utf-8 -*-
"""主题层探针（只由 tests/test_gui_theme.py 以子进程调用，带 WEAKNET_THEME=dark）。

为什么必须换进程
----------------
`gui_theme.DARK` 是 **import 时**算出来的模块常量：深色配色表、`_apply_theme`
里那四十条 option 默认值、ttk 的 clam 主题，全都只在它为 True 时执行。同一个
进程里改完环境变量再 import 已经晚了，所以深色那份观察只能另起一个进程、带着
`WEAKNET_THEME=dark` 启动。

浅色那一半由 `_gui_callbacks_probe.py` 顺带覆盖（它不设环境变量，建窗时
`_apply_theme` 走提前返回、`_scrollbar` 走 tk.Scrollbar）。

为什么把判定优先级逐条跑一遍
----------------------------
`_detect_dark` 的输入是「环境变量 + 命令行 + 自身路径」三路混合，优先级写在
`weaknet_gui.py` 的注释里（环境变量 > --theme/--dark > 目录位置）。这种多路
判定最容易在后续改动里被调换顺序，而后果是「随宿主启动时配色突然变白」——
只有打包进宿主才看得见，本地怎么跑都是对的。所以这里把每一路单独喂一遍。

用法：
    python tests/_gui_theme_probe.py <输出.json>
"""
import json
import os
import pathlib
import sys
import tkinter as tk
from tkinter import ttk

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from support import subcov_begin, subcov_end  # noqa: E402

_COV = subcov_begin(ROOT)

from gui import theme as T  # noqa: E402

OFFSCREEN = "+-3200+-3200"
PALETTE = ("BG", "CARD", "LINE", "TEXT", "MUTED", "ACCENT", "ACCENT_D",
           "OK", "WARN", "ERR", "BTN2", "BTN2_HOVER", "FIELD", "CHIP", "SELECT")


def detect_with(env=None, argv=None):
    """在指定的环境变量 / 命令行下重算一次判定，跑完把全局状态原样放回。"""
    old_env = os.environ.get("WEAKNET_THEME")
    old_argv = sys.argv[:]
    try:
        if env is None:
            os.environ.pop("WEAKNET_THEME", None)
        else:
            os.environ["WEAKNET_THEME"] = env
        sys.argv = ["weaknet.py"] + list(argv or [])
        return T._detect_dark()
    finally:
        if old_env is None:
            os.environ.pop("WEAKNET_THEME", None)
        else:
            os.environ["WEAKNET_THEME"] = old_env
        sys.argv = old_argv


def main():
    if len(sys.argv) < 2:
        print("用法: python tests/_gui_theme_probe.py <out.json>")
        return 2
    out_path = pathlib.Path(sys.argv[1])

    facts = {"dark": T.DARK,
             "palette": {k: getattr(T, k) for k in PALETTE}}

    facts["detect"] = {
        # 环境变量：认 dark/1/true/yes 与 light/0/false/no，其它值视为没说
        "env_dark": detect_with("dark", []),
        "env_one": detect_with("1", []),
        "env_light": detect_with("light", []),
        "env_no": detect_with("no", []),
        "env_unrecognized": detect_with("purple", []),
        # 命令行两种写法都要认
        "argv_theme_dark": detect_with(None, ["--theme", "dark"]),
        "argv_theme_light": detect_with(None, ["--theme", "light"]),
        "argv_theme_eq_dark": detect_with(None, ["--theme=dark"]),
        "argv_theme_eq_light": detect_with(None, ["--theme=light"]),
        "argv_theme_without_value": detect_with(None, ["--theme"]),
        "argv_dark": detect_with(None, ["--dark"]),
        "argv_light": detect_with(None, ["--light"]),
        # 都没有：看自身路径（探针不在 resources/weaknet 下，应当是浅色）
        "bare": detect_with(None, []),
        # 优先级：环境变量压过命令行
        "env_beats_argv": detect_with("light", ["--dark"]),
    }
    # 目录探测本身炸了也不能挡住启动（探针的 sys.argv[0] 是临时路径）。
    # 环境变量要先清掉：它优先级最高，留着的话根本走不到目录探测这一步。
    real_abspath = os.path.abspath
    old_env = os.environ.pop("WEAKNET_THEME", None)
    try:
        os.path.abspath = lambda p: (_ for _ in ()).throw(OSError("no path"))
        facts["detect"]["path_probe_broken"] = T._detect_dark()
    finally:
        os.path.abspath = real_abspath
        if old_env is not None:
            os.environ["WEAKNET_THEME"] = old_env

    root = tk.Tk()
    root.geometry("240x140%s" % OFFSCREEN)
    try:
        T._apply_theme(root)
        st = ttk.Style(root)
        facts["ttk"] = {
            "theme": st.theme_use(),
            # 这几条只能从「主题里查得到」反证 configure/map 真的生效了
            "combo_field": st.lookup("TCombobox", "fieldbackground"),
            "combo_arrow": st.lookup("TCombobox", "arrowcolor"),
            "spin_field": st.lookup("TSpinbox", "fieldbackground"),
            "vscroll_bg": st.lookup("Vertical.TScrollbar", "background"),
            "hscroll_bg": st.lookup("Horizontal.TScrollbar", "background"),
        }
        # option 数据库：没显式写底色的控件靠这里兜底。这里不能查
        # `root.option_get(...)`（它的匹配规则和真实控件不同，查不到 `*Button.x`
        # 这种以 `*` 开头的模式），直接建一个不设颜色的控件读它**实际解析出来**
        # 的值 —— 这也正是用户看得见的那一层。
        facts["widgets"] = {
            "button_active_bg": str(tk.Button(root, text="x").cget("activebackground")),
            "button_disabled_fg": str(tk.Button(root, text="x").cget("disabledforeground")),
            "entry_bg": str(tk.Entry(root).cget("background")),
            "entry_insert_bg": str(tk.Entry(root).cget("insertbackground")),
            "text_select_bg": str(tk.Text(root).cget("selectbackground")),
            "listbox_bg": str(tk.Listbox(root).cget("background")),
            "scrollbar_trough": str(tk.Scrollbar(root).cget("troughcolor")),
            "check_select": str(tk.Checkbutton(root, text="x").cget("selectcolor")),
        }

        # width 是 tk.Scrollbar 的参数，ttk 的不认：能传进来不报错，说明
        # `_scrollbar` 里的 kw.pop("width") 生效了（否则深色下建滚动条就崩）
        sb = T._scrollbar(root, width=10, command=lambda *a: None)
        facts["scrollbar"] = {"cls": type(sb).__name__,
                             "is_ttk": isinstance(sb, ttk.Scrollbar),
                             "orient": str(sb.cget("orient"))}
        facts["darken_returned"] = T._darken_titlebar(root) is None
        facts["darken_raised"] = False
    except Exception as e:                       # noqa: BLE001
        facts["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        root.destroy()

    out_path.write_text(json.dumps(facts, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    subcov_end(_COV)
    return 0


if __name__ == "__main__":
    sys.exit(main())
