# -*- coding: utf-8 -*-
"""配置模板门禁：spec_hash 校验、参数白名单、导入默认不落盘。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_config as CFG  # noqa: E402

pytestmark = pytest.mark.unit


def _bundle(**kw):
    b = {"schema": 1, "spec_hash": CFG.CF.SPEC_HASH, "version": "1.1.30",
         "presets": [{"id": "p1", "name": "测试场景",
                      "profile": {"down_kbps": 20000, "latency_down_ms": 100}}],
         "combos": [{"id": "c1", "name": "测试组合", "loop": False,
                     "steps": [{"key": "u:p1", "minutes": 0, "seconds": 5}]}]}
    b.update(kw)
    return b


def test_validate_rejects_bad_spec_unknown_param_and_empty_step():
    assert CFG.validate(_bundle()) is True
    with pytest.raises(CFG.ConfigError, match="规格哈希不匹配"):
        CFG.validate(_bundle(spec_hash="deadbeef"))
    with pytest.raises(CFG.ConfigError, match="未知参数"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"bad_key": 1}}]))
    with pytest.raises(CFG.ConfigError, match="空步骤"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [{"key": ""}]}]))


def test_import_plan_order_and_apply_uses_poster():
    plan = CFG.import_plan(_bundle())
    assert list(plan[0]) == ["/api/upreset"] and list(plan[1]) == ["/api/combo"]
    seen = []

    def fake_post(path, body):
        seen.append((path, body))

    assert CFG.apply_plan(plan, "http://x", poster=fake_post) == 2
    assert seen[0][1]["name"] == "测试场景" and seen[1][1]["steps"][0]["seconds"] == 5


def test_trigger_survives_validate_and_import():
    """闭环规则必须跟着配置模板走，否则导出的组合在别的机器上变成「没规则」。"""
    trig = {"metric": "rtt_ms", "op": ">=", "threshold": 300,
            "action": "stop", "min_samples": 2}
    bundle = _bundle(combos=[{"id": "c1", "name": "闭环组合", "loop": False,
                              "steps": [{"key": "u:p1", "seconds": 5}],
                              "trigger": trig}])
    assert CFG.validate(bundle) is True
    action = CFG.import_plan(bundle)[1]["/api/combo"]
    assert action["trigger"]["metric"] == "rtt_ms"
    assert action["trigger"]["action"] == "stop"
    assert action["trigger"]["min_samples"] == 2

    bad = _bundle(combos=[{"name": "坏规则", "steps": [{"key": "wifi", "seconds": 5}],
                           "trigger": {"metric": "unknown", "op": ">=", "threshold": 1}}])
    with pytest.raises(CFG.ConfigError, match="闭环规则不合法"):
        CFG.validate(bad)


def test_export_keeps_valid_trigger_and_drops_invalid():
    good = {"metric": "loss_hits", "op": ">=", "threshold": 5, "action": "stop"}
    bad = {"metric": "rtt_ms", "op": "==", "threshold": 5, "action": "stop"}
    combos = [{"id": "c1", "name": "好规则", "steps": [{"key": "wifi", "seconds": 5}],
               "trigger": good},
              {"id": "c2", "name": "坏规则", "steps": [{"key": "wifi", "seconds": 5}],
               "trigger": bad}]
    bundle = CFG.export_config("http://x:8899", getter=lambda path: {
        "/api/params": {"spec_hash": CFG.CF.SPEC_HASH},
        "/api/upresets": [], "/api/combos": combos}[path])
    assert bundle["combos"][0]["trigger"]["threshold"] == 5
    assert "trigger" not in bundle["combos"][1]


def test_main_export_and_import_dry_run(tmp_path, capsys, monkeypatch):
    def fake_get(path):
        return {"/api/params": {"spec_hash": CFG.CF.SPEC_HASH},
                "/api/upresets": _bundle()["presets"],
                "/api/combos": _bundle()["combos"]}[path]

    monkeypatch.setattr(CFG, "_json", lambda url, payload=None, timeout=5: fake_get(url.split("8899")[-1]))
    out = str(tmp_path / "tpl.json")
    assert CFG.main(["export", "--url", "http://x:8899", "--out", out]) == 0
    assert json.loads(Path(out).read_text(encoding="utf-8"))["spec_hash"] == CFG.CF.SPEC_HASH
    Path(out).write_text(json.dumps(_bundle()), encoding="utf-8")
    assert CFG.main(["import", "--file", out]) == 0
    assert "校验通过" in capsys.readouterr().out
    bad = str(tmp_path / "bad.json")
    Path(bad).write_text('{"schema": 9}', encoding="utf-8")
    assert CFG.main(["import", "--file", bad]) == 2
    assert "配置错误" in capsys.readouterr().err


def test_validate_rejects_bad_values_and_durations():
    with pytest.raises(CFG.ConfigError, match="必须是数字"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"down_kbps": "fast"}}]))
    with pytest.raises(CFG.ConfigError, match="有限"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"down_kbps": float("nan")}}]))
    with pytest.raises(CFG.ConfigError, match="超出范围"):
        CFG.validate(_bundle(presets=[{"name": "x", "profile": {"down_kbps": 10 ** 9}}]))
    with pytest.raises(CFG.ConfigError, match="时长为空"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "minutes": 0, "seconds": 0}]}]))
    with pytest.raises(CFG.ConfigError, match="非负数字"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "seconds": -1}]}]))
    with pytest.raises(CFG.ConfigError, match="超出上限"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "minutes": 99999}]}]))
    with pytest.raises(CFG.ConfigError, match="布尔值"):
        CFG.validate(_bundle(combos=[{"name": "x", "loop": "false", "steps": [
            {"key": "wifi", "seconds": 5}]}]))
    bad_trig = {"metric": "rtt_ms", "op": ">=", "threshold": float("nan"),
                "action": "next"}
    with pytest.raises(CFG.ConfigError, match="闭环规则不合法"):
        CFG.validate(_bundle(combos=[{"name": "x", "steps": [
            {"key": "wifi", "seconds": 5}], "trigger": bad_trig}]))
