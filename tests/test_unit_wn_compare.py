# -*- coding: utf-8 -*-
"""跨会话对比门禁：增量/百分比口径、外部测量合并与坏输入。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_compare as CP  # noqa: E402

pytestmark = pytest.mark.unit


def _snap(total, down, faults=0):
    return {"session": {"total": total, "up": total * 10, "down": down,
                        "elapsed": 10, "participants": total,
                        "faults": {"reject": faults, "dns": 0, "timeout": 0,
                                   "disconnect": 0, "flap": 0}},
            "stats": {"total": total}, "limit_on": True}


def test_normalize_and_compare_delta_and_pct():
    a = CP.normalize(_snap(10, 1000), {"har_p95_ms": 100})
    b = CP.normalize(_snap(8, 1200, 2), {"har_p95_ms": 130})
    rows = {r["key"]: r for r in CP.compare(a, b)}
    assert rows["session.total"]["delta"] == -2
    assert rows["session.total"]["pct"] == pytest.approx(-20.0)
    assert rows["session.down"]["delta"] == 200
    assert rows["faults.reject"]["delta"] == 2
    assert rows["har_p95_ms"]["pct"] == pytest.approx(30.0)


def test_markdown_and_measure_delta():
    a = CP.normalize(_snap(10, 1000))
    b = CP.normalize(_snap(8, 1200))
    rows = CP.compare(a, b)
    text = CP.markdown(rows, "基线", "本次")
    assert "| 指标 | 基线 | 本次 |" in text and "-20.0%" in text
    m = CP.measure_delta(rows)
    assert m["delta_session.down"] == 200 and "pct_session.down" in m
    assert all(not k.startswith("delta_") or isinstance(v, float) for k, v in m.items())


def test_main_writes_outputs_and_bad_input(tmp_path, capsys):
    pa = str(tmp_path / "a.json")
    pb = str(tmp_path / "b.json")
    Path(pa).write_text(json.dumps(_snap(10, 1000)), encoding="utf-8")
    Path(pb).write_text(json.dumps(_snap(8, 1200)), encoding="utf-8")
    out = str(tmp_path / "cmp.md")
    meas = str(tmp_path / "m.json")
    assert CP.main(["--a", pa, "--b", pb, "--out", out, "--emit-measures", meas]) == 0
    assert "| 指标 |" in Path(out).read_text(encoding="utf-8")
    assert json.loads(Path(meas).read_text(encoding="utf-8"))["delta_session.down"] == 200
    assert CP.main(["--a", pa, "--b", str(tmp_path / "missing.json")]) == 2
    assert "对比错误" in capsys.readouterr().err


def test_normalize_rejects_non_object_measures_and_non_finite():
    with pytest.raises(CP.CompareError, match="外部测量"):
        CP.normalize(_snap(10, 1000), ["not", "a", "dict"])
    a = CP.normalize(_snap(10, 1000), {"bad": "nan", "ok": 2, "flag": True})
    assert a["ok"] == 2.0 and "bad" not in a and "flag" not in a
