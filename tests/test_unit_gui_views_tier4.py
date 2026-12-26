# -*- coding: utf-8 -*-
"""覆盖率第四档：规则/曲线面板的 Tk 视图构建路径（轻量假 widget，无真窗口）。

为什么不用真 Tk / cb 子进程（30s）
----------------------------------
`open_rules` / `open_chart` / `chart_draw` 主要是「把数据摆进控件」的机械
路径：真实窗口探针只覆盖默认空表，且要起 30s 子进程。这里注入假 tk / ttk
工厂，直接驱动这些路径，断言的是真值——列表行数与内容、曲线点数与颜色、
缺表/异常时不抛出去——而不是「调了某函数」。与第三档（纯逻辑/防御分支）
互补，都不改产品代码。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))
import rules as RG  # noqa: E402
import chart as CH  # noqa: E402

pytestmark = pytest.mark.unit


class _Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, v):
        self.value = v


class _Widget:
    """通用假控件：记录 children / 配置 / 画线，够面板构建用。"""

    def __init__(self, *a, **kw):
        self.kw = dict(kw)
        self.children = []
        self.configs = []
        self.bindings = {}
        self.lines = []
        self.texts = []
        self.rects = []
        self.rows = {}
        self.headings = {}
        self.columns = {}
        self.selection_result = ()
        self.destroyed = False
        self._w = 640
        self._h = 220

    def title(self, *_a):
        pass

    def pack(self, *a, **kw):
        return self

    def pack_forget(self):
        pass

    def grid(self, *a, **kw):
        return self

    def config(self, **kw):
        self.configs.append(kw)
        self.kw.update(kw)

    configure = config

    def bind(self, seq, fn):
        self.bindings[seq] = fn

    def destroy(self):
        self.destroyed = True

    def deiconify(self):
        pass

    def lift(self):
        pass

    def transient(self, *_a):
        pass

    def protocol(self, *_a):
        pass

    def winfo_width(self):
        return self._w

    def winfo_height(self):
        return self._h

    # Canvas
    def delete(self, *_a):
        self.lines = []
        self.texts = []
        self.rects = []

    def create_line(self, *_a, **kw):
        self.lines.append(kw)

    def create_text(self, *_a, **kw):
        self.texts.append(kw)

    def create_rectangle(self, *_a, **kw):
        self.rects.append(kw)

    # Treeview
    def heading(self, col, **kw):
        self.headings[col] = kw

    def column(self, col, **kw):
        self.columns[col] = kw

    def insert(self, parent, index, iid=None, values=()):
        self.rows[str(iid)] = values

    def get_children(self):
        return list(self.rows)

    def selection(self):
        return self.selection_result


class _FakeTk:
    def __init__(self):
        self.Toplevel = _Widget
        self.Frame = _Widget
        self.Label = _Widget
        self.Entry = _Widget
        self.Button = _Widget
        self.Canvas = _Widget
        self.StringVar = _Var

    @staticmethod
    def _noop(*_a, **_kw):
        return None


class _FakeTtk:
    Treeview = _Widget
    Combobox = _Widget


class _AppMixin:
    """提供 mixin 依赖的 App 侧能力：_set 与 root。"""

    def _set(self, w, **opts):
        w.config(**opts)


def _rules_app(monkeypatch):
    monkeypatch.setattr(RG, "tk", _FakeTk())
    monkeypatch.setattr(RG, "ttk", _FakeTtk())
    app = type("RulesApp", (_AppMixin, RG.RulesMixin), {})()
    app.root = _Widget()
    return app


def test_open_rules_builds_table_and_form_with_rules(monkeypatch):
    rule, err = RG.RULES.normalize_rule(
        {"match": "a.com", "profile": {"down_kbps": 100}, "faults": {}})
    assert err is None
    monkeypatch.setattr(RG.RULES, "get_rules", lambda: [rule])
    app = _rules_app(monkeypatch)
    app.open_rules()
    assert app.rules_win is not None
    assert len(app.rules_tree.rows) == 1
    assert app.rules_tree.rows["0"][0] == "a.com"
    assert "下行 100" in app.rules_tree.rows["0"][2]
    assert app.rule_vars["match"].get() == ""   # 表单初始为空
    # 二次打开应复用窗口（deiconify 路径）
    win = app.rules_win
    app.open_rules()
    assert app.rules_win is win


def test_rules_fill_form_from_selected_row(monkeypatch):
    rule, err = RG.RULES.normalize_rule(
        {"match": "b.com", "port": 443, "profile": {"up_kbps": 200},
         "faults": {"rst": {"pct": 100}}})
    assert err is None
    monkeypatch.setattr(RG.RULES, "get_rules", lambda: [rule])
    app = _rules_app(monkeypatch)
    app.open_rules()
    app.rules_tree.selection_result = ("0",)
    app._rules_fill_form()
    assert app.rule_vars["match"].get() == "b.com"
    assert app.rule_vars["port"].get() == 443
    assert app.rule_vars["fault"].get() == "立即断开(RST)"


def test_rules_fill_form_bad_selection_is_noop(monkeypatch):
    monkeypatch.setattr(RG.RULES, "get_rules", lambda: [{"match": "x"}])
    app = _rules_app(monkeypatch)
    app.open_rules()
    app.rules_tree.selection_result = ("not-an-int",)
    app._rules_fill_form()  # 不应抛
    app.rules_tree.selection_result = ("99",)
    app._rules_fill_form()  # 越界也不应抛


def test_rules_tooltip_and_close(monkeypatch):
    monkeypatch.setattr(RG.RULES, "get_rules", lambda: [])
    app = _rules_app(monkeypatch)
    app.open_rules()
    app._rules_tip("提示")
    assert "提示" in app.lab_rules_tip.kw["text"]
    app._rules_tip("错误", error=True)
    assert app.lab_rules_tip.kw["fg"] == RG.WARN
    win = app.rules_win
    app.close_rules()
    assert app.rules_win is None and win.destroyed
    app.close_rules()  # 幂等


def test_chart_open_draw_and_close(monkeypatch):
    monkeypatch.setattr(CH, "tk", _FakeTk())
    app = type("ChartApp", (_AppMixin, CH.ChartMixin), {})()
    app.root = _Widget()
    app.chart_sample((100, 50))
    app.chart_sample((200, 80))
    app.open_chart()
    assert app._chart_win is not None
    app.chart_draw()
    canvas = app._chart_canvas
    # 三条网格 + 上下行两条曲线
    assert len(canvas.lines) >= 5
    colors = [ln.get("fill") for ln in canvas.lines]
    assert CH.ACCENT in colors and CH.OK in colors
    assert "最近 2 点" in app.lab_chart.kw["text"]
    win = app._chart_win
    app.open_chart()   # 复用窗口
    assert app._chart_win is win
    app.close_chart()
    assert app._chart_win is None and win.destroyed
    app.close_chart()  # 幂等


def test_chart_draw_with_canvas_error_degrades(monkeypatch):
    """winfo_* 抛异常时退回默认尺寸，曲线照画。"""
    monkeypatch.setattr(CH, "tk", _FakeTk())
    app = type("ChartApp", (_AppMixin, CH.ChartMixin), {})()
    app.root = _Widget()
    app.chart_sample((10, 5))
    app.chart_sample((20, 8))
    app.open_chart()
    canvas = app._chart_canvas
    canvas.winfo_width = lambda: (_ for _ in ()).throw(RuntimeError("gone"))
    app.chart_draw()
    assert "最近 2 点" in app.lab_chart.kw["text"]
