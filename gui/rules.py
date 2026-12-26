# -*- coding: utf-8 -*-
"""按域名/端口的差异化规则编辑面板（Windows，opt-in）。

规则层本身在 `wn_rules.py`（纯数据，默认空规则零行为变化），控制口是
`/api/rules`，此前只能靠 CLI/curl 用。本面板把它暴露给 GUI：查看当前规则、
添加（目标 + 端口 + 常用参数 + 连接级故障）、删除、整批保存。

这里只覆盖常用参数（上下行带宽、延迟、丢包）与故障类型；完整 20 项参数仍可
用 `tools/wn_config.py` 或 `/api/rules` 编辑 —— GUI 不重复造一套参数编辑器。
纯函数（摘要 / 表单↔规则转换）不碰 Tk，便于单测。
"""
import tkinter as tk
from tkinter import ttk

import wn_rules as RULES
import wn_conf as CF
from wn_scope import log_event

from gui.theme import (BG, TEXT, MUTED, ACCENT, BTN2, FONT, FONT_B, WARN, OK, center_popup)


def rule_full_detail(rule):
    """一条规则的完整参数只读视图：20 项参数中所有非默认值 + 故障详情。

    编辑面板只放常用 4 项；完整 20 项参数可经 /api/rules 下发。这里把规则里
    profile 的全部非默认项按 spec 顺序列出来，用户能核对「这条规则到底改了什么」，
    不会误以为面板上看不到的参数没生效。纯函数，可脱离 Tk 单测。
    """
    prof = rule.get("profile") or {}
    lines = []
    for spec in CF.PARAM_SPECS:
        key = spec["key"]
        val = prof.get(key, 0)
        if val not in (None, 0, 0.0):
            lines.append("· %s：%s%s" % (spec["label"], val, spec.get("unit") or ""))
    faults = rule.get("faults") or {}
    if faults:
        lines.append("连接级故障：")
        for k, v in faults.items():
            lines.append("· %s：%s" % (FAULT_LABELS.get(k, k), v))
    return "\n".join(lines) if lines else "（默认参数，无故障）"

FAULT_LABELS = {
    "": "无",
    "status": "指定状态码",
    "rst": "立即断开(RST)",
    "half_open": "挂起后断开",
    "slow_body": "慢响应体",
}
FAULT_LABEL_TO_KEY = {v: k for k, v in FAULT_LABELS.items()}


def fault_key(value):
    """Combobox 显示中文标签，内部一律用 key；两种输入都接受。"""
    v = (value or "").strip()
    if v in FAULT_LABELS:
        return v
    return FAULT_LABEL_TO_KEY.get(v, "")


def fault_name(faults):
    """从 faults 字典里取首要故障名（GUI 一次只显示一种，与表单一致）。"""
    for name in ("status", "rst", "half_open", "slow_body"):
        if name in faults:
            return name
    return ""


def rule_summary(rule):
    """一条规则的人类可读摘要；只列非默认的关键项，避免所有参数全铺出来。"""
    prof = rule.get("profile") or {}
    bits = []
    for key, label, unit in (("down_kbps", "下行", "kbps"),
                             ("up_kbps", "上行", "kbps"),
                             ("latency_down_ms", "延迟", "ms"),
                             ("loss_pct", "丢包", "%")):
        v = prof.get(key)
        if v not in (None, 0, 0.0):
            bits.append("%s %s%s" % (label, v, unit))
    f = fault_name(rule.get("faults") or {})
    if f:
        extra = ""
        if f == "status":
            # normalize_rule 把 status 收敛成 {"code": N, "pct": P}；摘要只显示码
            st = rule.get("faults", {}).get("status")
            if isinstance(st, dict):
                extra = str(st.get("code", ""))
            elif st not in (None, ""):
                extra = str(st)
        bits.append(FAULT_LABELS.get(f, f) + ((" " + extra) if extra else ""))
    return "、".join(bits) if bits else "（默认参数）"


