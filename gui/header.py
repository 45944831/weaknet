# -*- coding: utf-8 -*-
"""顶部通栏与版本更新（从 weaknet_gui.py 拆分的独立面板）

从 `weaknet_gui.py` 的 App 类整段搬出（方法体与原文件逐字一致，只补了 import）。
App 通过多继承复用：面板之间通过 self.X() 互调，MRO 负责解析，不依赖模块级状态。
"""
import tkinter as tk
import queue
import weaknet as W
import i18n_runtime as I18N
from gui.theme import (ACCENT, BTN2, CARD, LINE, TEXT, MUTED, OK, ERR, FONT, FONT_B, FONT_T)
import update_check as UC

# 多语言核心界面示例：默认中文时 t() 恒等返回，界面文案与以前逐字一致；
# 只有显式设 WEAKNET_LANG=en 才把已登记的术语翻成英文，缺词仍回退中文。
TR = I18N.make()

class HeaderMixin:
    """顶部通栏与版本更新。仅供 App 多继承使用，不单独实例化。"""

    def _build_header(self):
        top = tk.Frame(self.root, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        top.pack(fill="x", padx=14, pady=(12, 10))

        head = tk.Frame(top, bg=CARD)
        head.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(head, text="WeakNet", font=FONT_T, bg=CARD, fg=ACCENT).pack(side="left")
        tk.Label(head, text=TR.t("App 弱网测试工具"), font=FONT, bg=CARD, fg=MUTED).pack(side="left", padx=(8, 0))
        # 版本号：默认灰色；线上有更新时整串变红并附上新版本号，点一下打开下载页
        self.lab_version = tk.Label(head, text="v%s" % W.VERSION, font=FONT,
                                    bg=CARD, fg=MUTED, cursor="hand2")
        self.lab_version.pack(side="left", padx=(8, 0))
        self.lab_version.bind("<Button-1>", lambda _e: self._on_version_click())
        # 快捷键入口放在状态灯左侧：键盘路径要能被发现，但不抢主操作的位置。
        tk.Button(head, text="⌨ 快捷键", font=FONT, bg=CARD, fg=MUTED,
                  relief="flat", padx=8, pady=2, cursor="hand2",
                  command=self.show_shortcuts).pack(side="right", padx=(0, 12))
        self.dot = tk.Label(head, text="● 服务运行中", font=FONT_B, bg=CARD, fg=OK)
        self.dot.pack(side="right")

        # 主操作行只留限速总开关——它是这个工具唯一的高频动作。
        # 代理地址/控制接口/局域网/系统代理是诊断与一次性配置，默认收进
        # 「连接与本机设置」折叠区，避免新手一进来先撞上四行技术信息。
        # 控件引用全部保留（refresh_header 照常更新），只改 pack 显隐。
        main_btns = tk.Frame(top, bg=CARD)
        main_btns.pack(fill="x", padx=14, pady=(4, 0))
        self.btn_run = tk.Button(main_btns, font=FONT_B, relief="flat", padx=14, pady=6,
                                 cursor="hand2", command=self.toggle_run)
        self.btn_run.pack(side="right")
        self._sync_run_btn()

        # 折叠条：点击展开诊断与本机设置
        diag_head = tk.Frame(top, bg=CARD)
        diag_head.pack(fill="x", padx=14, pady=(8, 0))
        # 默认展开（▾）：本机流量接管是核心操作，收进折叠区用户根本找不到 ——
        # 2026-12-21 实测有人点「接管一切」以为接管了 PC，实际那只是改接管范围。
        self._diag_arrow = tk.Label(diag_head, text="▾", font=FONT_B, bg=CARD, fg=MUTED)
        self._diag_arrow.pack(side="left")
        self._diag_title = tk.Label(diag_head, text="连接与本机设置（代理地址 / 控制接口 / 接管范围）",
                                    font=FONT_B, bg=CARD, fg=MUTED, cursor="hand2")
        self._diag_title.pack(side="left", padx=(4, 0))
        # 可展开的标题统一带「点击展开 / 收起」提示，和左栏折叠卡一致
        self._diag_hint = tk.Label(diag_head, text="（点击收起）", font=FONT,
                                   bg=CARD, fg=MUTED, cursor="hand2")
        self._diag_hint.pack(side="left", padx=(6, 0))

        diag = tk.Frame(top, bg=CARD)
        self._diag_body = diag
        self.lab_proxy = tk.Label(diag, text="", font=FONT, bg=CARD, fg=TEXT)
        self.lab_proxy.pack(anchor="w")
        self.lab_ctrl = tk.Label(diag, text="", font=FONT, bg=CARD, fg=MUTED)
        self.lab_ctrl.pack(anchor="w")

        btns = tk.Frame(diag, bg=CARD)
        btns.pack(fill="x", pady=(8, 0))
        self.btn_sys = tk.Button(btns, text="一键接管本机流量", font=FONT_B, bg=ACCENT,
                                 fg="white", relief="flat", padx=14, pady=6,
                                 cursor="hand2", command=self.toggle_sysproxy)
        self.btn_sys.pack(side="left")
        # 整机接管（TUN）：Windows 上按 IP 包接管 IPv4 的 TCP/UDP/ICMP（含 QUIC）。
        # 需要管理员权限 + WinDivert 驱动；不可用时点一下弹出原因，不影响代理模式。
        self.btn_tun = tk.Button(btns, text="整机接管（TUN）", font=FONT, bg=BTN2,
                                 fg=TEXT, relief="flat", padx=12, pady=6,
                                 cursor="hand2", command=self.toggle_tun)
        self.btn_tun.pack(side="left", padx=(8, 0))
        # 按域名规则（高级）：差异化参数/连接级故障的可视化入口，默认空规则
        # 不改行为。放在诊断展开区，不打扰只用内置场景的普通用户。
        self.btn_rules = tk.Button(btns, text="按域名规则", font=FONT, bg=BTN2,
                                   fg=TEXT, relief="flat", padx=12, pady=6,
                                   cursor="hand2", command=self.open_rules)
        self.btn_rules.pack(side="left", padx=(8, 0))
        # 实时速率曲线（可选）：点开二级窗看最近 30 秒上下行，与顶栏同源。
        self.btn_chart = tk.Button(btns, text="实时曲线", font=FONT, bg=BTN2,
                                   fg=TEXT, relief="flat", padx=12, pady=6,
                                   cursor="hand2", command=self.open_chart)
        self.btn_chart.pack(side="left", padx=(8, 0))
        self.btn_lan = tk.Button(btns, text="开启局域网访问", font=FONT, bg=BTN2,
                                 fg=TEXT, relief="flat", padx=12, pady=6,
                                 cursor="hand2", command=self.toggle_lan)
        self.btn_lan.pack(side="left", padx=(8, 0))
        # 环境共享入口不在这里了：它共享的就是「我的自定义」里的场景，
        # 按钮跟着那张卡片的标题走（见 _build_mine），点一下弹出共享窗口。

        for w in (diag_head, self._diag_arrow, self._diag_title, self._diag_hint):
            w.bind("<Button-1>", self.toggle_diag)
        # 默认展开：诊断区含「一键接管本机流量」，是本机限速能否生效的关键开关，
        # 收起会让用户误以为点「开启限速」就够了。统计行在其后创建，这里先不 pack。

        # 实时状态（并入顶栏，节省纵向空间）
        srow = tk.Frame(top, bg=CARD)
        srow.pack(fill="x", padx=14, pady=(0, 12))
        self._stat_row = srow  # 诊断区展开时插在它之前

        # 默认展开：统计行就位后把诊断区插到它前面（与 toggle_diag 的展开分支同位置）。
        # 不能在上面直接 pack —— 那时 srow 还没建，会追加到 top 末尾、跑到统计行下面。
        self._diag_body.pack(fill="x", padx=14, pady=(4, 0), before=self._stat_row)
        self.stat = {}
        for k, label in [("scene", "当前场景"), ("conns", "连接"), ("active", "活跃"),
                         ("down", "下行"), ("up", "上行"), ("gate", "闸门")]:
            label = TR.t(label)
            cell = tk.Frame(srow, bg=CARD)
            cell.pack(side="left", padx=(0, 18))
            tk.Label(cell, text=label, font=FONT, bg=CARD, fg=MUTED).pack(side="left")
            v = tk.Label(cell, text="-", font=FONT_B, bg=CARD, fg=TEXT)
            v.pack(side="left", padx=(4, 0))
            self.stat[k] = v

        # 接管范围（常显一行）：这是最容易被误读的一条 —— Windows 侧是应用层
        # TCP 代理，走 QUIC/HTTP3 的 App 根本不经过这里。界面不写，用户就会拿
        # 「弱网下视频也没事」当结论。文案来自 spec.json 的 scope.win，
        # 与 Android 端同源，避免两端各写一句、久而久之变成两种口径。
        # 注意：这个属性名不能用 lab_scope —— gui/scope.py 的「接管范围」卡片
        # 会用同名属性覆盖它（布局探针与刷新测试都认那个）。顶栏这行独立叫
        # lab_scope_note，整机接管开启时 refresh_header 会换成 TUN 口径。
        self.lab_scope_note = tk.Label(top, text=W.tun_scope_note(), font=FONT,
                                       bg=CARD, fg=MUTED, anchor="w",
                                       justify="left", wraplength=780)
        self.lab_scope_note.pack(fill="x", padx=14, pady=(0, 10))

        self.refresh_header()

    def _update_pump(self):
        """主线程：只负责把启动那一次检查的结果落到版本号标签上。"""
        try:
            while True:
                state = self.update_q.get_nowait()
                if state is not None:      # None = 断网/异常，保持默认灰色，不打扰用户
                    self._update_state = state
                    self._apply_update_state()
        except queue.Empty:
            pass

    def _apply_update_state(self):
        if not hasattr(self, "lab_version"):
            return
        text, fg, bold = UC.label_state(W.VERSION, self._update_state, MUTED, ERR)
        try:
            self.lab_version.configure(text=text, fg=fg, font=FONT_B if bold else FONT)
        except Exception:
            pass
