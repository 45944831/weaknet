# -*- coding: utf-8 -*-
"""网络画像反推：测量归一化、场景匹配、参数取整、误差与边界说明。

真值：内置预设来自 spec（wn_conf.PRESETS），参数范围/类型来自 spec；
这里断言「拟合方向正确 + 输出真能被 /api/profile 与 wn_config import 接受」，
不臆断真实网络。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_profile as PF  # noqa: E402
import wn_config as CFG  # noqa: E402
import wn_preset as PRESET  # noqa: E402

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
    params = r["params"]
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
    assert r["params"]["loss_pct"] == 4  # 4g_weak 的 spec 值


def test_infer_with_no_fit_keys_reports_input_error():
    with pytest.raises(ValueError):
        PF.infer({})


def test_infer_clamps_to_spec_limits():
    r, _w = PF.infer({"down_kbps": 10**9})  # 远超上限
    assert r["params"]["down_kbps"] <= PF.C.PROF_LIMITS["down_kbps"]


def test_output_is_directly_applicable_and_valid_config():
    """输出必须真能被 /api/profile 与 wn_config import 接受，而不只是「看起来像」。

    回归锁：曾把 profile 输出成 {"name":..., "params":{...}} 嵌套结构，而
    /api/profile 的归一化只认已知数值字段——嵌套 dict 被静默丢弃，落成一份
    全 0 的「自定义」参数；render 却提示「可导入 /api/profile」。
    """
    r, _w = PF.infer({"rtt_ms": 150, "down_kbps": 4000, "loss_pct": 5})
    # 1) 扁平 params 走 /api/profile 同款归一化后，拟合值不丢
    norm = PRESET._norm_user_profile("x", r["params"])
    assert norm["down_kbps"] == 4000 and norm["loss_pct"] == 5
    assert norm["latency_down_ms"] > 0
    # 2) 嵌套结构会被静默清零——这正是不能输出嵌套的原因
    nested = PRESET._norm_user_profile("x", {"name": r["name"], "params": r["params"]})
    assert nested["down_kbps"] == 0
    # 3) config 可直接过 wn_config.validate（schema=1、spec_hash 一致、字段白名单）
    assert CFG.validate(r["config"]) is True
    assert r["config"]["presets"][0]["profile"] == r["params"]


def test_main_writes_json_and_exit_codes(tmp_path, capsys):
    measure = tmp_path / "m.json"
    measure.write_text(json.dumps({"rtt_ms": 150, "loss_pct": 5}), encoding="utf-8")
    out = str(tmp_path / "profile.json")
    assert PF.main(["--measure", str(measure), "--out", out]) == 0
    data = json.loads(Path(out).read_text(encoding="utf-8"))
    assert "params" in data and "config" in data and "warnings" in data
    assert CFG.validate(data["config"]) is True
    assert data["spec_hash"]
    assert "已写入" in capsys.readouterr().out
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert PF.main(["--measure", str(bad)]) == 2
    assert "输入错误" in capsys.readouterr().err


def test_normalize_measure_rejects_non_finite_and_bool():
    for bad in (float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            PF.normalize_measure({"rtt_ms": bad})


def test_bad_har_reports_input_error_not_traceback(tmp_path, capsys):
    bad = tmp_path / "bad.har"
    bad.write_text("{}", encoding="utf-8")
    assert PF.main(["--har", str(bad)]) == 2
    assert "输入错误" in capsys.readouterr().err
