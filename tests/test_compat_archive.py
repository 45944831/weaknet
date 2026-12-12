# -*- coding: utf-8 -*-
"""历史存档兼容：旧版本写下的场景文件，新版本必须读得出来、不丢条目。

为什么单独一组：发版类工具最痛的 bug 不是崩溃，而是「升级之后我存的场景
全没了」—— 不报错、不提示，用户只会觉得这软件不靠谱。而存档格式确实
跨过几代：

  v1.1.9  顶层可以是数组，也可以是 {"version":1,"items":[...]}；
          参数只有 6 个（延迟/抖动/带宽/丢包），没有 combos、没有 seed
  v1.1.21 起 items + combos + seed 共用一份文件

这里用**真实历史格式的 fixture** 钉住三条底线：
  1. 旧字段原样保留，新字段补默认值（不是整条丢掉）；
  2. 缺 id / 重名 / 超长名 / 超范围值都要被收敛，而不是让条目消失；
  3. 读进来再写回去，第二次读到的内容必须一致（否则每次启动都在漂移）。
"""
import json
import shutil
from pathlib import Path

import pytest

import weaknet as W


import wn_preset as P
pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "profiles"


def _load(tmp_path, monkeypatch, name):
    """把 fixture 复制到临时目录再加载，避免测试污染仓库文件。"""
    src = FIXTURES / name
    dst = tmp_path / "weaknet_presets.json"
    shutil.copyfile(src, dst)
    monkeypatch.setattr(P, "_preset_files", lambda: [dst])
    return W.load_user_presets(), dst


def _by_name(items, prefix):
    for it in items:
        if it["name"].startswith(prefix):
            return it
    raise AssertionError("没找到名字以 %r 开头的条目：%r" % (prefix, [i["name"] for i in items]))


# ------------------------------------------------------------ v1.1.9 旧存档


def test_old_six_field_profile_gets_new_fields_filled(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    it = _by_name(items, "公司弱网")
    prof = it["profile"]
    # 旧字段原样保留
    assert prof["latency_down_ms"] == 300
    assert prof["latency_up_ms"] == 120
    assert prof["jitter_ms"] == 40
    assert prof["down_kbps"] == 800
    assert prof["up_kbps"] == 300
    assert prof["loss_pct"] == 2.5
    # 旧版没有的 11 个字段必须补成默认值，而不是缺失
    for p in W.PARAM_SPECS:
        assert p["key"] in prof, p["key"]
        assert isinstance(prof[p["key"]], (int, float)), p["key"]


def test_missing_id_is_filled_and_entry_survives(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    # fixture 里第二条没有 id
    assert len(items) == 3, [i["name"] for i in items]
    assert all(it["id"] for it in items)
    assert len({it["id"] for it in items}) == 3


def test_duplicate_name_gets_suffix_not_dropped(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    names = [it["name"] for it in items]
    assert len(names) == 3
    assert len(set(names)) == 3, names
    # 第二条（无 id、重名）应带序号后缀，且不超过取名上限
    assert any("(2)" in n for n in names), names
    for n in names:
        assert len(n) <= W.NAME_MAX, n


def test_overlong_name_is_truncated_to_limit(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    for it in items:
        assert len(it["name"]) <= W.NAME_MAX, it["name"]


def test_out_of_range_values_are_clamped_not_wrapped(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    for it in items:
        for p in W.PARAM_SPECS:
            v = it["profile"][p["key"]]
            assert p["min"] <= v <= p["max"], (it["name"], p["key"], v)
    # 第二条 1e9 的延迟必须夹到上限，而不是溢出成负数
    second = items[1]
    assert second["profile"]["latency_down_ms"] == W.PROF_LIMITS["latency_down_ms"]
    # 负丢包夹到 0
    assert second["profile"]["loss_pct"] == 0


def test_unknown_fields_are_ignored(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    third = _by_name(items, "这是一个")
    assert "unknown_field" not in third["profile"]
    assert third["profile"]["loss_pct"] == W.PROF_LIMITS["loss_pct"]
    assert third["profile"]["loss_burst_len"] == W.PARAM_MINS["loss_burst_len"]


# ------------------------------------------------------------ 更早的数组格式


def test_top_level_array_format_still_loads(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "legacy_array.json")
    # 空名字那条按既有约定跳过；另两条必须保留
    assert len(items) == 2, [i["name"] for i in items]
    assert items[0]["name"] == "顶层数组格式"
    assert items[0]["profile"]["latency_down_ms"] == 50
    # profile 为 null 的条目补成完整默认 profile，而不是丢
    assert items[1]["name"].startswith("没有 profile")   # 超 10 字被截断，属预期
    for p in W.PARAM_SPECS:
        assert p["key"] in items[1]["profile"]


# ------------------------------------------------------------ 完整格式对照


def test_full_format_is_preserved(tmp_path, monkeypatch):
    items, _ = _load(tmp_path, monkeypatch, "v1_1_23_full.json")
    assert len(items) == 1
    prof = items[0]["profile"]
    assert prof["latency_down_ms"] == 200
    assert prof["loss_burst_len"] == 3
    assert prof["flap_blackout_sec"] == 5


def test_corrupt_json_returns_empty_without_raising(tmp_path, monkeypatch):
    p = tmp_path / "weaknet_presets.json"
    p.write_text("{ this is not json", encoding="utf-8")
    monkeypatch.setattr(P, "_preset_files", lambda: [p])
    assert W.load_user_presets() == []


def test_roundtrip_is_stable(tmp_path, monkeypatch):
    """读进来再写回去，第二次读到的内容必须一致。

    不稳定的典型来源：归一化只做一次（读的时候夹取，写的时候原样落盘），
    或者重名后缀每次启动都追加一层 —— 用户会看到名字越来越长。
    """
    items, dst = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    combos = []
    assert W._dump_store(items=items, combos=combos) is True
    first = W.load_user_presets()
    assert W._dump_store(items=first, combos=combos) is True
    second = W.load_user_presets()
    assert first == second, (first, second)


def test_write_back_keeps_all_entries(tmp_path, monkeypatch):
    items, dst = _load(tmp_path, monkeypatch, "v1_1_9_items_only.json")
    assert W._dump_store(items=items, combos=[]) is True
    raw = json.loads(dst.read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert len(raw["items"]) == 3
    # 写回后字段必须齐全，旧版本能读到的字段不能被吞掉
    for it in raw["items"]:
        for k in ("id", "name", "profile"):
            assert k in it
