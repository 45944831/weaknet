"""
WeakNet —— App 弱网测试工具（桌面 GUI 版）

用 tkinter 写的原生窗口界面，不依赖任何第三方库。
GUI 通过 weaknet.py 提供的引擎与 HTTP 控制接口工作：界面线程负责显示，后台线程跑 asyncio 服务（网页控制台已下线，不要找前端代码）。

用法：
    python weaknet_gui.py [--proxy-port 8888] [--ctrl-port 8899]
    python weaknet_gui.py --headless [--ready-file 路径]   # 只跑引擎，界面由宿主进程（Perfara）驱动
打包（--icon 写 EXE 文件图标；窗口图标由本文件内嵌的 base64 提供，见 _apply_window_icon）：
    python -m PyInstaller --onefile --windowed --clean --noconfirm --name WeakNet \\
        --icon assets/weaknet.ico --distpath . --workpath _build_gui \\
        --specpath _build_gui weaknet_gui.py
"""

import argparse
import asyncio
import atexit
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import weakref
import webbrowser
from tkinter import filedialog, messagebox

# 以 --windowed 打包时没有控制台，sys.stdout / sys.stderr 为 None。
# 必须给它们一个去处，否则任何 print / traceback 输出都会异常导致闪退。
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import weaknet as W
import update_check as UC

# 由 main() 在解析完参数后置位：无窗口模式下出错不能弹 messagebox（没人点，宿主会一直等）
_HEADLESS = False

# _set() 的「缓存里没有这个选项」哨兵：不能用 None，None 是合法的选项值
_UNSET = object()

# 窗口/任务栏图标：与 assets/weaknet.ico、APK 的 launcher 图标是同一套图形
# （图形与配色由 assets/make_icon.py 生成，改那边再重跑即可）。
# EXE 的**文件**图标由 PyInstaller --icon 写进资源，但 Tk 会给窗口挂自己的羽毛图标，
# 所以这里再显式设一次。图片以 base64 内嵌：单文件打包不必额外带资源，也不会因为
# 解压目录变化而找不到文件。
_ICON_PNG_B64 = (
    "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"
    "AABJRU5ErkJggg=="
)


def _apply_window_icon(root):
    """给主窗口装图标，并设为之后所有二级窗口的默认图标。"""
    try:
        img = tk.PhotoImage(data=_ICON_PNG_B64)
        root.iconphoto(True, img)   # default=True：之后 new 出来的 Toplevel 都跟着用
        root._wn_icon = img         # 必须留引用，被 GC 回收后图标会变空白
    except Exception:
        pass                        # 图标只是门面，任何异常都不能挡住启动

# ---------------------------------------------------------------- 主题
#
# 宿主（Perfara 采集端）是深色界面。随包拉起的 WeakNet 必须跟着深色，
# 否则二级窗口一眼就不像同一个产品；独立运行（发布包/源码直跑）保持原浅色。
# 判定优先级：环境变量 WEAKNET_THEME > --theme dark / --dark > 目录位置
# （<...>/resources/weaknet/ 是宿主打包后的固定布局，独立发布包不会长这样）。
# ---------------------------------------------------------------- 主题层
# 配色 / 字体 / 标题栏 / ttk 主题在 gui/theme.py：面板模块要独立成文件，
# 不能被主模块反向 import（会循环）。这里显式导入，名字保持不变。
from gui.theme import (BG, CARD, TEXT, MUTED, ACCENT, ERR,  # noqa: F401  # ERR 供测试引入
                       OK, WARN, BTN2, FIELD, FONT, FONT_B, _darken_titlebar,
                       _scrollbar, _apply_theme)
from gui.notes import NotesMixin
from gui.scope import ScopeMixin
from gui.share import ShareMixin
from gui.usb import UsbMixin
from gui.rules import RulesMixin
from gui.chart import ChartMixin
from gui.leftcol import LeftColMixin
from gui.header import HeaderMixin
from gui.presets import PresetsMixin
from gui.comboeditor import ComboEditorMixin
from gui.actionbar import ActionBarMixin
# ---------------------------------------------------------------- 纯文本层已拆出
# 说明小窗排版常量 / 参数摘要 / 格式化函数在 gui/text.py：它们不依赖 App 状态，
# 单独成模块后可以直接跑单测（tests/test_gui_text.py），也把主文件从 3,616 行
# 降下来。这里用显式导入而不是 import *，避免把 tk / weaknet 悄悄带进命名空间。
from gui.text import (SHORT, FIELDS, fmt_rate, fmt_bytes, summarize,  # noqa: F401
                      detail, parse_custom_fields, _cap_name_var)
# 视图模型层：refresh 里「该显示什么」是纯函数，这里只负责「怎么改控件」。
# 纯逻辑单独成模块后可以脱离 Tk 单测（tests/test_gui_state.py）。
from gui import state as S
# 键盘快捷键规格：按什么键 → 触发哪个动作，纯数据可单测。
from gui import keys as K
# 刷新帧统计：口径与 Android FrameStats 一致，纯逻辑可单测。
from gui import perf as P
# 测试报告：把状态快照渲染成开发可读的 Markdown，纯逻辑可单测。
import report_gen as R

