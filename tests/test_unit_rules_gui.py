# -*- coding: utf-8 -*-
"""规则 GUI 的纯逻辑：摘要、表单↔规则转换、增删改内存态。

真值来自 wn_rules 的契约（normalize_rule 的输出结构、端口/故障的合法值），
不碰真实 Tk 窗口。GUI 构建与按钮回调由布局/探针层覆盖，这里只守住
「用户填的表单能正确转成规则、状态流转不丢改动」。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))
import rules as RG  # noqa: E402
import wn_rules as RULES  # noqa: E402

pytestmark = pytest.mark.unit


def _rule(match="example.com", port=None, **kw):
    # normalize_rule 要求 profile 或 faults 至少有一个；默认给一个占位参数。
    # 显式 profile 优先；否则剩余 kw 视为 profile 参数（down_kbps=500 等）。
    profile = kw.pop("profile", None)
    faults = kw.pop("faults", {})
    if profile is None:
        profile = dict(kw) or {"jitter_ms": 0}
    raw = {"match": match, "port": port, "profile": profile, "faults": faults}
    rule, err = RULES.normalize_rule(raw)
    assert err is None, err
    return rule


def test_fault_name_priority():
    assert RG.fault_name({}) == ""
    assert RG.fault_name({"rst": True}) == "rst"
    # 多个故障时 GUI 只显示第一个，与表单「一次一种」一致
    assert RG.fault_name({"slow_body": True, "rst": True}) == "rst"


def test_rule_summary_lists_only_nondefault_and_fault():
    assert RG.rule_summary(_rule()) == "（默认参数）"
    s = RG.rule_summary(_rule(down_kbps=500, loss_pct=10, faults={"rst": 100}))
    assert "下行 500kbps" in s and "丢包 10%" in s and "RST" in s
    s2 = RG.rule_summary(_rule(faults={"status": 503}))
    assert "指定状态码" in s2 and "503" in s2


def test_form_roundtrip_keeps_match_port_params_and_fault():
    rule = _rule("cdn.example.com", 443, down_kbps=800, latency_down_ms=120,
                 faults={"slow_body": {"ms": 500, "pct": 100}})
    form = RG.rule_to_form(rule)
    assert form["match"] == "cdn.example.com" and form["port"] == 443
    assert form["down_kbps"] == 800 and form["latency_down_ms"] == 120
    rebuilt, err = RULES.normalize_rule(RG.form_to_rule(form))
    assert err is None and rebuilt["match"] == "cdn.example.com"
    assert rebuilt["port"] == 443
    # slow_body 归一化成 {"ms":..., "pct":...}，不是裸 True（True 会被当 pct=1）
    assert rebuilt["faults"]["slow_body"]["pct"] == 100
    assert rebuilt["profile"]["down_kbps"] == 800


def test_form_to_rule_empty_values_become_zero():
    raw = RG.form_to_rule({"match": "x.com", "port": "", "down_kbps": "",
                           "loss_pct": "abc", "fault": ""})
    assert raw["profile"]["down_kbps"] == 0 and raw["profile"]["loss_pct"] == 0
    assert "port" not in raw and "faults" not in raw


def test_form_to_rule_status_carries_code():
    raw = RG.form_to_rule({"match": "x.com", "fault": "status", "status": "429"})
    # GUI 输入框是字符串；normalize_rule 要求 int，表单层就先转好
    assert raw["faults"] == {"status": 429}
    rule, err = RULES.normalize_rule(raw)
    assert err is None and rule["faults"]["status"]["code"] == 429
    assert "429" in RG.rule_summary(rule)


class _Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, v):
        self.value = v


class _FakeTree:
    def __init__(self):
        self.rows = {}

    def get_children(self):
        return list(self.rows)

    def delete(self, iid):
        self.rows.pop(iid, None)

    def insert(self, parent, index, iid=None, values=()):
        self.rows[str(iid)] = values

    def selection(self):
        return ()


def _app():
    """假 App：只带规则数据流依赖的字段，无 Tk。"""
    o = RG.RulesMixin.__new__(RG.RulesMixin)
    o.rules_tree = _FakeTree()
    o.rule_vars = {k: _Var(v) for k, v in {
        "match": "", "port": "", "down_kbps": "0", "up_kbps": "0",
        "latency_down_ms": "0", "loss_pct": "0", "fault": "", "status": "",
    }.items()}
    o.lab_rules_tip = type("L", (), {"config": lambda self, **kw: None})()
    o._rules_pending = None
    return o


def test_upsert_adds_then_updates_same_key(monkeypatch):
    monkeypatch.setattr(RULES, "get_rules", lambda: [])
    o = _app()
    o.rule_vars["match"].set("a.com")
    o._rules_upsert()
    assert len(o._rules_pending) == 1
    o.rule_vars["down_kbps"].set("300")
    o._rules_upsert()
    assert len(o._rules_pending) == 1, "同一 match+port 应更新而不是重复添加"
    assert o._rules_pending[0]["profile"]["down_kbps"] == 300


def test_upsert_rejects_invalid_and_keeps_pending(monkeypatch):
    monkeypatch.setattr(RULES, "get_rules", lambda: [])
    o = _app()
    o.rule_vars["match"].set("")   # 缺 match，normalize_rule 会拒绝
    o._rules_upsert()
    assert o._rules_pending is None


def test_save_applies_pending_and_clears(monkeypatch):
    applied = []

    def fake_set(rules):
        applied.extend(rules)
        return [dict(r) for r in rules]

    monkeypatch.setattr(RULES, "set_rules", fake_set)
    monkeypatch.setattr(RULES, "get_rules", lambda: [])
    o = _app()
    o.rule_vars["match"].set("b.com")
    o._rules_upsert()
    o._rules_save()
    assert len(applied) == 1 and applied[0]["match"] == "b.com"
    assert o._rules_pending is None, "保存后应清空待提交态"


def test_save_without_pending_is_noop(monkeypatch):
    called = []
    monkeypatch.setattr(RULES, "set_rules", lambda r: called.append(r))
    _app()._rules_save()
    assert called == []


def test_fill_form_reads_pending_rules_when_editing(monkeypatch):
    """列表显示待提交规则时，选中回填也要读待提交列表，不能跳回已生效旧值"""
    active = _rule(down_kbps=999)
    pending = [_rule(down_kbps=123)]
    monkeypatch.setattr(RULES, "get_rules", lambda: [active])
    o = _app()
    o._rules_pending = pending
    o.rules_tree.selection = lambda: ("0",)
    o._rules_fill_form()
    assert o.rule_vars["down_kbps"].get() == 123


def test_save_logs_config_event(monkeypatch):
    events = []
    monkeypatch.setattr(RG, "log_event", lambda t, m: events.append((t, m)))
    monkeypatch.setattr(RULES, "set_rules", lambda r: [dict(x) for x in r])
    monkeypatch.setattr(RULES, "get_rules", lambda: [])
    o = _app()
    o.rule_vars["match"].set("log.test")
    o._rules_upsert()
    o._rules_save()
    assert events == [("config", "按域名规则已更新（1 条）")]


def test_upsert_accumulates_multiple_rules_before_save(monkeypatch):
    """连续添加两条不同规则都必须留在待提交列表里，不能被第二次 upsert 覆盖"""
    monkeypatch.setattr(RULES, "get_rules", lambda: [])
    o = _app()
    o.rule_vars["match"].set("a.com")
    o._rules_upsert()
    o.rule_vars["match"].set("b.com")
    o._rules_upsert()
    assert [r["match"] for r in o._rules_pending] == ["a.com", "b.com"]


def test_delete_all_pending_then_add_keeps_only_new(monkeypatch):
    """待提交列表被删空后不能再回退去读已生效规则（空列表是合法状态）"""
    active = [_rule("old.com")]
    monkeypatch.setattr(RULES, "get_rules", lambda: active)
    o = _app()
    o._rules_pending = [_rule("old.com")]
    o.rules_tree.selection = lambda: ("0",)
    o._rules_delete()
    assert o._rules_pending == []
    o.rules_tree.selection = lambda: ()
    o.rule_vars["match"].set("new.com")
    o._rules_upsert()
    assert [r["match"] for r in o._rules_pending] == ["new.com"]
