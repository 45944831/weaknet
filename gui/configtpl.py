# -*- coding: utf-8 -*-
"""「配置模板」二级弹窗：自定义场景与组合的导出 / 导入（从 weaknet_gui.py 拆分）。

配置模板的纯逻辑在根模块 `wn_config_tpl.py`（GUI 与 CLI 共用同一份真源）：
导出从控制口只读接口取数，导入默认只校验、必须经用户确认才下发，
导入按「模板副本」语义为本机分配新 id，不覆盖已有场景/组合（勾选规则时整批覆盖规则）。本模块只负责 Tk 视图与文件对话框。
"""
import json
import tkinter as tk
from tkinter import filedialog, messagebox

import weaknet as W
import wn_config_tpl as TPL
from gui.theme import BG, TEXT, MUTED, ACCENT, BTN2, ERR, FONT, FONT_B, center_popup


def tpl_base_url():
    """本机控制口地址（与 GUI 实际监听端口一致，不写死 8899）。"""
    return "http://127.0.0.1:%d" % W.G.ctrl_port


def read_tpl_plan(path, allow_other_spec=False, include_rules=False):
    """读模板文件 → 校验 → 下发计划。纯逻辑，可脱离 Tk 单测。"""
    with open(path, "r", encoding="utf-8") as f:
        bundle = json.load(f)
    TPL.validate(bundle, allow_other_spec)
    return TPL.import_plan(bundle, include_rules=include_rules), bundle


class ConfigTplMixin:
    """配置模板导出 / 导入入口。仅供 App 多继承使用，不单独实例化。"""

    def open_config_tpl(self):
        if getattr(self, "tpl_win", None) is not None:
            try:
                self.tpl_win.deiconify()
                self.tpl_win.lift()
                return
            except Exception:
                self.tpl_win = None
        win = tk.Toplevel(self.root)
        win.title("配置模板（导出 / 导入）")
        win.configure(bg=BG)
        self.tpl_win = win
        try:
            win.transient(self.root)
        except Exception:
            pass
        tk.Label(win, text="把自定义场景与弱网组合存成一份 JSON 模板，换机或分享给同事；"
                 "导入默认只校验，确认后为本机新建副本，不覆盖已有场景与组合。",
                 font=FONT, bg=BG, fg=MUTED, wraplength=480,
                 justify="left").pack(fill="x", padx=14, pady=(12, 8))
        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=14, pady=(0, 6))
        tk.Button(bar, text="导出配置模板", font=FONT_B, bg=ACCENT, fg="white",
                  relief="flat", padx=12, pady=6, cursor="hand2",
                  command=self.export_config_tpl).pack(side="left")
        tk.Button(bar, text="导入配置模板", font=FONT_B, bg=BTN2, fg=TEXT,
                  relief="flat", padx=12, pady=6, cursor="hand2",
                  command=self.import_config_tpl).pack(side="left", padx=(8, 0))
        self.tpl_include_rules = tk.BooleanVar(value=False)
        tk.Checkbutton(win, text="□ 包含按域名规则（仅 Windows；导入勾选会覆盖本机规则）",
                       font=FONT, bg=BG, fg=MUTED, selectcolor=BG,
                       variable=self.tpl_include_rules).pack(anchor="w", padx=14, pady=(0, 6))
        self.lab_tpl_tip = tk.Label(win, text="", font=FONT, bg=BG, fg=MUTED,
                                    wraplength=480, justify="left")
        self.lab_tpl_tip.pack(fill="x", padx=14, pady=(0, 12))
        try:
            win.protocol("WM_DELETE_WINDOW", self.close_config_tpl)
        except Exception:
            pass
        center_popup(win, self.root)

    def _tpl_tip(self, text, error=False):
        lab = getattr(self, "lab_tpl_tip", None)
        if lab is not None:
            try:
                lab.config(text=text, fg=ERR if error else MUTED)
            except Exception:
                pass

    def export_config_tpl(self):
        base = tpl_base_url()
        try:
            bundle = TPL.export_config(base, include_rules=bool(self.tpl_include_rules.get()))
        except Exception as e:
            messagebox.showerror("导出配置模板", "读取本机配置失败：\n%s" % e)
            return
        path = filedialog.asksaveasfilename(
            title="导出配置模板", defaultextension=".json",
            initialfile="weaknet_config.json",
            filetypes=[("JSON 配置模板", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                json.dump(bundle, f, ensure_ascii=False, indent=2)
        except OSError as e:
            messagebox.showerror("导出配置模板", "保存失败：\n%s" % e)
            return
        W.log_event("export", "已导出配置模板：" + path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1])
        self._tpl_tip("已导出 %d 个自定义场景 / %d 个组合%s"
                      % (len(bundle["presets"]), len(bundle["combos"]),
                         " / %d 条规则" % len(bundle["rules"]) if "rules" in bundle else ""))

    def import_config_tpl(self):
        path = filedialog.askopenfilename(
            title="导入配置模板",
            filetypes=[("JSON 配置模板", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with_rules = bool(self.tpl_include_rules.get())
            plan, bundle = read_tpl_plan(path, include_rules=with_rules)
        except (OSError, ValueError, TPL.ConfigError) as e:
            messagebox.showerror("导入配置模板", "模板无效：\n%s" % e)
            return
        tip = "校验通过：%d 项配置（%d 个自定义场景 / %d 个组合）。\n\n" \
              "下发后会为本机新建场景与组合（不覆盖已有项，组合里的自定义场景引用会自动指向新场景）" % (
                  len(plan), len(bundle["presets"]), len(bundle["combos"]))
        if with_rules and bundle.get("rules"):
            tip += "，并整批覆盖本机 %d 条按域名规则" % len(bundle["rules"])
        elif with_rules:
            tip += "（模板未包含按域名规则）"
        if not messagebox.askyesno("导入配置模板", tip + "，是否继续？"):
            return
        try:
            TPL.apply_plan(plan, tpl_base_url())
        except Exception as e:
            messagebox.showerror("导入配置模板", "下发失败：\n%s" % e)
            return
        W.log_event("config", "已导入配置模板（%d 项）" % len(plan))
        self._tpl_tip("已下发 %d 项配置，场景与组合列表已刷新" % len(plan))
        try:
            self.reload_mine()
            self.reload_combo()
        except Exception:
            pass

    def close_config_tpl(self):
        win = getattr(self, "tpl_win", None)
        if win is None:
            return
        try:
            win.destroy()
        except Exception:
            pass
        self.tpl_win = None
