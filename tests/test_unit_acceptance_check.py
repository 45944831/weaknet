# -*- coding: utf-8 -*-
"""断言式验收工具的规则解析、指标来源、退出码与离线/在线输入契约。

工具本身只做判定：PASS=0 / FAIL=1 / 输入错误=2。这里重点锁三件事：
  1. 引擎快照与外部测量各有来源，未知指标不能静默当作 0 放行；
  2. 网络只在显式 --url 时发生，默认读文件不联网；
  3. 报告带快照编号 / 会话号 / 规格哈希，可被 CI 追溯。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import weaknet_check as AC  # noqa: E402

pytestmark = pytest.mark.unit


def _snapshot(total=12, faults=None, limit_on=True):
    return {
        "snapshot_id": 7,
        "captured_at": 1700000000,
        "spec_hash": "bd88b72a",
        "version": "1.1.30",
        "build": 140,
        "limit_on": limit_on,
        "session": {
            "seq": 3, "state": "closed", "total": total, "up": 4096,
            "down": 8192, "bypass": 0, "elapsed": 10,
            "faults": faults or {"disconnect": 0, "dns": 0, "timeout": 0,
                                 "reject": 1, "flap": 0},
            "scenes": [{"name": "4G 弱网"}],
            "metrics": {"write_failed": {"up": 0, "down": 0}},
        },
        "stats": {"total": 100, "up": 99999, "down": 88888},
    }


def _write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- 规则解析

def test_parse_rule_ops_and_bad_format():
    assert AC.parse_rule(" session.total >= 1 ") == {
        "metric": "session.total", "op": ">=", "value": 1.0, "label": "session.total"}
    assert AC.parse_rule("x<=2.5")["value"] == 2.5
    with pytest.raises(AC.CheckError, match="规则格式错误"):
        AC.parse_rule("session.total ~~ 1")
    with pytest.raises(AC.CheckError):
        AC.parse_rule("total>=abc")


def test_load_rules_accepts_array_and_wrapped_object(tmp_path):
    arr = [{"metric": "session.total", "op": ">=", "value": 1, "label": "样本量"}]
    p1 = _write(tmp_path / "a.json", arr)
    p2 = _write(tmp_path / "b.json", {"asserts": arr})
    assert AC.load_rules(p1, [])[0]["label"] == "样本量"
    assert AC.load_rules(p2, ["limit_on==1"])[1]["metric"] == "limit_on"
    with pytest.raises(AC.CheckError, match="至少给一条"):
        AC.load_rules(None, [])


# ---------------------------------------------------------------- 指标来源

def test_resolve_snapshot_and_derived_metrics():
    s = _snapshot()
    assert AC.resolve_metric("session.down", s, {}) == 8192
    assert AC.resolve_metric("stats.total", s, {}) == 100
    assert AC.resolve_metric("session.metrics.write_failed.up", s, {}) == 0
    assert AC.resolve_metric("limit_on", s, {}) == 1
    assert AC.resolve_metric("data_valid", s, {}) == 1
    assert AC.resolve_metric("fault_rate", s, {}) == pytest.approx(1.0 / 12)
    # 无本次样本时即使累计统计很大，也不算有效验收数据
    assert AC.resolve_metric("data_valid", _snapshot(total=0), {}) == 0
    assert AC.resolve_metric("data_valid", _snapshot(limit_on=False), {}) == 1  # 有故障注入


def test_no_session_yields_zero_sample_not_input_error():
    s = {"limit_on": False, "session": None, "stats": {"total": 42}}
    assert AC.resolve_metric("session.total", s, {}) == 0
    assert AC.resolve_metric("session.metrics.write_failed.up", s, {}) == 0
    assert AC.resolve_metric("data_valid", s, {}) == 0
    with pytest.raises(AC.CheckError):
        AC.resolve_metric("session.bogus", s, {})


def test_external_measure_wins_and_unknown_metric_is_error():
    s = _snapshot()
    m = {"first_paint_ms": 2800, "app": {"error_rate": 0.01}}
    assert AC.resolve_metric("first_paint_ms", s, m) == 2800
    assert AC.resolve_metric("app.error_rate", s, m) == 0.01
    with pytest.raises(AC.CheckError, match="不在快照"):
        AC.resolve_metric("not_there", s, m)


def test_resolve_missing_metric_name_raises_check_error():
    s = _snapshot()
    with pytest.raises(AC.CheckError):
        AC.resolve_metric("no_such_metric", s, {})
    with pytest.raises(AC.CheckError, match="不是数值"):
        AC.resolve_metric("bad", s, {"bad": "快"})


# ---------------------------------------------------------------- 判定与退出码

def test_evaluate_mixed_results():
    rules = [
        {"metric": "session.total", "op": ">=", "value": 1},
        {"metric": "first_paint_ms", "op": "<=", "value": 3000},
        {"metric": "session.faults.reject", "op": "<=", "value": 0},
    ]
    out = AC.evaluate(_snapshot(), {"first_paint_ms": 2800}, rules)
    assert [r["ok"] for r in out] == [True, True, False]
    assert out[2]["actual"] == 1


def test_main_snapshot_mode_pass_fail_and_json(tmp_path, capsys):
    sp = _write(tmp_path / "status.json", _snapshot())
    mp = _write(tmp_path / "app.json", {"first_paint_ms": 2800})
    assert AC.main(["--snapshot", sp, "--measure", mp,
                    "--assert", "session.total>=1", "--assert", "first_paint_ms<=3000"]) == 0
    text = capsys.readouterr().out
    assert "PASS 2/2" in text and "bd88b72a" in text and "会话 #3" in text

    assert AC.main(["--snapshot", sp, "--json", "--assert", "session.faults.reject<=0"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["result"] == "FAIL" and data["passed"] == 0 and data["total"] == 1


def test_main_input_errors_return_2(tmp_path, capsys):
    sp = _write(tmp_path / "status.json", _snapshot())
    assert AC.main(["--snapshot", sp, "--assert", "no_such_metric>=1"]) == 2
    assert "输入错误" in capsys.readouterr().err
    bad = _write(tmp_path / "bad.json", [])
    assert AC.main(["--snapshot", bad, "--assert", "session.total>=1"]) == 2
    assert "输入错误" in capsys.readouterr().err


def test_snapshot_mode_never_opens_network(tmp_path, monkeypatch):
    def boom(*_a, **_kw):
        raise AssertionError("离线模式不应联网")
    monkeypatch.setattr(AC.urllib.request, "urlopen", boom)
    sp = _write(tmp_path / "status.json", _snapshot())
    assert AC.main(["--snapshot", sp, "--assert", "session.total>=1"]) == 0


def test_url_mode_fetches_json_without_extra_headers(tmp_path, monkeypatch, capsys):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self):
            return json.dumps(_snapshot()).encode("utf-8")

    def fake(req, timeout):
        seen["url"] = req.full_url if hasattr(req, "full_url") else req
        seen["headers"] = dict(req.header_items()) if hasattr(req, "header_items") else {}
        seen["timeout"] = timeout
        return Resp()

    monkeypatch.setattr(AC.urllib.request, "urlopen", fake)
    rc = AC.main(["--url", "http://127.0.0.1:8899/api/status",
                  "--timeout", "2", "--assert", "data_valid==1"])
    assert rc == 0
    assert seen["url"] == "http://127.0.0.1:8899/api/status"
    assert seen["timeout"] == 2.0
    assert not any(k.lower() in ("authorization", "x-token") for k in seen["headers"])
    assert "PASS 1/1" in capsys.readouterr().out


def test_junit_xml_pass_shape():
    results = [{"metric": "session.total", "op": ">=", "expected": 1,
                "actual": 12, "ok": True, "label": "连接数"}]
    xml = AC.render(results, {}, False, as_junit=True)
    assert '<?xml version="1.0" encoding="UTF-8"?>' in xml
    assert 'tests="1" failures="0"' in xml
    assert 'name="连接数"' in xml
    assert "<failure" not in xml


def test_junit_xml_failure_escapes_and_counts():
    results = [
        {"metric": "first_paint", "op": "<=", "expected": 3000,
         "actual": 9999, "ok": False, "label": '首屏<"慢">'},
        {"metric": "session.total", "op": ">=", "expected": 1,
         "actual": 12, "ok": True, "label": "连接数"},
    ]
    xml = AC.render(results, {}, False, as_junit=True)
    assert 'tests="2" failures="1"' in xml
    assert "<failure" in xml
    # 真正的契约：label 里的引号/尖括号经转义后 XML 仍可解析
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    names = [c.get("name") for c in root.iter("testcase")]
    assert names == ['首屏<"慢">', "连接数"]  # 原文完好回读
    assert root.find("testsuite").get("failures") == "1"


def test_main_junit_exit_code_matches_verdict(capsys, tmp_path):
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps(_snapshot()), encoding="utf-8")
    rc = AC.main(["--snapshot", str(snap_path),
                  "--junit", "--assert", "data_valid==1"])
    out = capsys.readouterr().out
    assert rc == 0 and "<testsuite" in out and "<failure" not in out


def test_junit_and_json_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        AC.main(["--snapshot", "x.json", "--junit", "--json", "--assert", "a>=1"])


def test_parse_rule_supports_scientific_and_rejects_non_finite_measure():
    assert AC.parse_rule("x>=1e3")["value"] == 1000.0
    with pytest.raises(AC.CheckError, match="有限"):
        AC.parse_rule("x>=1e999")
    with pytest.raises(AC.CheckError, match="有限"):
        AC.resolve_metric("x", {}, {"x": float("nan")})
    snap = _snapshot()
    snap["session"]["faults"] = "bad"
    assert AC.resolve_metric("data_valid", snap, {}) == 1
    assert AC.resolve_metric("fault_rate", snap, {}) == 0.0