class App(LeftColMixin, HeaderMixin, PresetsMixin, ComboEditorMixin, ActionBarMixin,
          NotesMixin, ScopeMixin, ShareMixin, UsbMixin, RulesMixin, ChartMixin):


    def __init__(self, root, loop, ctrl_port):
        """构建主窗口：运行时状态 → 窗口外框 → 分区布局 → 延迟启动任务。

        拆成四段不是为缩行，而是让「状态初始化」「Tk 布局」「启动后任务」各自
        可单独阅读；调用顺序仍是原顺序，行为不变。
        """
        self._init_runtime_state(root, loop, ctrl_port)
        self._init_window(root)
        self._build_layout(root)
        self._schedule_startup(root)

    def _init_runtime_state(self, root, loop, ctrl_port):
        """初始化窗口引用、引用缓存与后台结果队列。"""
        self.root = root
        self.loop = loop
        self.ctrl_port = ctrl_port
        self.preset_btns = {}
        self.vars = {}
        self._last = (time.time(), W.G.bytes_down, W.G.bytes_up)
        self._rate = (0.0, 0.0)
        # 控件上次下发的选项缓存（weakref：按钮重建后旧条目自动消失）
        self._wcache = weakref.WeakKeyDictionary()
        self._frames = None                   # 刷新耗时统计，首次 refresh 时创建
        self._ev_seq = -1
        self._closing = False
        self.share_win = None                 # 环境共享二级窗口，None = 当前未打开
        self.share_after = None               # 窗口内的定时刷新（关闭时要取消）
        self.notes_win = None                 # 场景说明二级窗口
        self.notes_txt = None                 # 场景说明的正文控件（切场景时重画）
        self._notes_key = None                # 上次画的时候选中的场景
        self.param_win = None                 # 单个参数的「！」说明小窗
        self._param_key = None                # 小窗当前讲的是哪个参数
        self.param_btns = {}                  # 参数 key -> 「！」按钮
        self.combo_win = None                 # 弱网组合编辑窗口，None = 当前未打开
        self._combo_rows = []                 # 编辑器里的每一行（场景 + 分/秒）
        self._combo_editing = None            # 正在编辑的组合 id（新建为 None）
        self.combo_notes_win = None           # 组合说明二级窗口（组合区的「！」）
        self.combo_notes_txt = None           # 组合说明的正文控件
        # USB 手机弱网：adb 命令最长 20 秒，一律丢后台线程，
        # 结果经这个队列回到主线程（tkinter 不是线程安全的，绝不能在子线程里直接碰控件）
        self.usb_q = queue.Queue()
        # GitHub 新版本检查同理：查完只往队列里丢结果，控件由 refresh() 在主线程改
        self.update_q = queue.Queue()
        self._update_state = None          # 启动那一次 check() 的结果，None = 还没查/查失败
        self._update_done = False          # 每次启动只查一次，运行中不再复查

    def _init_window(self, root):
        """设置标题、主题、图标和自适应尺寸。"""
        root.title("WeakNet %s —— App 弱网测试工具" % W.VERSION)
        _apply_window_icon(root)
        root.configure(bg=BG)
        _apply_theme(root)
        _darken_titlebar(root)
        # 二级窗口（接管范围 / 场景说明 / 编辑组合…）各自有系统标题栏，
        # 一律在首次显示时补一次深色，不用逐个窗口调用。
        root.bind_all("<Map>", lambda e: _darken_titlebar(e.widget.winfo_toplevel()), add="+")
        # 按屏幕自适应窗口高度并居中，避免小屏幕上底部内容被任务栏/屏幕边缘裁掉
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        wh = min(860, sh - 90)
        root.geometry(f"880x{wh}+{max(0, (sw - 880) // 2)}+{max(0, (sh - 60 - wh) // 2)}")
        # 最小高度不再卡在 780：左栏现在能滚动，窗口做矮一点也能把参数全部翻到。
        # 但也不能压太低 —— 右栏是「USB 卡（约 220px，不可压缩）+ 日志（吃剩余）」，
        # 窗口矮到 620 时 body 只剩 281px，日志会被挤成 1px 完全看不见。
        # 700 是让日志至少还剩 4~5 行的下限。
        root.minsize(820, min(700, sh - 120))

    def _build_layout(self, root):
        """搭出顶部通栏、可滚动左栏和定宽右栏。"""
        self._build_header()
        # 接管范围通栏放在最顶部：它是「这次测谁」的开关，范围不对下面所有参数都白调，
        # 塞在下面的分区里要滚动才看得到，容易测完才发现接管的不是目标程序。
        self._build_scope()
        # 下方分区：左边是要动手的设置（场景预设 / 自定义参数），右边是只看不动的日志。
        # 右栏固定宽度：日志按行显示，太宽反而每行都剩一大截空白。
        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True)
        # 左栏放进可滚动容器。预设 + 自定义参数两张卡叠起来约 780px 高，而窗口
        # 在小屏上留给 body 的只有 400 出头 —— 原来这里是裸 Frame，没有滚动条，
        # 底部几个参数（断网间隔 / 断网时长 / 保存栏）被窗口下边缘直接裁掉，
        # 滚轮和拖拽都翻不出来，用户看到的就是「参数显示不全、没法下滑」。
        left_wrap = tk.Frame(body, bg=BG)
        left_wrap.pack(side="left", fill="both", expand=True)
        self._left_sb_busy = False
        self.left_canvas = tk.Canvas(left_wrap, bg=BG, bd=0, highlightthickness=0,
                                     takefocus=0, yscrollincrement=1)
        self.left_sb = _scrollbar(left_wrap, orient="vertical", width=12,
                                    command=self.left_canvas.yview)
        self.left_canvas.configure(yscrollcommand=self._left_scroll_set)
        self.left_canvas.pack(side="left", fill="both", expand=True)
        self.left_sb.pack(side="right", fill="y")
        self.col_left = tk.Frame(self.left_canvas, bg=BG)
        self.left_win = self.left_canvas.create_window((0, 0), window=self.col_left,
                                                       anchor="nw")
        self.col_left.bind("<Configure>", self._left_inner_resize)
        self.left_canvas.bind("<Configure>", self._left_canvas_resize)
        # 滚轮：用 bind_all 是因为左栏里的控件是动态生成的（预设按钮、自定义场景
        # 每次刷新都重画），逐个绑定会漏。bind_all 在控件自身的绑定之后才触发，
        # 处理前先看事件源是不是左栏的后代，右栏日志和范围列表的滚动不受影响。
        self.left_canvas.bind_all("<MouseWheel>", self._left_wheel, add="+")
        self.col_right = tk.Frame(body, bg=BG, width=340)
        self.col_right.pack(side="left", fill="y")
        # 锁住宽度，窗口变宽时只让左栏长。高度也要锁：右栏两卡按权重分高度，
        # 若跟着子控件请求膨胀，窗口一矮就会把日志挤出可视区。
        self.col_right.pack_propagate(False)
        self.col_right.grid_propagate(False)
        # 右栏上下两卡按权重分高度：日志拿剩余，但 USB 卡必须有下限。
        # 不能像以前那样靠 pack 顺序「先到先得」——字体放大后 USB 卡请求高度
        # 会涨到超过整栏可用高度，pack 就把最后那个（日志）压成 1px 甚至不映射，
        # 用户看到的是「事件日志」只剩一条缝（CI 1024x768 runner 实测 9px）。
        self.col_right.grid_rowconfigure(0, weight=0,
                                         minsize=self._right_usb_min())
        self.col_right.grid_rowconfigure(1, weight=1)
        self.col_right.grid_columnconfigure(0, weight=1)
        # 高度一变就重算两卡怎么分（窗口拉高/拉矮、系统字体改大都会走到这里）。
        self.col_right.bind("<Configure>", self._right_reflow, add="+")
        self._build_presets()
        self._build_custom()
        self._build_usb()        # 右栏：手机是一路独立动作（刷新→连→断），与左栏的参数区分开
        self._build_log()        # 右栏：日志吃掉剩下的高度

    def _schedule_startup(self, root):
        """注册关闭协议、快捷键与延迟任务（设备列表、版本检查）。"""
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._bind_shortcuts()
        self.refresh()
        # 开着界面就先把设备列出来：插上手机进来看一眼就知道有没有被认到。
        # 用 quiet —— 没装 adb 是很常见的情况，启动时弹窗只会打扰人
        root.after(600, lambda: self.usb_refresh(quiet=True))
        # 版本号更新提示：本次启动只查这一次，运行中不再复查（不轮询、点标签也不重查）。
        # 等窗口稳定后再查，别跟启动阶段的端口/USB 初始化抢时间；
        # 查不到（断网、GitHub 限流）就安安静静保持灰色，不弹任何窗。
        root.after(1500, self._queue_update_check)

    def _bind_shortcuts(self):
        """把规格表里的快捷键绑到全局（bind_all：焦点在哪个控件都能触发）。

        守卫放在 _shortcut() 里统一做，不在每条 lambda 里重复：
        * 焦点在输入框时不劫持，否则打字时按 Ctrl+A/C/V 会被抢走；
        * 有二级窗口（说明 / 共享 / 组合编辑器…）打开时不触发主窗动作；
        * 正在关闭时不再响应。
        """
        for seq, action, _shown, _desc in K.SHORTCUTS:
            self.root.bind_all(seq, lambda _e, a=action: self._shortcut(a))

    def _any_dialog_open(self):
        """是否有模态/二级窗口正开着（这些窗口自己处理按键，主窗快捷键让路）。"""
        for name in ("notes_win", "param_win", "scope_win", "share_win",
                     "combo_win", "combo_notes_win", "keys_win"):
            win = getattr(self, name, None)
            try:
                if win is not None and win.winfo_exists() and win.winfo_viewable():
                    return True
            except Exception:
                pass
        return False

    def _shortcut(self, action):
        """统一快捷键入口：过守卫后才调用对应动作方法。"""
        if getattr(self, "_closing", False) or self._any_dialog_open():
            return
        try:
            focused = self.root.focus_get()
            if focused is not None and K.is_text_widget(focused.winfo_class()):
                return
        except Exception:
            pass
        fn = getattr(self, action, None)
        if callable(fn):
            fn()

    def toggle_diag(self, _event=None):
        """展开 / 收起顶栏的连接与本机设置区（按钮点击与 Ctrl+D 共用）。"""
        if self._diag_body.winfo_manager():
            self._diag_body.pack_forget()
            self._diag_arrow.config(text="▸")
        else:
            # 必须插到统计行之前：diag 在统计行之前创建但从没 pack 过，
            # 直接 pack 会追加到 top 末尾，展开后跑到统计下面、和折叠条分离。
            self._diag_body.pack(fill="x", padx=14, pady=(4, 0),
                                 before=self._stat_row)
            self._diag_arrow.config(text="▾")

    def show_shortcuts(self):
        """快捷键说明窗：让键盘路径可被发现，而不是藏在代码里。"""
        win = getattr(self, "keys_win", None)
        try:
            if win is not None and win.winfo_exists():
                win.lift()
                return
        except Exception:
            pass
        win = tk.Toplevel(self.root)
        win.title("键盘快捷键")
        win.configure(bg=CARD)
        win.resizable(False, False)
        win.transient(self.root)
        tk.Label(win, text="键盘快捷键", font=FONT_B, bg=CARD, fg=TEXT).pack(
            anchor="w", padx=18, pady=(16, 10))
        for shown, desc in K.shortcut_rows():
            row = tk.Frame(win, bg=CARD)
            row.pack(fill="x", padx=18, pady=2)
            key = tk.Label(row, text=shown, font=("Consolas", 10, "bold"),
                           bg=FIELD, fg=ACCENT, width=12, anchor="w", padx=6, pady=3)
            key.pack(side="left")
            tk.Label(row, text=desc, font=FONT, bg=CARD, fg=TEXT,
                     anchor="w").pack(side="left", padx=(10, 0))
        tk.Label(win, text="输入框内打字时不触发；二级窗口打开时不触发。",
                 font=FONT, bg=CARD, fg=MUTED).pack(anchor="w", padx=18,
                                              pady=(12, 0))
        tk.Button(win, text="知道了", font=FONT, bg=BTN2, fg=TEXT,
                  relief="flat", padx=16, pady=5, cursor="hand2",
                  command=self.close_shortcuts).pack(anchor="e", padx=18, pady=(14, 16))
        win.bind("<Escape>", lambda _e: self.close_shortcuts())
        win.protocol("WM_DELETE_WINDOW", self.close_shortcuts)
        self.keys_win = win
        try:                                    # 居中到主窗口上
            self.root.update_idletasks()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            win.geometry("+%d+%d" % (max(0, rx + (rw - 420) // 2),
                                     max(0, ry + (rh - 330) // 2)))
        except Exception:
            pass
        win.deiconify()

    def close_shortcuts(self):
        win = getattr(self, "keys_win", None)
        if win is None:
            return
        try:
            if win.winfo_exists():
                win.destroy()
        finally:
            self.keys_win = None

    def _queue_update_check(self):
        """本次启动唯一的一次后台检查；不阻塞界面，重复调用直接忽略。

        结果只往队列里丢，由 refresh() → _update_pump() 在主线程落到标签上。
        没有定时器、没有点击重查：想看新版本就重启程序。
        """
        if self._closing or self._update_done:
            return
        self._update_done = True

        def worker():
            state = UC.check(W.VERSION)
            try:
                self.update_q.put(state)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _on_version_click(self):
        """有新版本 → 打开该 Release 的下载页；没有 → 打开最新版发布页。"""
        state = self._update_state or {}
        url = state.get("page") if state.get("has_new") else UC.PAGE_LATEST
        try:
            if not webbrowser.open(url):
                raise RuntimeError("no browser")
        except Exception:
            # EXE 无控制台，浏览器起不来时至少让用户看到链接
            messagebox.showinfo("WeakNet 新版本", "请用浏览器打开：\n%s" % url)

    def _build_stats(self):
        pass   # 实时状态已并入顶栏（见 _build_header）

    def export_report(self):
        """把当前状态快照导出成报告（Markdown / HTML / CSV，按扩展名选格式）。

        取数走 W.status_payload()——与 /api/status 同一份口径，不另起一套。
        帧统计是 GUI 独有的，单独从 self._frames 取；没有就写 None，不影响报告。
        写盘失败要弹窗说清楚，不能让「点了没反应」看起来像功能不存在。
        """
        payload = self._run(W.snapshot_status())
        if payload is None:
            return
        frames = self._frames.snapshot() if self._frames is not None else None
        # 报告会被转发给开发/测试甚至贴进 issue，完整 IP 等于把「被测 App
        # 访问了哪些服务」一起交出去。默认脱敏，只有明确选「否」才留原始地址。
        redact = messagebox.askyesnocancel(
            "导出报告",
            "是否对报告中的 IP 地址脱敏？\n\n"
            "「是」（推荐）：末两段显示为 x.x，例如 64.233.x.x，"
            "仍能看出网段与服务商。\n"
            "「否」：保留完整 IP，仅限内部排障使用。")
        if redact is None:          # 取消导出
            return
        initial = R.default_filename()
        path = filedialog.asksaveasfilename(
            title="导出弱网测试报告",
            defaultextension=".md",
            initialfile=initial,
            filetypes=[("Markdown 报告", "*.md"), ("HTML 报告", "*.html"),
                       ("CSV 指标表", "*.csv"), ("文本文件", "*.txt"),
                       ("所有文件", "*.*")])
        if not path:
            return
        try:
            # 按用户选的扩展名选渲染器：.html/.csv 与 Markdown 共用同一份 payload
            # 与统计真源；其它扩展名回退 Markdown，不会「选了 HTML 却写出 Markdown」。
            text = R.build_for_format(
                os.path.splitext(path)[1], payload, param_specs=W.PARAM_SPECS,
                param_notes=W.PARAM_NOTES, frames=frames, redact=redact)
            # newline=""：不让 Python 在 Windows 把 \n 改写成 \r\n，
            # 报告在任意平台 diff / 归档都是同一份字节。
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        except Exception as e:
            messagebox.showerror("导出报告", "保存失败：\n%s\n\n%r" % (path, e))
            return
        # 只记文件名：完整路径含 Windows 用户名，会进 /api/status 的事件环
        # 并随下一份报告导出，等于把本机账号名附送给报告接收方
        W.log_event("export", "已导出测试报告：" + os.path.basename(path))
        if messagebox.askyesno(
                "导出报告",
                "报告已保存：\n%s\n\n是否现在打开？" % path):
            try:
                if sys.platform == "win32":
                    os.startfile(path)
                else:
                    webbrowser.open("file://" + path)
            except Exception as e:
                messagebox.showerror("导出报告", "打开失败：%r" % e)

    def _run(self, coro):
        """在引擎线程的事件循环里执行协程。
        出错必须弹窗提示 —— 否则窗口版（--windowed）没有控制台，用户只会觉得「点了没反应」。"""
        if getattr(self, "_engine_wait", None) is not None or getattr(self, "_closing", False):
            coro.close()
            return None
        async def bounded():
            return await asyncio.wait_for(coro, timeout=10)

        fut = asyncio.run_coroutine_threadsafe(bounded(), self.loop)
        try:
            # 等待的是 Tk 变量，主线程仍处理重绘、窗口事件和定时器。
            # 超时在引擎线程内取消并收尾，不能让失败操作继续在后台悄悄完成。
            ready = tk.BooleanVar(master=self.root, value=False)
            self._engine_wait = (ready, fut)
            started = time.monotonic()
            after_id = None
            def poll():
                nonlocal after_id
                if fut.done() or self._closing or time.monotonic() - started >= 11:
                    ready.set(True)
                else:
                    after_id = self.root.after(10, poll)
            after_id = self.root.after(0, poll)
            self.root.wait_variable(ready)
            if not fut.done():
                fut.cancel()
                if self._closing:
                    return None
                raise TimeoutError("引擎操作超时，已请求取消")
            return fut.result()
        except Exception as e:
            if not fut.done():
                fut.cancel()
            W.log("GUI 操作失败：%r" % e)
            try:
                messagebox.showerror("操作失败", f"{type(e).__name__}: {e}")
            except Exception:
                pass
            return None
        finally:
            self._engine_wait = None
            if 'after_id' in locals() and after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except tk.TclError:
                    pass

    def apply_preset(self, key):
        # "c:<id>" = 弱网组合：选中它就开始按顺序播放若干段场景
        if str(key).startswith(W.COMBO_KEY_PREFIX):
            cid = key[len(W.COMBO_KEY_PREFIX):]
            combo = W.find_combo(cid)
            if combo is None:
                messagebox.showerror("我的弱网组合", "这个组合已不存在，已刷新列表。")
                self.reload_combo()
                return
            playable = W.combo_playable_steps(combo)
            if not playable:
                # 整支组合的场景都被删了：不能开一个什么都不播的播放器
                messagebox.showerror(
                    "我的弱网组合",
                    "「%s」里引用的场景都已不可用（可能已被删除），无法播放。\n\n"
                    "请打开组合编辑器，把这些段换成现有场景后再试。" % combo["name"])
                W.log_event("config", "组合「%s」的场景都已不可用，未播放" % combo["name"])
                self.reload_combo()
                return
            dead = len(combo.get("steps") or []) - len(playable)
            if dead:
                # 部分可用：照播，但要说清楚有几段会被跳过，否则用户会以为全程都测了
                W.log_event("config", "组合「%s」有 %d 段场景已不可用，播放时会跳过"
                            % (combo["name"], dead))
            applied = self._run(W.select_combo(cid))
            name = combo["name"]
            W.log_event("config", ("开始播放组合：" if applied
                                   else "选择组合（未开启限速，未生效）：") + name)
            self.load_current()
            self.refresh()
            return
        # "u:<id>" = 自定义场景：与内置档位走同一条路径，只是名字要从存档里取
        if str(key).startswith("u:"):
            try:
                prof = W.build_user_profile(key)
            except Exception:
                messagebox.showerror("我的自定义", "这条场景已不存在，已刷新列表。")
                self.reload_mine()
                return
            name = prof.get("name") or "自定义"
        else:
            prof = W.build_preset_profile(key)
            name = W.PRESETS[key][0]
        # 点击即生效的前提是弱网已经开着：开着就直接切换，没开则只把这支场景
        # 记下来（不能替用户开始测试，否则流量会在他没点头时被限住）
        applied = self._run(W.select_scene(prof, key))
        W.log_event("config", ("切换场景：" if applied else "选择场景（未开启限速，未生效）：") + name)
        self.load_current()
        self.refresh()

    def apply_custom(self):
        prof = W.default_profile("自定义")
        prof.update(self._read_custom_fields()[0])
        # 与场景按钮 / Java 端 Profile.hasLimits() 用同一套判定：手写字段列表
        # 会漏掉后加的 jitter_ms / loss_up_pct / loss_down_pct / reorder_pct，
        # 用户只填了「下行丢包」却被标成「直连（不限制）」（审计② M5）。
        if not W.has_limits(prof):
            prof["name"] = "直连（不限制）"
        # 与场景按钮同一套规则：弱网开着才真的落到流量上，没开则只记下这组参数
        applied = self._run(W.select_scene(prof, "custom"))
        W.log_event("config", ("应用自定义参数：" if applied
                               else "记下自定义参数（未开启限速，未生效）：") + prof["name"])
        self.refresh()

    def _read_custom_fields(self):
        """读自定义参数输入框；填错的一项保留当前生效值并在行内红字说明。

        绝不静默归零：0 是合法参数，把非法输入当成 0 等于悄悄把用户配好的
        限速改成「直连」，界面上还看不出改过。超出上限同样按填错处理。
        返回 (prof, bad)，bad 为填错的参数标签列表。
        """
        raw = {key: self.vars[key].get() for key, _l, _u, _t in FIELDS}
        prof, bad = parse_custom_fields(raw, W.G.profile)
        for key, _l, _u, _t in FIELDS:
            v = prof[key]
            shown = str(int(v)) if float(v).is_integer() else str(v)
            if shown != raw[key]:
                self.vars[key].set(shown)  # 把回退后的实际值回填，用户看得见
        if hasattr(self, "lab_custom_err"):
            if bad:
                self.lab_custom_err.config(
                    text="填错的参数已保留原值（未生效）：%s。请填 0 到上限之间的数字。"
                         % "、".join(bad))
                if not self.lab_custom_err.winfo_manager():
                    self.lab_custom_err.pack(fill="x", pady=(6, 0), before=self._custom_bar)
            else:
                self.lab_custom_err.pack_forget()
        return prof, bad

    def load_current(self):
        p = W.G.profile
        for key, _l, _u, _t in FIELDS:
            v = p.get(key, 0)
            self.vars[key].set(str(int(v)) if float(v).is_integer() else str(v))

    def _sync_run_btn(self):
        """限速总开关的按钮态：未开启时是实心主按钮（邀请点开），运行中变成浅底的停止。"""
        if not hasattr(self, "btn_run"):
            return
        v = S.run_btn_view(W.G.limit_on)
        self._set(self.btn_run, text=v["text"], bg=self._tone(v["bg"]),
                  fg=self._tone(v["fg"]))

    def _tone(self, tone):
        """语义色调 → 当前主题色值；None 表示这一项不该改颜色。"""
        if tone is None:
            return None
        return {"ok": OK, "warn": WARN, "muted": MUTED, "text": TEXT,
                "accent": ACCENT, "btn2": BTN2, "white": "white"}.get(tone)

    def _set(self, w, **opts):
        """给控件下发选项，但**只下发变化的那些**。

        500ms 一轮是常驻路径，绝大多数轮次的值与上一轮完全相同；Tk 的 config()
        即使写同值也要走一遍选项解析并安排重绘。实测原来每轮无条件下发 20 次，
        等于每分钟 2400 次空转。这里按控件记住上次下发的值，没变就直接返回。

        缓存用 WeakKeyDictionary：预设/自定义/组合按钮每次改动都会重画，
        旧控件被回收后缓存条目自动消失，不会把新控件认成旧的。
        """
        cache = self._wcache.get(w)
        if cache is None:
            cache = {}
            self._wcache[w] = cache
        delta = {k: v for k, v in opts.items() if cache.get(k, _UNSET) != v}
        if not delta:
            return False
        cache.update(delta)
        w.config(**delta)
        return True

    def refresh_header(self):
        try:
            on = W.sysproxy_owned()
        except Exception:
            on = False
        v = S.header_view(W.G.proxy_host, W.G.proxy_port, W.G.lan_ip,
                          self.ctrl_port, on)
        self._set(self.lab_proxy, text=v["proxy"])
        self._set(self.lab_ctrl, text=v["ctrl"])
        self._set(self.btn_lan, text=v["lan_text"])
        self._set(self.btn_sys, text=v["sys_text"],
                  bg=OK if v["sys_on"] else ACCENT)
        try:
            tun_on = W.tun_is_active()
            tun_note = W.tun_scope_note()
        except Exception:
            tun_on, tun_note = False, W.SCOPE_WIN
        self._set(self.btn_tun, text="关闭整机接管（TUN）" if tun_on else "整机接管（TUN）",
                  bg=OK if tun_on else BTN2)
        self._set(self.lab_scope_note, text=tun_note)

    def _paint_selected(self, btns, sel_key, attr):
        """给选中按钮上色；选中项没变就整轮跳过。

        500ms 一轮对每个按钮无条件 config(bg=..., fg=...) 会让 Tk 反复重排
        按钮区，空闲时也在做无用功。按钮重建时调用方需把缓存位重置为 None。
        """
        if getattr(self, attr, None) == sel_key:
            return
        setattr(self, attr, sel_key)
        for key, btn in btns.items():
            btn.config(bg=ACCENT if key == sel_key else BTN2,
                       fg="white" if key == sel_key else TEXT)

    def refresh(self):
        if self._closing:
            return
        _t_frame = time.perf_counter()
        self._usb_pump()      # 后台 adb 的结果在这里回到主线程
        self._update_pump()   # GitHub 新版本检查结果也在主线程落到版本号标签
        g = W.G
        now = time.time()
        dt = now - self._last[0]
        if dt >= 0.4:
            self._rate = ((g.bytes_down - self._last[1]) / dt,
                          (g.bytes_up - self._last[2]) / dt)
            self._last = (now, g.bytes_down, g.bytes_up)
            # 实时曲线采样：与顶栏同源、与刷新同频；窗口没开也采，点开即有历史
            self.chart_sample(self._rate)
            if getattr(self, "_chart_win", None) is not None:
                self.chart_draw()

        self.refresh_header()
        self._sync_run_btn()      # 其它端（控制接口/共享推送）也可能开关了限速
        # 标签跟着选中项走：组合与自定义场景合成一张卡片后，
        # 选中的东西不在当前这一页时用户会以为「没生效」——自动翻到对应的那页
        key = g.preset_key or ""
        if key != getattr(self, "_last_tab_key", None):
            self._last_tab_key = key
            if key.startswith(W.COMBO_KEY_PREFIX):
                self.switch_tab("combo")
            elif key.startswith("u:"):
                self.switch_tab("scene")
        # 每次循环都把标签配色和当前页对齐（幂等），任何路径改过背景都能立刻刷回来
        self._paint_tabs(getattr(self, "cur_tab", "scene"))
        try:
            n = len(W.G.inbox)    # 收到的同名环境，没人管就别让按钮看着平平无奇
            self._set(self.btn_share, text=S.share_view(n))
        except Exception:
            pass
        # 顶栏那颗状态灯说的是「限速有没有在跑」，不是「服务在不在跑」：
        # 启动后默认未开启，此时流量原样直通，必须让用户一眼看出来
        light, light_tone = S.light_view(g.limit_on, g.gate_open)
        self._set(self.dot, text=light, fg=self._tone(light_tone))
        # 未开启限速时 profile 还是直连（选场景不会灌进引擎），
        # 直接显示 profile 的名字会永远是「直连（不限制）」——按 preset_key 显示选中的那支
        scene = S.scene_label(g.profile.get("name", "-"), g.preset_key, g.limit_on,
                              lambda k: W.build_preset_profile(k).get("name", "-"))
        for key, text, tone in S.stats_view(g.conns_total, g.conns_active,
                                            self._rate, g.gate_open, scene):
            if tone is None:
                self._set(self.stat[key], text=text)
            else:
                self._set(self.stat[key], text=text, fg=self._tone(tone))

        self._paint_selected(self.preset_btns, g.preset_key, "_sel_preset")
        # 自定义场景按钮与内置档位同样高亮当前生效的那一个
        self._paint_selected(getattr(self, "mine_btns", {}), g.preset_key, "_sel_mine")
        # 组合按钮同理；下面再同步它的进度行（播放到第几段、还剩多久）
        self._paint_selected(getattr(self, "combo_btns", {}), g.preset_key, "_sel_combo")
        # 场景说明窗口开着时，切场景要同步正文里的「当前选中」标记，
        # 否则窗口里标的是打开那一刻的档位，跟界面上的高亮对不上
        try:
            if self.notes_win is not None and self._notes_key != g.preset_key:
                self._fill_preset_notes()
        except Exception:
            pass

        # 接管范围可能被其它端经控制接口改过，提示行同步显示最新的生效值
        try:
            self._scope_tip()
        except Exception:
            pass
        # 自定义场景同理：另一端新增/删除了就自动重画按钮，删除入口跟着当前场景
        try:
            if ",".join(it["id"] for it in W.get_user_presets()) != self.mine_sig:
                self.reload_mine()
            else:
                self._sync_mine_del()
        except Exception:
            pass
        # 组合同理：别处增删了要重画；没变则只刷播放进度与按钮行
        try:
            if ",".join(c["id"] for c in W.get_combos()) != self.combo_sig:
                self.reload_combo()
            else:
                self._sync_combo_bar()
        except Exception:
            pass

        ev = list(g.events)
        # 用事件序号而不是 len：deque 到 300 条后 len 恒定，界面会从此不再刷新，
        # 看起来像「程序卡住」——实际事件一直在产生
        if g.event_seq != self._ev_seq:
            self._ev_seq = g.event_seq
            self.logbox.configure(state="normal")
            self.logbox.delete("1.0", "end")
            for e in list(ev)[-60:][::-1]:
                self.logbox.insert("end", f"[{e['t']}] {e['msg']}\n")
            self.logbox.configure(state="disabled")

        # 帧统计：间隔包含定时器调度延迟，单帧耗时是本轮 refresh 自身的开销。
        # 每 60 帧（约 30 秒）落一条 perf 日志，长时间卡顿事后能定位到时间点。
        if self._frames is None:
            self._frames = P.FrameStats()
        if self._frames.record(_t_frame * 1000.0,
                              (time.perf_counter() - _t_frame) * 1000.0):
            W.log("[perf] GUI 刷新 " + self._frames.summary())

        self._after_id = self.root.after(500, self.refresh)


def pick_ports(proxy_port, ctrl_port):
    """端口被占用时自动顺延（与 CLI 行为一致）"""
    if not W.can_bind(ctrl_port, "127.0.0.1"):
        if W.is_weaknet_running(ctrl_port):
            return None, None
        # 顺延要避开代理口：控制口先绑、代理口后绑，两者撞上时后绑的那个
        # EADDRINUSE 崩掉，表现是「双击没反应」。CLI 的 main() 也做了同样的
        # 双向排除，两条启动路径必须一致，否则修好了源码跑的 CLI、产品 EXE
        # （走 GUI 这条）却仍然带伤。
        ctrl_port = W.find_free_port(ctrl_port, "127.0.0.1",
                                     exclude=(proxy_port,))
    if not W.can_bind(proxy_port, "127.0.0.1"):
        proxy_port = W.find_free_port(proxy_port, "127.0.0.1",
                                      exclude=(ctrl_port,))
    return proxy_port, ctrl_port


def _announce(tag, payload, ready_file=None):
    """向宿主报告启动结果：stdout 打一行 WEAKNET_<TAG> <json>；给了 --ready-file 再写一份。

    --windowed 打包出来没有控制台（sys.stdout 为 devnull），所以文件通道才是可靠的那条；
    stdout 那条留给源码运行 / 调试。
    """
    line = "WEAKNET_%s %s" % (tag, json.dumps(payload, ensure_ascii=False))
    try:
        print(line, flush=True)
    except Exception:
        pass
    if not ready_file:
        return
    try:
        tmp = ready_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ready_file)
    except Exception:
        pass


def _headless_ready(proxy_port, ctrl_port, ready_file, timeout=20.0):
    """等引擎真正能应答 /api/status 再报告端口 —— 端口顺延后的实际值必须让宿主知道。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if W.is_weaknet_running(ctrl_port):
            _announce("READY", {"status": "ready", "proxy_port": proxy_port,
                                "ctrl_port": ctrl_port, "pid": os.getpid(),
                                "version": getattr(W, "VERSION", "")}, ready_file)
            return True
        time.sleep(0.3)
    _announce("FAILED", {"status": "failed", "reason": "控制接口 %d 未在 %.0f 秒内就绪"
                         % (ctrl_port, timeout), "pid": os.getpid()}, ready_file)
    return False


def main():
    global _HEADLESS
    ap = argparse.ArgumentParser(description="WeakNet")
    ap.add_argument("--proxy-port", type=int, default=8888)
    ap.add_argument("--ctrl-port", type=int, default=8899)
    ap.add_argument("--theme", choices=("light", "dark"), default=None,
                    help="界面配色；默认浅色，随宿主（resources/weaknet）运行时自动深色")
    ap.add_argument("--headless", action="store_true",
                    help="只跑引擎、不建窗口（由宿主进程驱动界面）；就绪后报告实际端口")
    ap.add_argument("--ready-file", default=None,
                    help="把就绪信息写进该文件（无控制台打包时用这个，而不是 stdout）")
    args = ap.parse_args()

    _HEADLESS = bool(args.headless)
    # 日志攒批落盘；GUI 没有 CLI 那条 atexit 链，进程异常退出时最后几秒会丢
    atexit.register(W.flush_logs)

    W.G.lan_ip = W.detect_lan_ip()
    proxy_port, ctrl_port = pick_ports(args.proxy_port, args.ctrl_port)
    if proxy_port is None:
        _announce("ALREADY", {"status": "already", "ctrl_port": args.ctrl_port,
                              "pid": os.getpid(),
                              "version": getattr(W, "VERSION", "")}, args.ready_file)
        if not args.headless:
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo(
                "WeakNet",
                f"已经有一个 WeakNet 实例在运行（控制接口 http://127.0.0.1:{args.ctrl_port}/）。\n\n"
                "本程序不再重复启动，请直接使用已经打开的那个界面。")
            root.destroy()
        return

    ready = threading.Event()
    loop = asyncio.new_event_loop()

    def engine():
        # 端口传 0 时 serve() 会回读系统分配的实际端口写回 G；
        # 回写这两个局部变量，ready 文件 / 界面 / 宿主进程才拿得到真端口。
        nonlocal proxy_port, ctrl_port
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(W.serve("127.0.0.1", proxy_port, ctrl_port))
        except Exception as e:
            W.log("服务启动失败：%r" % e)
            ready.set()
            return
        proxy_port, ctrl_port = W.G.proxy_port, W.G.ctrl_port
        W.log(f"GUI 启动：代理 127.0.0.1:{proxy_port} 控制接口 http://127.0.0.1:{ctrl_port}/")
        ready.set()
        loop.run_forever()

    threading.Thread(target=engine, daemon=True).start()

    # 等引擎线程把 serve() 回读后的真端口写回局部变量。headless 模式以前
    # 直接拿命令行参数去轮询，端口传 0 时永远在轮询 0 —— ready 文件必然
    # 报 failed。两条启动路径都用同一个屏障。
    if not ready.wait(15):
        W.log("服务启动超时")

    if args.headless:
        if not _headless_ready(proxy_port, ctrl_port, args.ready_file):
            raise SystemExit(1)
        # 主线程只负责「活着」：窗口没了，进程不能跟着退，否则宿主一碰接口就断
        threading.Event().wait()
        return

    root = tk.Tk()
    App(root, loop, ctrl_port)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        err = traceback.format_exc()
        W.log(err)
        # 无控制台时 raise 只是静默闪退，改用弹窗把错误报出来；
        # headless 下没人点那个弹窗，宿主只会一直等，所以退化成 stdout + 退出码
        if _HEADLESS:
            sys.exit(1)
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("WeakNet 启动失败", err[-2000:])
            root.destroy()
        except Exception:
            pass
        sys.exit(1)
