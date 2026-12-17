# -*- coding: utf-8 -*-
"""共享组合里的单段映射：`_resolve_shared_step`。

对端推来的一段只带 `key` 与可选快照。本机可能没有这一档（对方版本更新），
也可能有同名但 id 不同的自定义场景。映射错了的表现是「组合能收下但播不了」，
或者更糟：**把对方的场景覆盖成同名的本地场景**。
"""

import pytest

pytestmark = pytest.mark.unit
import weaknet as W


def test_rejects_empty_key():
    assert W._resolve_shared_step({}) == (None, "嵌套组合")
    assert W._resolve_shared_step(None) == (None, "嵌套组合")


def test_rejects_nested_combo():
    """组合里套组合：播放器不展开，必须在这一层掐死。"""
    key, why = W._resolve_shared_step({"key": W.COMBO_KEY_PREFIX + "abc"})
    assert key is None
    assert why == "嵌套组合"


def test_builtin_key_passes_through():
    """本版本有这一档内置预设：原样返回 key。"""
    key, why = W._resolve_shared_step({"key": "direct"})
    assert key == "direct"
    assert why is None


def test_user_preset_found_by_name_reuses_local_id(tmp_store):
    """对端用 u:xxx 引用自定义场景：按名字找本地那条，用本地 id。

    直接用对端 id 的话，本机根本没有那条记录，播放时会 KeyError。
    """
    it, _ = W.upsert_user_preset("共享环境", W.default_profile())
    key, why = W._resolve_shared_step({"key": "u:other-id", "name": "共享环境"})
    assert key == W.USER_PRESET_KEY_PREFIX + it["id"], key
    assert why is None


def test_user_preset_created_from_snapshot(tmp_store):
    """名字找不到但带了参数快照：按快照在本地建一条，这一段才播得了。"""
    prof = W.default_profile()
    prof["latency_down_ms"] = 300
    key, why = W._resolve_shared_step(
        {"key": "u:other-id", "name": "对面新环境", "profile": prof})
    assert why is None
    assert key.startswith(W.USER_PRESET_KEY_PREFIX)
    made = W._find_preset_by_name("对面新环境")
    assert made is not None, "没按快照建出本地场景"
    assert made["profile"]["latency_down_ms"] == 300


def test_user_preset_without_snapshot_is_rejected(tmp_store):
    """名字找不到又没有快照：如实报「缺场景参数」，不能造一个空场景。"""
    key, why = W._resolve_shared_step({"key": "u:other-id", "name": "没有的"})
    assert key is None
    assert why == "缺场景参数"


def test_unknown_builtin_falls_back_to_local_name(tmp_store):
    """对方版本比我们新（没有这一档）：按名字找本地同类场景。"""
    it, _ = W.upsert_user_preset("弱网A", W.default_profile())
    key, why = W._resolve_shared_step({"key": "future-preset", "name": "弱网A"})
    assert key == W.USER_PRESET_KEY_PREFIX + it["id"], key
    assert why is None


def test_unknown_builtin_without_match_reports_reason(tmp_store):
    """名字也对不上：回执要写清是哪一档，推送方才知道该换什么。"""
    key, why = W._resolve_shared_step({"key": "future-preset", "name": "根本没有"})
    assert key is None
    assert "根本没有" in why, why


def test_step_without_name_uses_key_in_reason(tmp_store):
    """连名字都没有：原因里退回用 key，不能让用户看到「本机没有「」这一档」。"""
    key, why = W._resolve_shared_step({"key": "future-preset"})
    assert key is None
    assert "future-preset" in why, why


def test_profile_snapshot_must_be_dict(tmp_store):
    """profile 不是 dict（对端发了字符串）：当成没有快照。"""
    key, why = W._resolve_shared_step(
        {"key": "u:x", "name": "坏的", "profile": "不是字典"})
    assert key is None
    assert why == "缺场景参数"
