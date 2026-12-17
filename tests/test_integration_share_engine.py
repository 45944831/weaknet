# -*- coding: utf-8 -*-
"""共享服务引擎侧用例：收件箱裁决 / 接收。

从 `tests/test_integration_share_engine.py` 按分节拆出，用例体与原文件逐字一致。
共享的构造/桩类在 `tests/_share_engine_support.py`；tmp_store 夹具由 conftest
提供。真值来源：收件箱裁决与冲突处理是产品决策，协议字段是协议真值。
"""

import pytest

pytestmark = pytest.mark.integration
import weaknet as W

from _share_engine_support import _inbox  # noqa: E402


def test_inbox_missing_item(tmp_store):
    """条目已被处理过：如实回「不存在」，不是静默成功。"""
    assert W.resolve_inbox("nope", "keep")["ok"] is False


def test_inbox_rejects_unknown_action(tmp_store):
    """拼错的 action 不能默认按覆盖处理 —— 一个笔误就改掉本地场景。"""
    iid = _inbox()
    r = W.resolve_inbox(iid, "overwrit")
    assert r["ok"] is False
    assert iid in W.G.inbox, "未知动作却把条目从收件箱里删了"


def test_inbox_keep_discards_remote_version(tmp_store):
    """「保留本地」：只丢对端那份，不碰本地同名条目。"""
    W.upsert_user_preset("场景A", W.default_profile())
    iid = _inbox(profile=W.default_profile())
    r = W.resolve_inbox(iid, "keep")
    assert r == {"ok": True, "action": "keep", "name": "场景A", "kind": "preset"}
    assert iid not in W.G.inbox
    assert W._find_preset_by_name("场景A") is not None


def test_inbox_rename_preset(tmp_store):
    """另存为：新建一条，本地同名那条一个字节都不动。"""
    W.upsert_user_preset("场景A", W.default_profile())
    iid = _inbox(profile=W.default_profile())
    r = W.resolve_inbox(iid, "rename", "新名字")
    assert r["ok"] is True and r["action"] == "rename"
    assert r["name"] == "新名字"
    assert W._find_preset_by_name("新名字") is not None
    assert len(W.get_user_presets()) == 2, "另存不该替换原条目"


def test_inbox_rename_without_new_name_falls_back(tmp_store):
    """没给新名字：自动生成「原名（来自 对端）」，不能变成空名。"""
    iid = _inbox(profile=W.default_profile())
    r = W.resolve_inbox(iid, "rename", "")
    assert r["ok"] is True
    assert "来自" in r["name"], r["name"]


def test_inbox_overwrite_preset(tmp_store):
    """覆盖：按同名条目原地更新，不新增。"""
    W.upsert_user_preset("场景A", W.default_profile())
    iid = _inbox(profile=W.default_profile())
    r = W.resolve_inbox(iid, "overwrite")
    assert r["ok"] is True and r["action"] == "overwrite"
    assert len(W.get_user_presets()) == 1, "覆盖却新增了一条"


def test_inbox_rename_combo(tmp_store):
    """组合另存：段要真的映射到本机场景。"""
    iid = _inbox(kind="combo", name="组合A",
                 combo={"loop": True,
                        "steps": [{"key": "direct", "minutes": 1}]})
    r = W.resolve_inbox(iid, "rename", "新组合")
    assert r["ok"] is True and r["kind"] == "combo"
    assert r["name"] == "新组合"
    assert W._find_combo_by_name("新组合")["loop"] is True


def test_inbox_combo_without_usable_steps_stays_in_inbox(tmp_store):
    """一段都落不下来：条目必须留在收件箱。

    以前先 pop 再校验，畸形段一抛异常条目就凭空消失 —— 用户既没覆盖也没
    保留，还查不出原因。
    """
    iid = _inbox(kind="combo", name="组合B",
                 combo={"steps": [{"key": "根本没有这一档"}]})
    r = W.resolve_inbox(iid, "overwrite")
    assert r["ok"] is False
    assert iid in W.G.inbox, "校验失败却把条目删了"


def test_inbox_combo_overwrite_updates_loop_flag(tmp_store):
    """覆盖组合：段与循环标记都要换成对端那份。"""
    W.upsert_combo("组合C", [{"key": "direct", "minutes": 1}], False)
    iid = _inbox(kind="combo", name="组合C",
                 combo={"loop": True,
                        "steps": [{"key": "direct", "minutes": 2}]})
    r = W.resolve_inbox(iid, "overwrite")
    assert r["ok"] is True
    assert W._find_combo_by_name("组合C")["loop"] is True


def test_receive_share_rejects_empty_payload(tmp_store):
    assert W.receive_share({})["ok"] is False


def test_receive_share_new_preset_goes_straight_in(tmp_store):
    """不同名：直接入库，不打扰用户。"""
    r = W.receive_share({"from": "对端", "from_id": "p1",
                         "items": [{"name": "新环境",
                                    "profile": W.default_profile()}]})
    assert r["ok"] is True
    assert "新环境" in r["accepted"], r
    assert W._find_preset_by_name("新环境") is not None


def test_receive_share_same_name_goes_to_inbox(tmp_store):
    """同名：进收件箱等用户决定，不能静默覆盖本地那条。"""
    W.upsert_user_preset("同名", W.default_profile())
    r = W.receive_share({"from": "对端",
                         "items": [{"name": "同名",
                                    "profile": W.default_profile()}]})
    assert r["accepted"] == []
    assert len(r["pending"]) == 1, r
    assert r["pending"][0]["kind"] == "preset"


def test_receive_share_only_inbox_even_when_unique(tmp_store):
    """旧版无 PIN：连重名判断都不做，一律进收件箱。"""
    r = W.receive_share({"from": "旧版",
                         "items": [{"name": "独一份", "profile": {}}]},
                        only_inbox=True)
    assert r["accepted"] == []
    assert r["pending"][0]["name"] == "独一份"


def test_receive_share_inbox_full_drops_with_reason(tmp_store):
    """收件箱满：必须回执原因，否则推送方以为推成功了。"""
    W.upsert_user_preset("塞不下", W.default_profile())   # 同名 → 只能进收件箱
    for i in range(W.MAX_INBOX):
        W.G.inbox["x%d" % i] = {"name": "占位"}
    r = W.receive_share({"from": "对端",
                         "items": [{"name": "塞不下", "profile": {}}]})
    assert r["dropped"], r
    assert r["dropped"][0]["reason"] == "收件箱已满"


def test_receive_share_combo_without_usable_step_is_dropped(tmp_store):
    """组合一段都用不上：回执里要写清「为什么」，不能只说失败。"""
    r = W.receive_share({"from": "对端",
                         "combos": [{"name": "空组合",
                                     "steps": [{"key": "没有这一档"}]}]})
    assert r["dropped"][0]["name"] == "空组合"
    assert r["dropped"][0]["reason"], "没给原因，推送方不知道该改什么"


def test_receive_share_ignores_non_dict_entries(tmp_store):
    """items/combos 里混了非 dict：跳过，不让整包失败。"""
    r = W.receive_share({"from": "对端", "items": ["垃圾", 1], "combos": ["x"]})
    assert r["ok"] is True
    assert r["accepted"] == [] and r["pending"] == []


def test_receive_share_skips_entries_without_name(tmp_store):
    """没有名字的条目跳过：落库后用户找不到它。"""
    r = W.receive_share({"from": "对端",
                         "items": [{"name": "   ", "profile": {}}]})
    assert r["accepted"] == [] and r["pending"] == []
