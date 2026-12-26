# -*- coding: utf-8 -*-
"""组合规则编辑器（从 weaknet_gui.py 拆分的独立面板）

从 `weaknet_gui.py` 的 App 类整段搬出（方法体与原文件逐字一致，只补了 import）。
App 通过多继承复用：面板之间通过 self.X() 互调，MRO 负责解析，不依赖模块级状态。
"""
import math
import tkinter as tk
from tkinter import ttk, messagebox
import weaknet as W
from gui.theme import (ACCENT, BG, BTN2, CARD, LINE, TEXT, MUTED, ERR, FIELD, SELECT, FONT, FONT_B,
                       center_popup)
from gui.text import SHORT, _cap_name_var
from gui import state as S

class ComboEditorMixin:
    """组合规则编辑器。仅供 App 多继承使用，不单独实例化。"""

    def _scene_options(self):
        """编辑器下拉的候选：内置预设 + 自定义场景。返回 (显示名列表, key 列表)

        已保存的「弱网组合」不在这里出现 —— 组合是按时长线性播的一组场景，
        嵌一层它不会被展开，运行时只会把那一段跳过，用户排好了却发现少一段最难查。
        下面这层过滤是界面侧的显式保证，引擎侧 norm_combo_steps 还会再兜一道。
        """
        labels, keys = [], []
        for key, (name, _cat, _extra) in W.PRESETS.items():
            if key.startswith(W.COMBO_KEY_PREFIX):
                continue
            labels.append(SHORT.get(key, name))
            keys.append(key)
        for it in W.get_user_presets():
            k = "u:" + it["id"]
            if k.startswith(W.COMBO_KEY_PREFIX):
                continue
            labels.append(it["name"])
            keys.append(k)
        return labels, keys

    def _build_combo(self, page):
        """弱网组合区：把几支场景排队自动播放，按钮样式与上面两组保持一致"""
        # 动作行：只有「＋ 新建组合」。
        # 组合说明的「！」挪进了编辑器（标题右侧）——说明是给「要动手排组合的人」
        # 看的，摆在组合列表顶上反而像跟哪支组合都有关似的
        head = tk.Frame(page, bg=CARD)
        head.pack(fill="x")
        tk.Button(head, text="＋ 新建组合", font=FONT, bg=BTN2, fg=ACCENT,
                  relief="flat", padx=10, pady=3, cursor="hand2",
                  command=lambda: self.open_combo_editor()).pack(side="left")
        self.combo_grid = tk.Frame(page, bg=CARD)
        self.combo_grid.pack(fill="x", pady=(6, 0))
        self.combo_btns = {}
        self.combo_edit_bar = tk.Frame(page, bg=CARD)
        self.combo_edit_bar.pack(fill="x", pady=(8, 0))
        self.btn_combo_edit = tk.Button(self.combo_edit_bar, text="✏️ 编辑", font=FONT,
                                        bg=BTN2, fg=TEXT, relief="flat", padx=12,
                                        pady=3, cursor="hand2", command=self.edit_combo)
        self.btn_combo_del = tk.Button(self.combo_edit_bar, text="🗑 删除", font=FONT,
                                       bg=BTN2, fg=TEXT, relief="flat", padx=12,
                                       pady=3, cursor="hand2", command=self.del_combo)
        self.lab_combo = tk.Label(page, text="", font=FONT, bg=CARD, fg=MUTED,
                                  anchor="w", justify="left", wraplength=430)
        self.lab_combo.pack(fill="x", pady=(6, 0))
        self.reload_combo()

    def reload_combo(self):
        """重画组合按钮（自己新建的、别处删掉的都要跟上）"""
        self.combo_items = W.get_combos()
        self.combo_sig = ",".join(c["id"] for c in self.combo_items)
        for b in self.combo_btns.values():
            b.destroy()
        self.combo_btns = {}
        self._sel_combo = None     # 同上：新建按钮的配色要重刷一遍
        for i, c in enumerate(self.combo_items):
            key = W.COMBO_KEY_PREFIX + c["id"]
            # 名字统一左对齐、不掺彩色 emoji：和 Android 组合列表保持同一观感
            b = tk.Button(self.combo_grid, text=c["name"], font=FONT, bg=BTN2,
                          fg=TEXT, relief="flat", padx=9, pady=3, anchor="w",
                          cursor="hand2", wraplength=100,
                          command=lambda k=key: self.apply_preset(k))
            # 单击 = 选中（已开限速就立即按序播），双击 = 打开查看/编辑（里面有删除按钮）
            b.bind("<Double-Button-1>", lambda _e, cid=c["id"]: self.open_combo_editor(cid))
            b.grid(row=i // 4, column=i % 4, padx=(0, 5), pady=2, sticky="w")
            self.combo_btns[key] = b
        self._sync_combo_bar()

    def _sync_combo_bar(self):
        """编辑/删除只跟着「当前选中的组合」出现；下面那行再写播放进度"""
        if not hasattr(self, "combo_edit_bar"):
            return
        key = W.G.preset_key or ""
        combo = None
        if key.startswith(W.COMBO_KEY_PREFIX):
            cid = key[len(W.COMBO_KEY_PREFIX):]
            combo = next((c for c in getattr(self, "combo_items", [])
                          if c["id"] == cid), None)
        st = W.combo_state() if combo is not None else None
        text = S.combo_bar(combo["name"] if combo else None,
                           W.combo_summary(combo) if combo else None,
                           st, W.G.limit_on, W.MAX_COMBO_STEPS,
                           bool(getattr(self, "combo_items", [])))
        if combo is None:
            for b in (self.btn_combo_edit, self.btn_combo_del):
                try:
                    if b.winfo_manager():
                        b.pack_forget()
                except Exception:
                    pass
        else:
            for b in (self.btn_combo_edit, self.btn_combo_del):
                if not b.winfo_manager():
                    b.pack(side="left", padx=(0 if b is self.btn_combo_edit else 8, 0))
            self._set(self.btn_combo_del, text="🗑 删除「%s」" % combo["name"])
        self._set(self.lab_combo, text=text)

    def edit_combo(self):
        key = W.G.preset_key or ""
        if not key.startswith(W.COMBO_KEY_PREFIX):
            return
        self.open_combo_editor(key[len(W.COMBO_KEY_PREFIX):])

    def del_combo(self):
        """删除当前选中的组合（正在播放的先停，免得后台继续改参数）"""
        key = W.G.preset_key or ""
        if not key.startswith(W.COMBO_KEY_PREFIX):
            return
        self.delete_combo_by_id(key[len(W.COMBO_KEY_PREFIX):])

    def delete_combo_by_id(self, cid, ask=True):
        """删掉一支组合，并把所有看到它的地方都刷新一遍。

        入口有两处：主界面选中后的「🗑 删除」，以及查看/编辑那扇窗里的删除按钮 ——
        同一套删除逻辑，避免两处行为不一致（一个停播放另一个不停之类的）。
        """
        combo = W.find_combo(cid)
        if combo is None:
            self.reload_combo()
            return False
        if ask and not messagebox.askyesno(
                "删除弱网组合", "确定删除「%s」？此操作不可撤销。" % combo["name"]):
            return False
        # 停播 / 复位 / 记日志统一收口到引擎侧，与控制口同一条路径
        ok, _left = self._run(W.delete_combo_and_stop(cid))
        self.reload_combo()
        self.load_current()
        self.refresh()
        # 共享窗口开着的话，它那份列表也列着组合，得跟着少一行
        if getattr(self, "share_win", None) is not None:
            self.reload_share()
        return ok

    def open_combo_editor(self, cid=None):
        """新建 / 编辑组合：名字 + 若干段（场景 + 分/秒）+ 是否循环"""
        if self.combo_win is not None:
            # 窗口还开着时，只有「同一支组合」才直接提前台；要看别的组合就得重建，
            # 否则「保存后接着新建」的模式会把别人点的组合挡住（界面上还是新建那份）
            same = (self._combo_editing or "") == (cid or "")
            if same:
                # 已经处于新建模式时再点「＋ 新建组合」：得把界面上填了一半的内容清掉。
                # 否则用户以为在排新组合，实际上一支没填完的还留在那儿，一不留神就存成两支。
                if not cid:
                    try:
                        self._combo_reset_to_new("新建一支组合：填好名字和各段时间后保存。")
                    except Exception:
                        pass
                try:                            # 已经开着就提到前台，不重复建
                    self.combo_win.deiconify()
                    self.combo_win.lift()
                    return
                except Exception:
                    self.combo_win = None
            else:
                # 换看别的组合：旧编辑器要整个重建（界面上还填着上一支的内容）。
                # 走 close_combo_editor 而不是直接 destroy —— 它会顺带把从旧
                # 编辑器里点开的组合说明窗也关掉，否则会剩一个孤儿窗口
                try:
                    self.close_combo_editor()
                except Exception:
                    pass
        combo = W.find_combo(cid) if cid else None
        win = tk.Toplevel(self.root)
        win.title("编辑弱网组合" if combo else "新建弱网组合")
        win.configure(bg=BG)
        win.geometry("520x520")
        try:
            win.transient(self.root)
        except Exception:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close_combo_editor)
        self.combo_win = win
        self._combo_editing = combo["id"] if combo else None
        self._combo_rows = []

        card = tk.Frame(win, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        card.pack(fill="both", expand=True, padx=12, pady=12)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=12, pady=10)

        # 标题行：左边写清现在是新建还是编辑，右边挂「组合说明」入口。
        # 说明入口跟着编辑器走：组合怎么播、有哪些例子，只有真正动手排组合的
        # 时候才需要知道，摆在组合列表顶上反倒像跟每一支组合都有关
        thead = tk.Frame(inner, bg=CARD)
        thead.pack(fill="x", pady=(0, 8))
        self.lab_combo_editor_title = tk.Label(
            thead, text="编辑弱网组合" if combo else "新建弱网组合",
            font=("Microsoft YaHei UI", 11, "bold"), bg=CARD, fg=TEXT)
        self.lab_combo_editor_title.pack(side="left")
        cb = tk.Button(thead, text="！", font=("Microsoft YaHei UI", 10, "bold"),
                       bg=CARD, fg=MUTED, relief="flat", bd=0, padx=3, pady=0,
                       cursor="hand2", takefocus=0, activebackground=CARD,
                       activeforeground=ACCENT, command=self._combo_open_notes)
        cb.pack(side="right")
        cb.bind("<Enter>", lambda _e, w=cb: w.configure(fg=ACCENT))
        cb.bind("<Leave>", lambda _e, w=cb: w.configure(fg=MUTED))

        row0 = tk.Frame(inner, bg=CARD)
        row0.pack(fill="x")
        tk.Label(row0, text="组合名称", font=FONT_B, bg=CARD, fg=TEXT).pack(side="left")
        self.combo_name = _cap_name_var(
            tk.StringVar(value=(combo["name"] if combo else "")))
        ent = tk.Entry(row0, textvariable=self.combo_name, font=FONT, width=16,
                       relief="flat", highlightthickness=1, highlightbackground=LINE,
                       highlightcolor=ACCENT, bg=FIELD, fg=TEXT)
        ent.pack(side="left", padx=(8, 0))
        tk.Label(row0, text="最多 %d 字" % W.NAME_MAX, font=FONT, bg=CARD,
                 fg=MUTED).pack(side="left", padx=(8, 0))
        ent.focus_set()

        self.combo_loop = tk.BooleanVar(value=bool(combo and combo.get("loop")))
        tk.Checkbutton(inner, text="播完后循环（不勾则停在最后一段）", font=FONT,
                       bg=CARD, fg=TEXT, variable=self.combo_loop,
                       activebackground=CARD, selectcolor=SELECT).pack(
            anchor="w", pady=(6, 0))

        # 闭环条件触发：满足实测阈值就跳下一段 / 停下。默认关闭，不增加任何使用门槛。
        trig = (combo or {}).get("trigger") or {}
        self.combo_trigger_on = tk.BooleanVar(value=bool(trig))
        self.combo_metric = tk.StringVar(
            value=W.cl_code_to_label("metric", trig.get("metric") or "rtt_ms"))
        self.combo_op = tk.StringVar(value=str(trig.get("op") or ">="))
        self.combo_threshold = tk.StringVar(value=str(trig.get("threshold", 300)))
        self.combo_action = tk.StringVar(
            value=W.cl_code_to_label("action", trig.get("action") or "next"))
        self.combo_window_sec = tk.StringVar(value=str(trig.get("window_sec", W.CL_WINDOW_SEC)))
        self.combo_min_samples = tk.StringVar(value=str(trig.get("min_samples", W.CL_MIN_SAMPLES)))
        self.combo_cooldown_sec = tk.StringVar(value=str(trig.get("cooldown_sec", W.CL_COOLDOWN_SEC)))
        trow = tk.Frame(inner, bg=CARD)
        trow.pack(fill="x", pady=(8, 0))
        tk.Checkbutton(trow, text="闭环触发：", font=FONT, bg=CARD, fg=TEXT,
                       variable=self.combo_trigger_on, activebackground=CARD,
                       selectcolor=SELECT).pack(side="left")
        tk.Label(trow, text="指标", font=FONT, bg=CARD, fg=MUTED).pack(side="left", padx=(6, 2))
        ttk.Combobox(trow, textvariable=self.combo_metric, state="readonly", width=23,
                     values=W.cl_metric_labels()).pack(side="left")
        ttk.Combobox(trow, textvariable=self.combo_op, state="readonly", width=4,
                     values=list(W.CL_OPS)).pack(side="left", padx=4)
        tk.Entry(trow, textvariable=self.combo_threshold, width=7, relief="flat",
                 highlightthickness=1, highlightbackground=LINE, bg=FIELD, fg=TEXT).pack(side="left")
        ttk.Combobox(trow, textvariable=self.combo_action, state="readonly", width=14,
                     values=W.cl_action_labels()).pack(side="left", padx=(4, 0))

        arow = tk.Frame(inner, bg=CARD)
        arow.pack(fill="x", pady=(5, 0))
        for label_text, var in (("判定窗口(秒)", self.combo_window_sec),
                                ("最少样本", self.combo_min_samples),
                                ("冷却(秒)", self.combo_cooldown_sec)):
            tk.Label(arow, text=label_text, font=FONT, bg=CARD, fg=MUTED).pack(side="left")
            tk.Entry(arow, textvariable=var, width=5, relief="flat",
                     highlightthickness=1, highlightbackground=LINE, bg=FIELD,
                     fg=TEXT).pack(side="left", padx=(3, 8))

        # 控件下面直接写一句人话 + 「？」入口：rtt_ms / next 这类值不解释没人看得懂。
        # 文案取自 spec 单一真值源，与说明窗、Android 同源。
        cl_intro, _cl_tips = W.closed_loop_parts()
        cl_hint = tk.Frame(inner, bg=CARD)
        cl_hint.pack(fill="x", pady=(3, 0))
        tk.Label(cl_hint, text=(cl_intro or "按实测阈值自动切下一段或停止。").split("\n")[0],
                 font=FONT, bg=CARD, fg=MUTED, anchor="w", justify="left",
                 wraplength=430).pack(side="left", fill="x", expand=True)
        tk.Button(cl_hint, text="？", font=FONT, bg=CARD, fg=ACCENT, relief="flat",
                  bd=0, padx=5, cursor="hand2", takefocus=0,
                  command=self._combo_open_notes).pack(side="right")

        tk.Label(inner, text="按顺序播放（最多 %d 段，每段都要填时间）"
                 % W.MAX_COMBO_STEPS, font=FONT_B, bg=CARD, fg=TEXT).pack(
            anchor="w", pady=(12, 4))
        self.combo_steps_box = tk.Frame(inner, bg=CARD)
        self.combo_steps_box.pack(fill="x")
        # 历史存档里万一混进了嵌套段（下拉早就不列了，但旧文件可能带着）：
        # 直接不显示它，并告诉用户被去掉了几段，别让他对着少了一段的列表发懵
        raw_steps = (combo["steps"] if combo
                     else [{"key": "5g", "minutes": 0, "seconds": 30}])
        steps, nested = [], 0
        for st in raw_steps[:W.MAX_COMBO_STEPS]:
            if str(st.get("key") or "").startswith(W.COMBO_KEY_PREFIX):
                nested += 1
                continue
            steps.append(st)
        if not steps:
            steps = [{"key": "5g", "minutes": 0, "seconds": 30}]
        for st in steps:
            self._combo_add_row(st)
        if nested:
            win.after(80, lambda n=nested: messagebox.showinfo(
                "弱网组合",
                "这个组合里有 %d 段选的是别的组合，已帮你去掉（组合不能嵌套）。\n"
                "重新选好场景后保存即可。" % n))

        self.btn_combo_add = tk.Button(inner, text="＋ 添加一段", font=FONT,
                                       bg=BTN2, fg=ACCENT, relief="flat",
                                       padx=10, pady=3, cursor="hand2",
                                       command=lambda: self._combo_add_row())
        self.btn_combo_add.pack(anchor="w", pady=(6, 0))
        self._combo_sync_add()

        bar = tk.Frame(inner, bg=CARD)
        bar.pack(fill="x", pady=(14, 0))
        tk.Button(bar, text="保存组合", font=FONT_B, bg=ACCENT, fg="white",
                  relief="flat", padx=14, pady=5, cursor="hand2",
                  command=self.save_combo).pack(side="left")
        # 查看已有组合时，删除入口就在这扇窗里：不用先切回主界面再找删除
        self.btn_combo_del_in = tk.Button(bar, text="🗑 删除该组合", font=FONT,
                                           bg=BTN2, fg=ERR, relief="flat",
                                           padx=12, pady=5, cursor="hand2",
                                           command=self._combo_delete_in_editor)
        # 不放「取消」按钮：标题栏右上角的 ✕ 干的是同一件事（都是不保存直接关），
        # 两个入口摆在一起只会让人犹豫该点哪个
        if combo:
            self.btn_combo_del_in.pack(side="left", padx=(8, 0))
        self.lab_combo_tip = tk.Label(inner, text="", font=FONT, bg=CARD, fg=MUTED,
                                      anchor="w", justify="left", wraplength=430)
        self.lab_combo_tip.pack(fill="x", pady=(8, 0))
        tk.Label(inner, text="每段的「分」和「秒」至少填一个且大于 0；时间到点自动切下一段，"
                             "上限 %d 段。保存后可以接着排下一支，不用关窗。" % W.MAX_COMBO_STEPS,
                 font=FONT, bg=CARD, fg=MUTED, anchor="w", justify="left",
                 wraplength=430).pack(fill="x", pady=(6, 0))
        center_popup(win, self.root)            # 内容 pack 完再居中到主窗口上

    def _combo_open_notes(self):
        """编辑器里的「！」：打开组合说明，挂在编辑器下面。

        传 parent=self.combo_win，说明窗就压在编辑器之上；编辑器一关，
        说明窗跟着消失（Tk 的 transient 关系），不会剩个孤儿窗口。
        """
        try:
            self.open_combo_notes(self.combo_win)
        except Exception:
            self.open_combo_notes()

    def _combo_add_row(self, st=None):
        """编辑器里的一行：场景 + 分 + 秒 + 删除本行"""
        # 硬上限写在这里而不是只靠按钮禁用：否则任何绕过按钮的路径（编辑旧组合、
        # 手抖多按一次）都能排到 6 段，最后被 norm_combo_steps 悄悄砍掉第 6 段
        if len(self._combo_rows) >= W.MAX_COMBO_STEPS:
            return
        row = tk.Frame(self.combo_steps_box, bg=CARD)
        row.pack(fill="x", pady=2)
        labels, keys = self._scene_options()
        if not keys:
            tk.Label(row, text="（暂无可用场景）", font=FONT, bg=CARD, fg=MUTED).pack(side="left")
            self._combo_rows.append({"frame": row, "cb": None, "keys": [],
                                     "mv": tk.StringVar(), "sv": tk.StringVar()})
            self._combo_sync_add()
            return
        cb = ttk.Combobox(row, values=labels, width=16, state="readonly", font=FONT)
        cb.pack(side="left")
        idx = keys.index(st["key"]) if st and st["key"] in keys else 0
        cb.current(idx)
        mv = tk.StringVar(value=str(int(st.get("minutes", 0) or 0)) if st else "0")
        sv = tk.StringVar(value=str(int(st.get("seconds", 0) or 0)) if st else "30")
        ttk.Spinbox(row, from_=0, to=W.STEP_MAX_MINUTES, width=4,
                    textvariable=mv, font=FONT).pack(side="left", padx=(10, 2))
        tk.Label(row, text="分", font=FONT, bg=CARD, fg=MUTED).pack(side="left")
        ttk.Spinbox(row, from_=0, to=W.STEP_MAX_SECONDS, width=4,
                    textvariable=sv, font=FONT).pack(side="left", padx=(10, 2))
        tk.Label(row, text="秒", font=FONT, bg=CARD, fg=MUTED).pack(side="left")
        item = {"frame": row, "cb": cb, "keys": keys, "mv": mv, "sv": sv}
        self._combo_rows.append(item)
        tk.Button(row, text="✕", font=FONT, bg=CARD, fg=MUTED, relief="flat",
                  padx=6, pady=0, cursor="hand2",
                  command=lambda it=item: self._combo_del_row(it)).pack(side="left", padx=(10, 0))
        self._combo_sync_add()

    def _combo_del_row(self, item):
        try:
            item["frame"].destroy()
        except Exception:
            pass
        try:
            self._combo_rows.remove(item)
        except ValueError:
            pass
        self._combo_sync_add()

    def _combo_sync_add(self):
        """到上限就把「添加一段」禁用：与其让用户排第 6 段时被静默裁掉，不如直接说清楚"""
        if not hasattr(self, "btn_combo_add"):
            return
        full = len(self._combo_rows) >= W.MAX_COMBO_STEPS
        try:
            self.btn_combo_add.config(state="disabled" if full else "normal",
                                      text=("已达上限（%d 段）" % W.MAX_COMBO_STEPS)
                                      if full else "＋ 添加一段")
        except Exception:
            pass

    def save_combo(self):
        name = W.limit_item_name(self.combo_name.get())
        if not name:
            messagebox.showinfo("弱网组合", "请先给这个组合起个名字。")
            return
        steps = []
        for i, r in enumerate(self._combo_rows, 1):
            cb = r.get("cb")
            if cb is None:
                continue
            idx = cb.current()
            if idx < 0 or idx >= len(r["keys"]):
                messagebox.showinfo("弱网组合", "第 %d 段还没选场景。" % i)
                return
            try:
                mi = max(0, int(float(r["mv"].get() or 0)))
            except Exception:
                mi = 0
            try:
                se = max(0, int(float(r["sv"].get() or 0)))
            except Exception:
                se = 0
            if mi <= 0 and se <= 0:
                messagebox.showinfo(
                    "弱网组合",
                    "第 %d 段没有填时间：分和秒至少要有一个大于 0。" % i)
                return
            key = r["keys"][idx]
            if key.startswith(W.COMBO_KEY_PREFIX):
                # 界面下拉本来就不该出现组合；真走到这儿说明是旧存档带进来的脏数据，
                # 直接拒绝保存并指明段落，而不是让它被 norm_combo_steps 悄悄丢掉
                messagebox.showinfo(
                    "弱网组合",
                    "第 %d 段选的是另一个组合「%s」。\n\n组合里不能再套组合，"
                    "请改选一个预设或自定义场景。" % (i, W.scene_name(key)))
                return
            steps.append({"key": key, "minutes": mi, "seconds": se})
        if not steps:
            messagebox.showinfo("弱网组合", "至少要排一段场景。")
            return
        # 编辑器是闭环规则的权威快照：不勾 = 清空规则，传 {} 而不是 None。
        # None 在 upsert_combo 里表示「老入口不碰规则、保留已有」，用它会导致
        # 用户取消勾选保存后旧规则还在偷偷触发。
        trigger = {}
        if getattr(self, "combo_trigger_on", None) is not None and self.combo_trigger_on.get():
            try:
                threshold = float(self.combo_threshold.get() or 0)
            except Exception:
                threshold = None
            if threshold is None or not math.isfinite(threshold) \
                    or threshold < 0 or threshold > 1000000:
                messagebox.showinfo("弱网组合", "闭环触发需要一个 0 到 1000000 之间的有效数字。")
                return
            # 高级判定三项：未挂接变量的旧调用方/测试桩按 spec 默认；填了就必须是合法整数。
            adv = []
            for attr, default, lo, hi, label in (
                    ("combo_window_sec", W.CL_WINDOW_SEC, 1, 3600, "判定窗口(1-3600 秒)"),
                    ("combo_min_samples", W.CL_MIN_SAMPLES, 1, 100, "最少样本(1-100)"),
                    ("combo_cooldown_sec", W.CL_COOLDOWN_SEC, 0, 600, "冷却秒数(0-600)")):
                var = getattr(self, attr, None)
                if var is None:
                    adv.append(default)
                    continue
                raw = str(var.get()).strip()
                try:
                    iv = int(raw)
                except (TypeError, ValueError):
                    iv = None
                if iv is None or iv < lo or iv > hi:
                    messagebox.showinfo("弱网组合", "%s 需要是 %d 到 %d 之间的整数。" % (label, lo, hi))
                    return
                adv.append(iv)
            trigger = {"metric": W.cl_label_to_code("metric", self.combo_metric.get()),
                       "op": self.combo_op.get(),
                       "threshold": threshold,
                       "action": W.cl_label_to_code("action", self.combo_action.get()),
                       "window_sec": adv[0], "min_samples": adv[1], "cooldown_sec": adv[2]}
        combo, _combos = W.upsert_combo(name, steps, loop=self.combo_loop.get(),
                                        cid=self._combo_editing, trigger=trigger)
        if combo is None:
            # 一段都留不下（全是嵌套组合之类的脏数据）：不存空壳，原来的组合也不动
            messagebox.showinfo(
                "弱网组合",
                "这个组合里没有一段能用的场景，没有保存。\n\n"
                "组合里不能再套组合，请改选一个预设或自定义场景。")
            return
        W.log_event("config", "保存弱网组合：" + combo["name"])
        self.reload_combo()
        self.refresh()
        # 保存完不关窗：直接切成「新建」模式，接着排下一支（用户连着建几支时最省事）
        self._combo_reset_to_new("已保存「%s」，可以接着排下一支。" % combo["name"])

    def _combo_reset_to_new(self, tip=""):
        """把编辑器清成「新建」状态：名字、循环开关、段列表都回到初始值"""
        self._combo_editing = None
        try:
            self.combo_name.set("")
            self.combo_loop.set(False)
            if getattr(self, "combo_trigger_on", None) is not None:
                self.combo_trigger_on.set(False)
            for attr, dflt in (("combo_window_sec", W.CL_WINDOW_SEC),
                               ("combo_min_samples", W.CL_MIN_SAMPLES),
                               ("combo_cooldown_sec", W.CL_COOLDOWN_SEC)):
                var = getattr(self, attr, None)
                if var is not None:
                    var.set(str(dflt))
        except Exception:
            pass
        for r in list(getattr(self, "_combo_rows", [])):
            try:
                r["frame"].destroy()
            except Exception:
                pass
        self._combo_rows = []
        self._combo_add_row({"key": "5g", "minutes": 0, "seconds": 30})
        try:
            self.combo_win.title("新建弱网组合")
        except Exception:
            pass
        # 编辑器内部的标题行也要跟着改：保存后它会切成「新建」模式，
        # 只改窗口标题栏的话，界面里那行大字会一直写着「编辑弱网组合」
        try:
            self.lab_combo_editor_title.config(text="新建弱网组合")
        except Exception:
            pass
        # 删除按钮只对「已有组合」有意义，新建模式下收起来
        try:
            self.btn_combo_del_in.pack_forget()
        except Exception:
            pass
        try:
            self.lab_combo_tip.config(text=tip)
        except Exception:
            pass

    def _combo_delete_in_editor(self):
        """在查看/编辑窗口里删掉当前这支组合：删完关窗，并把主界面、共享窗口刷新"""
        cid = self._combo_editing
        if not cid:
            return
        if self.delete_combo_by_id(cid):
            self.close_combo_editor()

    def close_combo_editor(self):
        # 说明窗是从编辑器里点开的（transient 挂在编辑器下面）。
        # Tk 不保证父窗口销毁时连带销毁 transient 子窗口，这里显式关一次，
        # 否则关掉编辑器后会剩一个孤儿说明窗飘在主界面上
        try:
            self.close_combo_notes()
        except Exception:
            pass
        try:
            self.combo_win.destroy()
        except Exception:
            pass
        self.combo_win = None
        self._combo_editing = None
        self._combo_rows = []
