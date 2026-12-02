# -*- coding: utf-8 -*-
"""参数 / 场景 / 组合的纯数据用例（不碰网络）。

这些数据是界面、引擎、脚本三处的共同输入，错了的典型表现是
「参数调不动」「组合第二段凭空消失」——都是静默的，只能靠用例钉住。
"""
import pytest

import weaknet as W

pytestmark = pytest.mark.unit


def test_default_profile_covers_every_spec_param():
    prof = W.default_profile()
    assert prof["name"] == W.DEFAULT_PROFILE_NAME
    for p in W.PARAM_SPECS:
        assert p["key"] in prof, p["key"]
        assert prof[p["key"]] == p["default"], p["key"]
        assert prof[p["key"]] <= p["max"], p["key"]


def test_has_limits_reflects_values_not_flag():
    assert W.has_limits(W.default_profile()) is False
    assert W.has_limits(W.build_preset_profile("wifi")) is True


def test_every_preset_profile_matches_its_table():
    for key, (name, _cat, extra) in W.PRESETS.items():
        prof = W.build_preset_profile(key)
        assert prof["name"] == name, key
        for k, v in extra.items():
            assert prof[k] == v, "%s.%s" % (key, k)


def test_unknown_preset_raises_keyerror():
    with pytest.raises(KeyError):
        W.build_preset_profile("no-such-preset")


def test_norm_combo_steps_drops_nested_combo_and_clamps():
    rejected = []
    raw = [
        {"key": "wifi", "minutes": 0, "seconds": 0},        # 时长为 0：丢掉
        {"key": "c:other", "minutes": 1},                   # 嵌套组合：拒收并记录
        {"key": "4g", "minutes": 9999, "seconds": 9999},    # 夹到单段上限
        {"key": "", "minutes": 1},                          # 没有场景：丢掉
    ] + [{"key": "wifi", "minutes": 1} for _ in range(10)]
    steps = W.norm_combo_steps(raw, rejected)
    assert len(steps) == W.MAX_COMBO_STEPS
    assert steps[0] == {"key": "4g", "minutes": W.STEP_MAX_MINUTES,
                        "seconds": W.STEP_MAX_SECONDS}
    assert [r["reason"] for r in rejected] == ["combo"]
    assert all(not s["key"].startswith(W.COMBO_KEY_PREFIX) for s in steps)


def test_step_duration_helpers():
    assert W.step_seconds({"minutes": 2, "seconds": 30}) == 150
    # 上限是 600 分 59 秒（spec combo.max_minutes / max_seconds）→ 36059 秒。
    # 这里写死数字，不写成 STEP_MAX_MINUTES * 60 + STEP_MAX_SECONDS：后者在
    # 上限被改动时两边一起变，测试永远绿，等于没验。
    assert W.step_seconds({"minutes": 9999, "seconds": 9999}) == 36059
    assert W.step_text({"minutes": 2, "seconds": 30}) == "2 分 30 秒"
    assert W.step_text({"minutes": 5}) == "5 分"
    assert W.step_text({"seconds": 30}) == "30 秒"


def test_split_param_note_always_two_parts():
    for key, note in W.PARAM_NOTES.items():
        role, tips = W.split_param_note(note)
        assert role, key
        assert "\n" not in role, key
        assert tips, key


def test_user_preset_roundtrip_clamps_values(tmp_store):
    item, items = W.upsert_user_preset(
        "很长的中文名字" * 4,
        {"down_kbps": 10 ** 9, "loss_pct": -5, "bogus": 123},
    )
    assert item in items
    assert item["profile"]["down_kbps"] == W.PROF_LIMITS["down_kbps"]
    assert item["profile"]["loss_pct"] == 0
    assert "bogus" not in item["profile"]
    assert len(item["name"]) <= 40

    prof = W.build_user_profile("u:" + item["id"])
    assert prof["name"] == item["name"]
    assert prof["down_kbps"] == W.PROF_LIMITS["down_kbps"]

    other, _ = W.upsert_user_preset(item["name"], {})
    assert other["name"] != item["name"], "同名没有自动加序号"

    ok, left = W.delete_user_preset(item["id"])
    assert ok is True
    assert all(x["id"] != item["id"] for x in left)


def test_norm_user_profile_rejects_bool_and_unknown():
    prof = W._norm_user_profile("x", {"loss_pct": True, "nope": 5})
    assert prof["loss_pct"] == 0
    assert "nope" not in prof


def test_norm_user_profile_rejects_nan_and_clamps_infinity():
    """NaN 不能落库，否则所有阈值比较恒为 False（丢包永不触发）。

    json.loads 默认接受非标准的 `NaN` / `Infinity` 字面量。NaN 落进引擎后
    `random.random()*100 < nan` 永远为假，用户以为设了 30% 丢包其实一点不丢；
    Android 端 clampNum / pct 都有显式 isNaN 判断，这里对齐。无穷大按上限夹取
    （与 Java clampNum 的 `d >= max -> max` 一致），不能回落成 0。
    """
    prof = W._norm_user_profile("x", {
        "loss_pct": float("nan"),
        "reorder_pct": float("nan"),
        "latency_up_ms": float("inf"),
        "down_kbps": float("-inf"),
        "loss_burst_len": float("nan"),
    })
    base = W._norm_user_profile("x", {})
    assert prof["loss_pct"] == base["loss_pct"]
    assert prof["reorder_pct"] == base["reorder_pct"]
    assert prof["loss_burst_len"] == base["loss_burst_len"]  # 下限 1 不被 NaN 破坏
    assert prof["latency_up_ms"] == W.PROF_LIMITS["latency_up_ms"]
    assert prof["down_kbps"] == 0


def test_ctrl_profile_endpoint_rejects_nan():
    """/api/profile 走同一套收敛：控制口推 NaN 不能以 NaN 落库。"""
    import json
    d = json.loads('{"loss_pct": NaN, "name": "自定义"}')
    prof = W._norm_user_profile("自定义", d)
    assert prof["loss_pct"] == W._norm_user_profile("自定义", {})["loss_pct"]


def test_has_limits_ignores_dependent_params():
    """stall_ms / flap_blackout_sec 单独设置不构成限速（与 Java 同口径）。

    这两项只在 loss_pct>0 / flap_sec>0 时才被引擎用到：单独改它们不会
    改变任何流量，算进 has_limits 会让「限速开关」在什么都没限的情况下
    显示为开启（Java Profile.hasLimits() 是显式排除的）。
    """
    assert W.has_limits({"stall_ms": 2000}) is False
    assert W.has_limits({"flap_blackout_sec": 2}) is False
    assert W.has_limits({"loss_pct": 5}) is True
