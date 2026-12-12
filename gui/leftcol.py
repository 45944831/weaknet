# -*- coding: utf-8 -*-
"""左栏卡片与滚动（从 weaknet_gui.py 拆分的独立面板）

从 `weaknet_gui.py` 的 App 类整段搬出（方法体与原文件逐字一致，只补了 import）。
App 通过多继承复用：面板之间通过 self.X() 互调，MRO 负责解析，不依赖模块级状态。
"""
import tkinter as tk
import tkinter.font as tkfont
from gui.theme import (BG, CARD, LINE, TEXT, MUTED, ACCENT, BTN2, BTN2_HOVER, FONT, FONT_B,
                      _scrollbar)

class LeftColMixin:
    """左栏卡片与滚动。仅供 App 多继承使用，不单独实例化。"""

    def _card(self, parent, title, expand=False, scroll=False, grid_row=None):
        return self._card_x(parent, title, expand=expand, scroll=scroll,
                            grid_row=grid_row)[0]

    def _right_usb_fixed(self):
        """USB 卡除内容外的固定开销：标题行 + 间距 + 卡内上下 padding + 边框。"""
        try:
            head = tkfont.Font(font=FONT_B).metrics("linespace")
        except Exception:
            head = 16
        return head + 4 + 10 + 22

    def _font_line(self):
        try:
            return tkfont.Font(font=FONT).metrics("linespace")
        except Exception:
            return 16

    def _right_usb_min(self):
        """右栏 USB 卡的最小高度：固定开销 + 卡内一行内容。

        按字体度量算，不写死像素：系统字体放大后，固定像素会从「够一行」
        变成「连半行都放不下」，下限反而成了上限。
        """
        return self._right_usb_fixed() + self._font_line()

    def _right_reflow(self, _event=None):
        """右栏两卡按「日志优先」重新分配高度。

        先给日志留标题 + 4 行的位置，剩下的全给 USB 卡；USB 卡内容超出
        可用高度时走它自己的滚动条。反过来（USB 优先）就是本次 CI 失败的样子：
        字体 1.5/2.0 时 USB 卡请求高度能顶到 348/453px，把日志压成 9px 甚至不映射。

        空间连「USB 标题 + 日志标题」都放不下时（小屏 + 2.0 字体 + 展开诊断区），
        整张 USB 卡先让位，日志独占右栏 —— 日志是持续输出，看不见就等于工具瞎了；
        USB 卡是操作入口，窗口拉高或收诊断区就回来。
        """
        try:
            avail = self.col_right.winfo_height()
            body = getattr(self, "_usb_body", None)
            if avail <= 1 or body is None:
                return
            line = self._font_line()
            fixed = self._right_usb_fixed()
            outer = getattr(body, "card_outer", None)
            if outer is not None:
                # 空间连「USB 卡的自然高度 + 日志 4 行」都不够时，USB 卡先让位。
                # 阈值必须用卡片的**请求高度**，不能用 minsize：空间不足时
                # grid 会按请求高度分配（minsize 被忽略），于是日志只剩标题条。
                log_need = fixed + 6 * line
                if avail < outer.winfo_reqheight() + log_need + 10:
                    outer.grid_remove()
                    self.col_right.grid_rowconfigure(0, minsize=0)
                    return
                if not outer.grid_info():
                    outer.grid()
            natural = body.winfo_reqheight() + fixed
            usb = min(natural, max(self._right_usb_min(), avail - (fixed + 6 * line) - 10))
            self.col_right.grid_rowconfigure(0, minsize=int(usb))
        except Exception:
            pass


    def _card_x(self, parent, title, expand=False, action=None, scroll=False,
                grid_row=None):
        """卡片骨架。返回 (内容容器, 标题行右侧的动作按钮或 None)。

        action=(文案, 回调)：有些卡片标题行需要一个附属入口（比如场景预设的「！」），
        单独拉一行按钮会白占高度，放在标题右侧最省地方。

        scroll=True：卡片内容放进纵向可滚容器。右栏 USB 卡在「小屏 + 系统字体
        放大」时会比可用高度还高（字体放大后每个控件都变高，长路径还要换更多行），
        不滚就只能把下面的日志挤成 1px。

        grid_row：由调用方用 grid 排版（右栏要按权重分配高度），不给就用 pack。
        """
        outer = tk.Frame(parent, bg=BG)
        if grid_row is None:
            outer.pack(fill="both" if expand else "x", padx=14, pady=(0, 10))
        else:
            # 行高由右栏的 grid 权重决定，这里必须 nsew 把卡片撑满整行；
            # 用 "new" 只拉伸水平，卡片会保持请求高度、底下留一截空白，
            # 滚动容器也就跟着只有一点点高（实测 183 行的行高里卡片只有 47px）。
            outer.grid(row=grid_row, column=0, sticky="nsew",
                       padx=14, pady=(0, 10))
        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x", pady=(0, 4))
        tk.Label(head, text=title, font=FONT_B, bg=BG, fg=TEXT).pack(side="left")
        btn = None
        if action is not None:
            text, cmd = action
            btn = tk.Button(head, text=text, font=FONT_B, bg=BTN2, fg=ACCENT,
                            relief="flat", padx=8, pady=0, cursor="hand2",
                            activebackground=BTN2_HOVER, activeforeground=ACCENT,
                            bd=0, highlightthickness=1, highlightbackground=LINE,
                            command=cmd)
            btn.pack(side="right")
        card = tk.Frame(outer, bg=CARD, highlightbackground=LINE,
                        highlightthickness=1, bd=0)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=12, pady=10)
        if not scroll:
            return inner, btn
        body = self._scroll_host(inner)
        # 右栏按权重分高度时要能临时藏起整张卡（空间真的不够时保日志）。
        body.card_outer = outer
        return body, btn

    def _scroll_host(self, parent):
        """在卡片里造一个纵向滚动容器，返回内容 frame。

        与左栏那套的区别：这里没有独立的滚动条列（卡片宽度本来就不大），
        滚动条只在实际溢出时出现，且不挤占内容宽度 —— 用 place 浮在右侧。
        """
        # 请求高度压到 1px：卡片能分到多高由右栏的 grid 权重决定（见
        # `_right_reflow`）。留着 Canvas 默认的 265px 请求高度，grid 会先按它
        # 分配行高，把日志那一行挤到容器外。
        cv = tk.Canvas(parent, bg=CARD, bd=0, highlightthickness=0, takefocus=0,
                       height=1)
        cv.pack(side="left", fill="both", expand=True)
        sb = _scrollbar(parent, orient="vertical", command=cv.yview, width=10)
        cv.configure(yscrollcommand=lambda f, last: self._scroll_autoshow(cv, sb, f, last))
        body = tk.Frame(cv, bg=CARD)
        win = cv.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>",
                  lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>",
                lambda e: cv.itemconfigure(win, width=e.width))
        cv.bind("<MouseWheel>", lambda e: self._scroll_wheel_by(cv, e))
        body.bind("<MouseWheel>", lambda e: self._scroll_wheel_by(cv, e))
        return body

    def _scroll_autoshow(self, cv, sb, first, last):
        """内容装得下就收起滚动条；装不下就贴到内容右侧（挤占 10px 宽度）。

        不能用 place 浮在 Canvas 上：那是同一个父容器里的兄弟控件重叠，
        布局门禁会判红，而且浮层会盖住最后一列文字。
        """
        sb.set(first, last)
        try:
            need = not (float(first) <= 0.001 and float(last) >= 0.999)
            shown = bool(sb.winfo_manager())
            if need and not shown:
                sb.pack(side="right", fill="y")
            elif not need and shown:
                sb.pack_forget()
        except Exception:
            pass

    def _scroll_wheel_by(self, cv, event):
        try:
            if not cv.winfo_ismapped() or cv.yview() == (0.0, 1.0):
                return
            step = int(-(getattr(event, "delta", 0) or 0) / 120.0 * 3)
            if step:
                cv.yview_scroll(step, "units")
        except Exception:
            pass

    def _left_scroll_set(self, first, last):
        """滚动条位置 + 按需显隐。显隐本身会触发一次 Configure，
        所以用一个重入标记挡住，避免自己调自己。"""
        try:
            self.left_sb.set(first, last)
        except Exception:
            return
        if self._left_sb_busy:
            return
        need = not (float(first) <= 0.001 and float(last) >= 0.999)
        shown = bool(self.left_sb.winfo_manager())
        if need == shown:
            return
        self._left_sb_busy = True
        try:
            if need:
                self.left_sb.pack(side="right", fill="y")
            else:
                # 只收起滚动条，不主动 yview_moveto(0)：内容缩到装得下时
                # Tk 本来就会把视图夹回顶部，这里再拉一次反而危险 ——
                # 内容高度短暂波动（按钮重画）会让视图被莫名甩回开头。
                self.left_sb.pack_forget()
        except Exception:
            pass
        finally:
            self._left_sb_busy = False

    def _left_inner_resize(self, _event=None):
        """内容尺寸变化 → 更新可滚动范围（折叠卡片、增删自定义场景都会触发）"""
        try:
            self.left_canvas.configure(scrollregion=self.left_canvas.bbox("all"))
        except Exception:
            pass

    def _left_canvas_resize(self, event):
        """可视区变宽 → 内层同步变宽，卡片横向撑满"""
        try:
            self.left_canvas.itemconfigure(self.left_win, width=event.width)
        except Exception:
            pass

    def _left_hit(self, w, allow_canvas=True):
        """w 是否属于左栏滚动区。

        按「控件是不是左栏的后代」判断，而不是比对屏幕坐标：
        坐标法在弹窗盖住主窗口时会误判，而且测试里没法模拟指针位置。
        """
        try:
            while w is not None:
                if w is self.col_left:
                    return True
                if allow_canvas and w is self.left_canvas:
                    return True
                w = w.master
        except Exception:
            return False
        return False

    def _left_wheel(self, event):
        """滚轮翻左栏。

        只有指针真的落在左栏才处理：右栏的日志（Text）和接管范围列表
        （Listbox）都有各自的滚动，被这里抢走就没法滚了。
        """
        if not self._left_hit(getattr(event, "widget", None)):
            return
        try:
            if not self.left_canvas.winfo_ismapped():
                return
        except Exception:
            return
        delta = getattr(event, "delta", 0) or 0
        # Windows 一格 120；触控板 / 高精度滚轮会给更小的值，按比例折算成像素
        # （canvas 的 yscrollincrement 设成 1，"units" 就等于像素）
        step = int(-delta / 120.0 * 60)
        if not step:
            return
        try:
            self.left_canvas.yview_scroll(step, "units")
        except Exception:
            pass

    def _left_wheel_break(self, event):
        """给数字框用：滚轮落在 Spinbox 上时不要改数值，改成翻页。

        ttk.Spinbox 自带「滚轮 ±1」的类绑定，翻页时手一滑就把参数改了，
        而且改完没提示 —— 这类静默改参数比翻不动页更难受。
        """
        self._left_wheel(event)
        return "break"

    def _in_left_col(self, w):
        """w 是否在左栏内容里（不含 canvas 本身）—— 只有它们才需要滚进可视区"""
        return self._left_hit(w, allow_canvas=False)

    def _left_ensure_visible(self, w):
        """把左栏里的某个控件滚进可视区。

        展开「自定义参数」时内容是在折叠条下方长出来的，如果正好贴着窗口
        下边缘，点完看起来毫无反应 —— 所以展开后把它整块带进视野。
        """
        if not self._in_left_col(w):
            return
        try:
            self.left_canvas.update_idletasks()
            top = w.winfo_rooty() - self.col_left.winfo_rooty()
            bottom = top + w.winfo_height()
            view_h = self.left_canvas.winfo_height()
            total = self.col_left.winfo_height()
            if total <= view_h or view_h <= 1:
                return
            first, last = self.left_canvas.yview()
            cur_top, cur_bottom = first * total, last * total
            if top >= cur_top and bottom <= cur_bottom:
                return                              # 已经整块可见
            if bottom - top > view_h:
                # 比可视区还高（展开后的自定义参数就是这种）：对齐顶部，
                # 让用户从第一行参数开始看，而不是一展开就跳到最底下的保存栏
                target = top
            elif bottom > cur_bottom:
                target = bottom - view_h
            else:
                target = top
            target = max(0, min(target, total - view_h))
            self.left_canvas.yview_moveto(target / float(total))
        except Exception:
            pass

    def _card_fold(self, parent, title, collapsed=True, on_toggle=None):
        """可折叠卡片：标题行放在卡片里，收起时是一张只有标题的卡片（标准折叠条样式）。
        返回内容容器（与 _card 一致）。

        on_toggle：展开 / 收起时先回调一次。给「参数说明」小窗用 —— 卡片一收起，
        里面那些「！」按钮就跟着消失，飘在外面的说明窗得一起关掉。

        注意：tkinter 的事件不会自动冒泡到父控件（bindtags 里没有父 widget），
        所以 head 和它每个子控件都要各自绑定一次；但也绝不能重复绑定同一控件，
        否则点一下会触发两次 toggle —— 展开后立刻收起，表现为「点了没反应」。
        """
        outer = tk.Frame(parent, bg=BG)
        outer.pack(fill="x", padx=14, pady=(0, 10))

        card = tk.Frame(outer, bg=CARD, highlightbackground=LINE, highlightthickness=1, bd=0)
        card.pack(fill="x")
        head = tk.Frame(card, bg=CARD)
        head.pack(fill="x", padx=12, pady=(9, 8))
        arrow = tk.Label(head, text="▸", font=FONT_B, bg=CARD, fg=MUTED)
        arrow.pack(side="left")
        tk.Label(head, text=title, font=FONT_B, bg=CARD, fg=TEXT).pack(side="left", padx=(4, 0))
        hint = tk.Label(head, text="（点击展开）", font=FONT, bg=CARD, fg=MUTED)
        hint.pack(side="left", padx=(6, 0))

        inner = tk.Frame(card, bg=CARD)

        def toggle(_event=None):
            if on_toggle is not None:
                try:
                    on_toggle()
                except Exception:
                    pass
            # 用 winfo_manager() 而不是 winfo_ismapped()：前者只反映「有没有被 pack」，
            # 不受窗口当前是否可见影响，判断更准确（自检时窗口可能尚未显示）
            if inner.winfo_manager():
                inner.pack_forget()
                arrow.config(text="▸")
                hint.config(text="（点击展开）")
            else:
                inner.pack(fill="both", expand=True, padx=12, pady=(0, 10))
                arrow.config(text="▾")
                hint.config(text="（点击收起）")
                # 展开后的内容是在折叠条下方长出来的，贴着窗口下边缘时点完
                # 看不出任何变化 —— 等布局算完再把它整块滚进视野
                self.root.after(20, lambda: self._left_ensure_visible(card))

        for w in [head] + list(head.winfo_children()):
            w.bind("<Button-1>", toggle)
            try:
                w.configure(cursor="hand2")
            except Exception:
                pass
        self._last_fold_toggle = toggle
        # 记下内容容器：外部要判断这张卡片是收起还是展开（见 goto_new_scene）
        self._last_fold_inner = inner

        if collapsed:
            arrow.config(text="▸")
            hint.config(text="（点击展开）")
        else:
            inner.pack(fill="both", expand=True, padx=12, pady=(0, 10))
            arrow.config(text="▾")
            hint.config(text="（点击收起）")
        return inner
