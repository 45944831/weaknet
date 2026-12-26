# -*- coding: utf-8 -*-
"""预设 / 自定义参数 / 我的场景（从 weaknet_gui.py 拆分的独立面板）

从 `weaknet_gui.py` 的 App 类整段搬出（方法体与原文件逐字一致，只补了 import）。
App 通过多继承复用：面板之间通过 self.X() 互调，MRO 负责解析，不依赖模块级状态。
"""
import tkinter as tk
from tkinter import ttk, messagebox
import tkinter.font as tkfont
import weaknet as W
from gui.theme import (ACCENT, BTN2, CARD, LINE, TEXT, MUTED, ERR, FIELD, FONT, FONT_B)
from gui.text import SHORT, FIELDS, _cap_name_var
from gui import state as S

class PresetsMixin:
    """预设 / 自定义参数 / 我的场景。仅供 App 多继承使用，不单独实例化。"""

    def _build_presets(self):
        # 挂在左栏：接管范围已升到顶部通栏，预设留在左栏与自定义参数同侧，
        # 右栏整列留给日志，两栏高度才不至于一边空一大块
        # 标题右侧的「！」：17 支档位光看名字分不清差别（4G 弱网 vs 弱 Wi-Fi 差在哪），
        # 点开是每支的场景说明 + 参数摘要，不占卡片高度
        box, self.preset_help_btn = self._card_x(
            self.col_left, "场景预设（弱网开启后点一下即生效）",
            action=("！", self.open_preset_notes))
        self.preset_help_btn.configure(text="！", width=2,
                                       font=("Microsoft YaHei UI", 10, "bold"))
        cats = {}
        for key, (name, cat, _extra) in W.PRESETS.items():
            cats.setdefault(cat, []).append((key, name))

        # 每行列数按**字体实测**决定，不写死 4：左栏可用宽度约 520px，
        # 系统字体放大（tk scaling 2.0）后同样的文字宽近一倍，第 4 列会
        # 顶出卡片 36px —— 多出来的部分鼠标点不到。默认字号下仍是 4 列。
        try:
            _font = tkfont.Font(font=FONT)
            _widest = max(_font.measure(SHORT.get(k, n))
                          for items in cats.values() for k, n in items)
            cols = max(2, min(4, 520 // (_widest + 23)))
        except Exception:
            cols = 4            # 字体度量拿不到就沿用老布局，不能因此起不来

        row = 0
        for cat in ("常规网络", "弱网环境", "极端环境"):
            items = cats.get(cat)
            if not items:
                continue
            group = tk.Frame(box, bg=CARD)
            group.pack(fill="x", pady=(0, 4))
            tk.Label(group, text=cat, font=FONT_B, bg=CARD, fg=MUTED).pack(side="left", padx=(0, 10))
            grid = tk.Frame(group, bg=CARD)
            grid.pack(side="left", fill="x")
            for i, (key, name) in enumerate(items):
                b = tk.Button(grid, text=SHORT.get(key, name), font=FONT, bg=BTN2,
                              fg=TEXT, relief="flat", padx=9, pady=3, cursor="hand2",
                              # 按像素折行，不跟字体缩放走：系统把字号放大
                              # （tk scaling 2.0）后，长档位名会把按钮撑出左栏，
                              # 多出来的部分点不到。100px 在默认字号下不会触发
                              # 折行，放大后会折成两行 —— 宁可高一点也别溢出。
                              wraplength=100,
                              command=lambda k=key: self.apply_preset(k))
                # 列数见上面的字体实测；写死 5 列一定会顶到卡片外
                b.grid(row=i // cols, column=i % cols,
                       padx=(0, 5), pady=2, sticky="w")
                self.preset_btns[key] = b
            row += 1

        # 「我的自定义场景」与「我的弱网组合」合成一张卡片，用顶部标签切换
        self._build_mine_combo(box)

    def _build_custom(self):
        # 预设场景已覆盖绝大多数用例，自定义参数默认收起，需要细调时点标题展开
        # on_toggle：卡片收起时把「参数说明」小窗一起关掉 —— 说明的对象都看不见了，
        # 还留一个窗口飘在旁边没有意义
        box = self._card_fold(self.col_left,
                              "自定义参数（默认收起 · 点「应用自定义参数」生效 · 0 表示不限制/关闭）",
                              collapsed=True, on_toggle=self.close_param_note)
        # 记下卡片本体，便于自检与外部展开/收起
        self.custom_card = self.root.nametowidget(box.winfo_parent())
        self.custom_toggle = self._last_fold_toggle
        # 内容容器：用来判断这张卡片当前是展开还是收起（见 goto_new_scene）
        self.custom_fold_inner = self._last_fold_inner

        grid = tk.Frame(box, bg=CARD)
        grid.pack(fill="x")
        # 两列：卡片进左栏后宽度只有一半，三列会顶出卡片外。
        # 名字列收窄到 56px（最长的「断网间隔」只占 4 个字）、列间距从 18 收到 10：
        # 原来那套在窗口缩到最小宽度 820 时两列合计 444px 而可用只有 414px，
        # 右侧单位（kbps / 秒）被裁掉；现在每行还要塞一个「！」，不收窄就必然溢出。
        #
        # 「！」要紧跟在参数名后面（挂在单位后面读起来像是数字框的附属品），
        # 但各行的数字框又必须对齐 —— 两个要求冲突时，把空白留在「！」右边：
        # 名字按实际宽度排，按钮紧跟其后，右侧补足到统一列宽。
        # 列宽与每行的空白都用字体实测宽度算，不写死：改字体 / 改文案时不会错位。
        f_name = tkfont.Font(font=FONT)
        btn_w = f_name.measure("！") + 2      # 左右各 1px padding
        name_col = max(f_name.measure(lb) + 2 for _k, lb, _u, _t in FIELDS) + 1 + btn_w + 2
        for i, (key, label, unit, top) in enumerate(FIELDS):
            r, c = i // 2, i % 2
            cell = tk.Frame(grid, bg=CARD)
            cell.grid(row=r, column=c, sticky="w", padx=(0, 10), pady=1)
            tk.Label(cell, text=label, font=FONT, bg=CARD, fg=TEXT,
                     anchor="w").pack(side="left")
            gap = name_col - (f_name.measure(label) + 2) - 1 - btn_w
            self.param_btns[key] = self._param_help_btn(cell, key, gap)
            v = tk.StringVar(value="0")
            # 宽度 7：够放最大的 1000000（kbps 上限），再加「！」后两列才装得下
            sp = ttk.Spinbox(cell, from_=W.PARAM_MINS.get(key, 0), to=top, width=7,
                             textvariable=v, font=FONT, format="%.1f")
            sp.pack(side="left")
            # 滚轮落在数字框上时翻页而不是改数值：ttk.Spinbox 默认滚轮 ±1，
            # 翻页时手一滑就把参数静默改了，比翻不动更坑
            sp.bind("<MouseWheel>", self._left_wheel_break)
            tk.Label(cell, text=unit, font=FONT, bg=CARD, fg=MUTED).pack(side="left", padx=(4, 0))
            self.vars[key] = v

        # 数值解析失败的行内提示（红色、就地显示，不用模态框打断）。
        # 非法值一律保留上一份生效值，绝不静默改成 0 —— 0 是合法参数，
        # 静默归零等于悄悄把用户的限速配置改成「直连」，且没有任何痕迹。
        self.lab_custom_err = tk.Label(box, text="", font=FONT, bg=CARD,
                                       fg=ERR, anchor="w", justify="left",
                                       wraplength=430)
        # 默认不 pack：空 Label 仍占一行高度，常驻会白白挤掉约 20px

        bar = tk.Frame(box, bg=CARD)
        bar.pack(fill="x", pady=(10, 0))
        self._custom_bar = bar  # 错误提示插在按钮条之前
        tk.Button(bar, text="应用自定义参数", font=FONT_B, bg=ACCENT, fg="white",
                  relief="flat", padx=14, pady=5, cursor="hand2",
                  command=self.apply_custom).pack(side="left")
        tk.Button(bar, text="读取当前场景", font=FONT, bg=BTN2, fg=TEXT,
                  relief="flat", padx=12, pady=5, cursor="hand2",
                  command=self.load_current).pack(side="left", padx=(8, 0))
        self.load_current()
        self._build_mine_save(box)

    def _build_mine_save(self, box):
        """自定义栏的保存入口：给上面这组参数起个名字存下来"""
        tk.Label(box, text="保存为自定义场景", font=FONT_B, bg=CARD, fg=TEXT).pack(
            anchor="w", pady=(12, 4))
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="名称", font=FONT, bg=CARD, fg=MUTED, width=6,
                 anchor="w").pack(side="left")
        self.mine_name = _cap_name_var(tk.StringVar())
        ent = tk.Entry(row, textvariable=self.mine_name, font=FONT, width=20,
                       relief="flat", highlightthickness=1, highlightbackground=LINE,
                       highlightcolor=ACCENT, bg=FIELD, fg=TEXT)
        ent.pack(side="left", padx=(6, 8))
        # 记下输入框：「➕ 新建场景」要把光标送过来
        self.mine_name_ent = ent
        ent.bind("<Return>", lambda _e: self.save_mine())
        tk.Button(row, text="保存当前参数", font=FONT, bg=BTN2, fg=TEXT,
                  relief="flat", padx=12, pady=4, cursor="hand2",
                  command=self.save_mine).pack(side="left")
        tk.Label(row, text="最多 %d 字" % W.NAME_MAX, font=FONT, bg=CARD,
                 fg=MUTED).pack(side="left", padx=(8, 0))
        tk.Label(box, text="保存后与内置场景并排显示、点一下即切换；选中它后"
                           "「删除当前场景」按钮才会出现（存在该程序目录的 "
                           "weaknet_presets.json，重装保留）。",
                 font=FONT, bg=CARD, fg=MUTED, anchor="w", justify="left",
                 wraplength=430).pack(fill="x", pady=(6, 0))

    def _build_mine_combo(self, box):
        """我的自定义场景 + 我的弱网组合：合并成一张卡片，用标签切换。

        这两块本来就是一类东西（都是我自己攒下来的、点一下即切换的环境），
        原来却各占一块纵向空间，加起来比内置档位那一整片还长；
        合成一张卡片后用「场景 / 组合」两个标签切换，一次只显示当前那一页。
        """
        tk.Frame(box, bg=LINE, height=1).pack(fill="x", pady=(10, 8))
        head = tk.Frame(box, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="⭐ 我的场景与组合", font=FONT_B, bg=CARD,
                 fg=TEXT).pack(side="left")

        # 配置模板：自定义场景与组合的导出/导入入口，跟「我的场景与组合」在一起
        self.btn_tpl = tk.Button(head, text="📦 配置模板", font=FONT, bg=BTN2,
                                 fg=TEXT, relief="flat", padx=10, pady=3,
                                 cursor="hand2", command=self.open_config_tpl)
        self.btn_tpl.pack(side="right", padx=(6, 0))
        # 环境共享：自定义场景与弱网组合在同一个窗口里共享，入口跟着这张卡片走
        self.btn_share = tk.Button(head, text="🔗 环境共享", font=FONT, bg=BTN2,
                                   fg=TEXT, relief="flat", padx=10, pady=3,
                                   cursor="hand2", command=self.open_share)
        self.btn_share.pack(side="right")

        # 标签（场景 / 组合）单独占一行：紧贴标题会被看成标题的一部分，
        # 看不出这里有两页可切。做成两段按钮，选中的那段落成主色。
        tabs = tk.Frame(box, bg=CARD)
        tabs.pack(fill="x", pady=(7, 0))
        self.tab_btns = {}
        for key, label in (("scene", "场景"), ("combo", "组合")):
            b = tk.Button(tabs, text=label, font=FONT_B, bg=BTN2, fg=MUTED,
                          activebackground=BTN2, activeforeground=MUTED,
                          relief="flat", padx=16, pady=3, cursor="hand2",
                          command=lambda k=key: self.switch_tab(k, manual=True))
            b.pack(side="left", padx=(0, 4))
            self.tab_btns[key] = b

        # 两个页面容器：同一时刻只显示其中一个
        self.tab_pages = {}
        for key in ("scene", "combo"):
            self.tab_pages[key] = tk.Frame(box, bg=CARD)

        self._build_mine(self.tab_pages["scene"])
        self._build_combo(self.tab_pages["combo"])
        # 初始停在当前选中的那一页：选中的正是组合，就别让用户再点一次标签
        cur = W.G.preset_key or ""
        self.switch_tab("combo" if cur.startswith(W.COMBO_KEY_PREFIX) else "scene")

    def _paint_tabs(self, key):
        """标签配色：连鼠标悬停态一起刷。

        只改 bg/fg 的话，鼠标还停在刚点过的按钮上时看到的是 hover 底色，
        会误以为「选中特效没刷新」——tkinter 的 activebackground 优先级更高。
        """
        for k, b in getattr(self, "tab_btns", {}).items():
            on = (k == key)
            bg = ACCENT if on else BTN2
            fg = "white" if on else MUTED
            # 走 _set 而不是直写：标签页没变时这一轮就不必再动控件。
            # activebackground 一起下发，鼠标悬停色才跟当前选中态一致。
            self._set(b, bg=bg, fg=fg, activebackground=bg, activeforeground=fg)

    def switch_tab(self, key, manual=False):
        """切换「场景 / 组合」标签页。

        只换显示，不重建内容：两个页面的按钮都是活的，切换回来还在原位。
        manual=True 表示用户亲手点的标签：把当前选中项记为已处理，
        免得下一次自动同步又把这一页翻回去。
        """
        pages = getattr(self, "tab_pages", None)
        if not pages:
            return
        for k, page in pages.items():
            if k == key:
                if not page.winfo_manager():
                    page.pack(fill="x")
            elif page.winfo_manager():
                page.pack_forget()
        self._paint_tabs(key)
        self.cur_tab = key
        if manual:
            self._last_tab_key = W.G.preset_key or ""

    def _build_mine(self, page):
        """自定义场景：与内置预设同处一张卡片、用同样的按钮样式。

        不再单独拉一个带「删除选中」的列表——保存后就跟内置档位长得一样，
        点一下即切换；删除入口跟着「当前选中的场景」出现（见 _sync_mine_del）。
        """
        # 动作行：「➕ 新建场景」直接跳到下方的自定义参数区起名保存
        # （Windows 端保存场景要填名字，名字框在「自定义参数」卡片里，
        #  所以这里不是弹窗，而是把那块展开并把光标送过去）
        row = tk.Frame(page, bg=CARD)
        row.pack(fill="x")
        tk.Button(row, text="➕ 新建场景", font=FONT, bg=BTN2, fg=TEXT,
                  relief="flat", padx=10, pady=3, cursor="hand2",
                  command=self.goto_new_scene).pack(side="left")

        self.mine_grid = tk.Frame(page, bg=CARD)
        self.mine_grid.pack(fill="x", pady=(6, 0))
        self.mine_btns = {}

        bar = tk.Frame(page, bg=CARD)
        bar.pack(fill="x", pady=(8, 0))
        self.mine_del_bar = bar
        self.btn_mine_del = tk.Button(bar, text="🗑 删除当前场景", font=FONT,
                                      bg=BTN2, fg=TEXT, relief="flat",
                                      padx=12, pady=4, cursor="hand2",
                                      command=self.del_mine)
        self.btn_mine_del.pack(side="left")
        self.lab_mine = tk.Label(page, text="", font=FONT, bg=CARD, fg=MUTED,
                                 anchor="w", justify="left", wraplength=430)
        self.lab_mine.pack(fill="x", pady=(6, 0))
        self.reload_mine()

    def goto_new_scene(self):
        """「➕ 新建场景」：展开自定义参数卡片，把光标送到名称输入框。

        保存一条自定义场景必须先给参数起个名字，而名字框在「自定义参数」卡片里
        （那张卡片默认是收起的）。这里一步到位：展开 → 滚进视野 → 聚焦。
        """
        try:
            inner = getattr(self, "custom_fold_inner", None)
            # 卡片是收起状态时才展开：toggle 是「切换」语义，已经展开着再点一下
            # 反而会把它收起来
            if inner is not None and not inner.winfo_manager():
                self.custom_toggle()
            self.root.after(30, lambda: self._left_ensure_visible(self.custom_card))
            self.root.after(60, lambda: self._focus_mine_name())
        except Exception:
            pass

    def _focus_mine_name(self):
        """把焦点放到自定义场景的名称输入框（窗口没显示时忽略）"""
        try:
            ent = getattr(self, "mine_name_ent", None)
            if ent is None:
                return
            self._left_ensure_visible(ent)
            ent.focus_set()
        except Exception:
            pass

    def reload_mine(self):
        """重画自定义场景按钮。其它端经 /api 增删的场景，refresh 会自动同步"""
        self.mine_items = W.get_user_presets()
        self.mine_sig = ",".join(it["id"] for it in self.mine_items)
        for b in self.mine_btns.values():
            b.destroy()
        self.mine_btns = {}
        self._sel_mine = None      # 按钮是新建的，下次 refresh 必须重新上色
        for i, it in enumerate(self.mine_items):
            key = "u:" + it["id"]
            b = tk.Button(self.mine_grid, text=it["name"], font=FONT, bg=BTN2,
                          fg=TEXT, relief="flat", padx=9, pady=3, cursor="hand2",
                          # 和内置预设同一条 100px 折行线：名字最长 10 字，
                          # 字体放大后不折行会顶出左栏（见 _build_presets 注释）
                          wraplength=100,
                          command=lambda k=key: self.apply_preset(k))
            b.grid(row=i // 4, column=i % 4, padx=(0, 5), pady=2, sticky="w")
            self.mine_btns[key] = b
        self._sync_mine_del()

    def _sync_mine_del(self):
        """删除按钮只跟着「当前选中的场景」走：选中内置场景时整个收起"""
        if not hasattr(self, "btn_mine_del"):
            return
        key = W.G.preset_key or ""
        it = None
        if key.startswith("u:"):
            pid = key[2:]
            it = next((x for x in getattr(self, "mine_items", [])
                       if x["id"] == pid), None)
        v = S.mine_hint(len(getattr(self, "mine_items", [])),
                        it["name"] if it else None)
        if v["del_text"] is None:
            # 已经收起时不必再 pack_forget：那也是几何管理器的一次调用
            if self.btn_mine_del.winfo_manager():
                self.btn_mine_del.pack_forget()
        else:
            if not self.btn_mine_del.winfo_manager():
                self.btn_mine_del.pack(side="left")
            self._set(self.btn_mine_del, text=v["del_text"])
        self._set(self.lab_mine, text=v["lab_text"])

    def save_mine(self):
        name = W.limit_item_name(self.mine_name.get())
        if not name:
            messagebox.showinfo("我的自定义", "请先给这组参数起个名字，再点保存。")
            return
        prof = self._read_custom_fields()[0]
        item, _items = W.upsert_user_preset(name, prof)
        W.log_event("config", "保存自定义场景：" + item["name"])
        self.mine_name.set("")
        self.reload_mine()
        self.refresh()

    def del_mine(self):
        """删除当前生效的那条自定义场景（按钮只在选中自定义时出现）"""
        key = W.G.preset_key or ""
        if not key.startswith("u:"):
            return
        it = next((x for x in getattr(self, "mine_items", [])
                   if x["id"] == key[2:]), None)
        if it is None:                 # 场景已在别处被删掉，刷新一下即可
            self.reload_mine()
            return
        if not messagebox.askyesno("删除自定义场景",
                                   "确定删除「%s」？此操作不可撤销。" % it["name"]):
            return
        ok, _left = W.delete_user_preset(it["id"])
        if ok:
            W.log_event("config", "删除自定义场景：" + it["name"])
            # 删掉的正是当前生效场景，preset_key 会指向不存在的 id：切回直连最干净
            self._run(W.set_profile(W.default_profile(), "direct"))
            W.log_event("config", "删除后切回直连")
        self.reload_mine()
        self.load_current()
        self.refresh()