def rule_to_form(rule):
    """规则 → 表单字段（编辑回填用）。"""
    prof = rule.get("profile") or {}
    faults = rule.get("faults") or {}
    f = fault_name(faults)
    st = faults.get("status")
    status_code = st.get("code", "") if isinstance(st, dict) else st
    return {
        "match": rule.get("match", ""),
        "port": rule.get("port") or "",
        "down_kbps": prof.get("down_kbps", 0),
        "up_kbps": prof.get("up_kbps", 0),
        "latency_down_ms": prof.get("latency_down_ms", 0),
        "loss_pct": prof.get("loss_pct", 0),
        "fault": f,
        "status": status_code if f == "status" else "",
    }


def form_to_rule(form):
    """表单字段 → 交给 normalize_rule 的原始规则。空值收敛成 0。"""
    def num(key):
        v = form.get(key, 0)
        try:
            return float(v) if v not in ("", None) else 0
        except (TypeError, ValueError):
            return 0

    raw = {
        "match": (form.get("match") or "").strip(),
        "profile": {
            "down_kbps": num("down_kbps"),
            "up_kbps": num("up_kbps"),
            "latency_down_ms": num("latency_down_ms"),
            "loss_pct": num("loss_pct"),
        },
    }
    port = form.get("port")
    if port not in ("", None):
        try:
            raw["port"] = int(port)
        except (TypeError, ValueError):
            raw["port"] = port  # 交给 normalize_rule 报错
    fault = fault_key(form.get("fault"))
    if fault:
        if fault == "status":
            # GUI 输入框给的是字符串；normalize_rule 要求 int 状态码
            code = form.get("status")
            try:
                code = int(code)
            except (TypeError, ValueError):
                pass  # 保留原值，让 normalize_rule 报「status 必须是 100-599」
            raw["faults"] = {"status": code}
        elif fault == "slow_body":
            # normalize_rule 对 slow_body 要求显式 ms（无默认），给一个可用值
            raw["faults"] = {"slow_body": {"ms": 500, "pct": 100}}
        else:
            # rst / half_open 用 dict，避免 True 被 int(True)=1 当成 pct=1
            raw["faults"] = {fault: {"pct": 100}}
    return raw


