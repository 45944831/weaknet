# -*- coding: utf-8 -*-
"""网络画像反推：测量归一化、场景匹配、参数取整、误差与边界说明。

真值：内置预设来自 spec（wn_conf.PRESETS），参数范围/类型来自 spec；
这里断言「拟合方向正确 + 输出可被 /api/profile 接受」，不臆断真实网络。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_profile as PF  # noqa: E402

pytestmark = pytest.mark.unit


def test_normalize_measure_accepts_bps_and_aliases():
    m = PF.normalize_measure({"latency_ms": 120, "down_bps": 4_000_000,
                              "up_bps": 800_000, "loss_pct": 3})
    assert m["rtt_ms"] == 120
    assert m["down_kbps"] == 4000 and m["up_kbps"] == 800
    assert m["loss_pct"] == 3


def test_normalize_measure_rejects_negative_and_garbage():
    with pytest.raises(ValueError):
        PF.normalize_measure({"rtt_ms": -1})
    with pytest.raises(ValueError):
        PF.normalize_measure({"down_kbps": "fast"})


def test_infer_picks_weak_4g_for_weak_measurement():
    r, w = PF.infer({"rtt_ms": 150, "down_kbps": 4000, "up_kbps": 900,
                     "loss_pct": 5, "jitter_ms": 40})
    assert r["preset"] == "4g_weak"
    assert "loss_pct" in r["fit_keys"]
    # 拟合后的参数按 spec 类型取整，可直接下发
    params = r["profile"]["params"]
    assert isinstance(params["latency_down_ms"], int)
    assert params["down_kbps"] == 4000
    assert all(w) and any("拥塞" in x or "DNS" in x for x in w)


def test_infer_picks_wifi_for_fast_measurement():
    r, _w = PF.infer({"rtt_ms": 25, "down_kbps": 48000})
    assert r["preset"] in ("wifi", "5g", "4g")  # 快速网络档其一，不会落到断网场景
    assert "4g_weak" not in r["preset"]


def test_preset_only_ignores_measurement_tuning():
    r, _w = PF.infer({"rtt_ms": 150, "down_kbps": 4000, "loss_pct": 5},
                     preset_only=True)
    # 只选内置场景：参数就是预设原值，不按测量改写
    assert r["profile"]["params"]["loss_pct"] == 4  # 4g_weak 的 spec 值


def test_infer_with_no_fit_keys_reports_input_error():
    with pytest.raises(ValueError):
        PF.infer({})


def test_infer_clamps_to_spec_limits():
    r, _w = PF.infer({"down_kbps": 10**9})  # 远超上限
    assert r["profile"]["params"]["down_kbps"] <= PF.C.PROF_LIMITS["down_kbps"]


def test_main_writes_json_and_exit_codes(tmp_path, capsys):
    measure = tmp_path / "m.json"
    measure.write_text(json.dumps({"rtt_ms": 150, "loss_pct": 5}), encoding="utf-8")
    out = str(tmp_path / "profile.json")
    assert PF.main(["--measure", str(measure), "--out", out]) == 0
    data = json.loads(Path(out).read_text(encoding="utf-8"))
    assert "profile" in data and "warnings" in data and data["spec_hash"]
    assert "已写入" in capsys.readouterr().out
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert PF.main(["--measure", str(bad)]) == 2
    assert "输入错误" in capsys.readouterr().err