class RulesMixin:
    """按域名规则编辑面板。仅供 App 多继承使用，不单独实例化。"""

    def open_rules(self):
        if getattr(self, "rules_win", None) is not None:
            try:
                self.rules_win.deiconify()
                self.rules_win.lift()
                return
            except Exception:
                self.rules_win = None
        win = tk.Toplevel(self.root)
        win.title("按域名规则（高级）")
        win.configure(bg=BG)
        self.rules_win = win
        try:
            win.transient(self.root)
        except Exception:
            pass

        tk.Label(win, text="按目标主机/端口施加不同参数（整机接管按 DNS 解析生效，HTTP 级故障仅代理模式；默认空规则不改行为）",
                 font=FONT, bg=BG, fg=MUTED, wraplength=620, justify="left").pack(
                     fill="x", padx=12, pady=(10, 6))
        cols = ("match", "port", "summary")
        tree = ttk.Treeview(win, columns=cols, show="headings", height=8)
        for c, title in zip(cols, ("目标主机", "端口", "参数 / 故障")):
            tree.heading(c, text=title)
        tree.column("match", width=220)
        tree.column("port", width=70)
        tree.column("summary", width=320)
        tree.pack(fill="both", padx=12, pady=4)
        self.rules_tree = tree

        form = tk.Frame(win, bg=BG)
        form.pack(fill="x", padx=12, pady=6)
        self.rule_vars = {
            "match": tk.StringVar(), "port": tk.StringVar(),
            "down_kbps": tk.StringVar(value="0"), "up_kbps": tk.StringVar(value="0"),
            "latency_down_ms": tk.StringVar(value="0"), "loss_pct": tk.StringVar(value="0"),
            "fault": tk.StringVar(value=""), "status": tk.StringVar(value=""),
        }
        labels = (("match", "目标主机"), ("port", "端口"),
                  ("down_kbps", "下行kbps"), ("up_kbps", "上行kbps"),
                  ("latency_down_ms", "延迟ms"), ("loss_pct", "丢包%"))
        for i, (key, text) in enumerate(labels):
            tk.Label(form, text=text, font=FONT, bg=BG, fg=TEXT).grid(row=0, column=i * 2, sticky="w")
            tk.Entry(form, textvariable=self.rule_vars[key], width=10).grid(row=0, column=i * 2 + 1, padx=(2, 8))
        tk.Label(form, text="故障", font=FONT, bg=BG, fg=TEXT).grid(row=1, column=0, sticky="w")
        fault_box = ttk.Combobox(form, textvariable=self.rule_vars["fault"],
                                 values=list(FAULT_LABELS.values()), state="readonly", width=14)
        fault_box.grid(row=1, column=1, sticky="w")
        tk.Label(form, text="状态码", font=FONT, bg=BG, fg=TEXT).grid(row=1, column=2, sticky="w")
        tk.Entry(form, textvariable=self.rule_vars["status"], width=8).grid(row=1, column=3)

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=12, pady=(2, 10))
        tk.Button(bar, text="添加 / 更新", font=FONT, bg=ACCENT, fg="white", relief="flat",
                  command=self._rules_upsert).pack(side="left")
        tk.Button(bar, text="删除所选", font=FONT, bg=BTN2, fg=TEXT, relief="flat",
                  command=self._rules_delete).pack(side="left", padx=6)
        tk.Button(bar, text="保存并生效", font=FONT_B, bg=OK, fg="white", relief="flat",
                  command=self._rules_save).pack(side="left", padx=6)
        tk.Button(bar, text="查看完整参数", font=FONT, bg=BTN2, fg=TEXT, relief="flat",
                  command=self.show_rule_full).pack(side="left", padx=6)
        self.lab_rules_tip = tk.Label(win, text="", font=FONT, bg=BG, fg=MUTED,
                                      wraplength=600, justify="left")
        self.lab_rules_tip.pack(fill="x", padx=12, pady=(0, 10))
        tree.bind("<<TreeviewSelect>>", lambda _e: self._rules_fill_form())
        try:
            win.protocol("WM_DELETE_WINDOW", self.close_rules)
        except Exception:
            pass
        center_popup(win, self.root)
        self.reload_rules()

    def reload_rules(self):
        tree = getattr(self, "rules_tree", None)
        if tree is None:
            return
        for i in tree.get_children():
            tree.delete(i)
        for i, r in enumerate(RULES.get_rules()):
            tree.insert("", "end", iid=str(i),
                        values=(r.get("match", ""),
                                r.get("port") or "—", rule_summary(r)))

    def _rules_fill_form(self):
        tree = getattr(self, "rules_tree", None)
        sel = tree.selection() if tree is not None else ()
        if not sel:
            return
        try:
            # 列表显示的是待提交列表（_rules_pending）时，回填也必须读同一份，
            # 否则选中刚编辑但未保存的规则，表单会跳回已生效的旧值。
            pending = getattr(self, "_rules_pending", None)
            rules = pending if pending is not None else RULES.get_rules()
            rule = rules[int(sel[0])]
        except (ValueError, IndexError, TypeError):
            return
        form = rule_to_form(rule)
        for key, var in self.rule_vars.items():
            val = form.get(key, "")
            if key == "fault" and val:
                # 内部存 key，Combobox 显示中文标签
                val = FAULT_LABELS.get(val, val)
            var.set(val)

    def _rules_upsert(self):
        form = {k: v.get() for k, v in self.rule_vars.items()}
        raw = form_to_rule(form)
        rule, err = RULES.normalize_rule(raw)
        if err:
            self._rules_tip("规则无效：" + err, error=True)
            return
        pending = getattr(self, "_rules_pending", None)
        current = list(pending) if pending is not None else RULES.get_rules()
        # 同 match+port 视为更新，否则追加（只在内存里，点保存才写引擎）
        key = (rule["match"], rule["port"])
        replaced = False
        for i, r in enumerate(current):
            if (r.get("match"), r.get("port")) == key:
                current[i] = rule
                replaced = True
                break
        if not replaced:
            current.append(rule)
        self._rules_pending = current
        self._show_pending(current)
        self._rules_tip("已%s，点「保存并生效」才会应用" % ("更新" if replaced else "添加"))

    def _rules_delete(self):
        tree = getattr(self, "rules_tree", None)
        sel = tree.selection() if tree is not None else ()
        if not sel:
            return
        pending = getattr(self, "_rules_pending", None)
        current = list(pending) if pending is not None else RULES.get_rules()
        for iid in sorted(sel, reverse=True):
            try:
                current.pop(int(iid))
            except (ValueError, IndexError):
                pass
        self._rules_pending = current
        self._show_pending(current)
        self._rules_tip("已删除，点「保存并生效」才会应用")

    def _show_pending(self, rules):
        tree = getattr(self, "rules_tree", None)
        if tree is None:
            return
        for i in tree.get_children():
            tree.delete(i)
        for i, r in enumerate(rules):
            tree.insert("", "end", iid=str(i),
                        values=(r.get("match", ""), r.get("port") or "—", rule_summary(r)))

    def _rules_save(self):
        rules = getattr(self, "_rules_pending", None)
        if rules is None:
            self._rules_tip("没有待保存的改动")
            return
        try:
            applied = RULES.set_rules(rules)
        except ValueError as e:
            self._rules_tip("保存失败：" + str(e), error=True)
            return
        self._rules_pending = None
        self.reload_rules()
        # 与控制口 POST /api/rules 同一条事件文案：GUI 保存也要进事件时间线/报告
        log_event("config", "按域名规则已更新（%d 条）" % len(applied))
        self._rules_tip("已生效：%d 条规则（只影响新建连接）" % len(applied))

    def _rules_tip(self, text, error=False):
        lab = getattr(self, "lab_rules_tip", None)
        if lab is not None:
            try:
                lab.config(text=text, fg=WARN if error else MUTED)
            except Exception:
                pass

    def show_rule_full(self):
        """只读查看选中规则的完整 20 项参数（当前面板只编辑常用 4 项）。"""
        tree = getattr(self, "rules_tree", None)
        sel = tree.selection() if tree is not None else ()
        if not sel:
            self._rules_tip("先选中一条规则，再看完整参数")
            return
        pending = getattr(self, "_rules_pending", None)
        rules = pending if pending is not None else RULES.get_rules()
        try:
            rule = rules[int(sel[0])]
        except (ValueError, IndexError, TypeError):
            return
        win = getattr(self, "rule_full_win", None)
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        win = tk.Toplevel(self.root)
        win.title("规则完整参数（只读）")
        win.configure(bg=BG)
        self.rule_full_win = win
        try:
            win.transient(self.root)
        except Exception:
            pass
        tk.Label(win, text="目标：%s%s" % (rule.get("match", ""),
                                         (" : %s" % rule["port"]) if rule.get("port") else ""),
                 font=FONT_B, bg=BG, fg=TEXT, anchor="w").pack(fill="x", padx=12, pady=(10, 4))
        body = tk.Text(win, font=FONT, bg="white", fg=TEXT, height=12, width=54,
                       relief="flat", wrap="word", takefocus=0)
        body.insert("end", rule_full_detail(rule))
        body.configure(state="disabled")
        body.pack(fill="both", expand=True, padx=12, pady=2)
        tk.Label(win, text="此处只读；完整 20 项参数可通过 /api/rules 或 tools/wn_config.py 编辑。",
                 font=FONT, bg=BG, fg=MUTED, wraplength=420, justify="left").pack(
                     fill="x", padx=12, pady=(0, 10))
        try:
            win.protocol("WM_DELETE_WINDOW", self.close_rule_full)
        except Exception:
            pass
        center_popup(win, self.root)

    def close_rule_full(self):
        win = getattr(self, "rule_full_win", None)
        if win is None:
            return
        try:
            win.destroy()
        except Exception:
            pass
        self.rule_full_win = None

    def close_rules(self):
        self.close_rule_full()
        win = getattr(self, "rules_win", None)
        if win is None:
            return
        try:
            win.destroy()
        except Exception:
            pass
        self.rules_win = None
