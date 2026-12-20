# -*- coding: utf-8 -*-
"""共享协议的数据规则：鉴权 / 入库 / 收件箱处理。

这些规则决定「别人推来的东西会不会悄悄覆盖你调好的场景」，
默认必须是保守的：同名不覆盖、旧版不强收、满了要回执。

PIN 退避与畸形输入在 `test_unit_share_rules.py`，局域网发现在
`test_unit_share_discovery.py`；payload 构造器在 `tests/_share_unit_support.py`。
"""

import pytest

import weaknet as W
import wn_conf as C
from _share_unit_support import names, payload  # noqa: F401,E402

pytestmark = pytest.mark.unit

TRIGGER = {"metric": "rtt_ms", "op": ">=", "threshold": 300,
           "action": "next", "min_samples": 2, "cooldown_sec": 1}


def _combo(name, trigger=None):
    row = {"name": name, "loop": False,
           "steps": [{"key": "wifi", "minutes": 1, "seconds": 0}]}
    if trigger is not None:
        row["trigger"] = trigger
    return row

# ---------------------------------------------------------------- 鉴权

def test_auth_rejects_legacy_without_optin(tmp_store):
    W.G.allow_legacy = False
    err = W.share_auth_error({"ver": 1})
    assert err is not None and err[0] == 409


def test_auth_accepts_legacy_when_opted_in(tmp_store):
    W.G.allow_legacy = True
    assert W.share_auth_error({"ver": 1}) is None


def test_auth_requires_matching_pin(tmp_store):
    W.G.allow_legacy = False
    W.G.share_pin = "1234"
    err = W.share_auth_error({"ver": 2, "pin": "0000"})
    assert err is not None and err[0] == 403
    assert W.share_auth_error({"ver": 2, "pin": "1234"}) is None


def test_auth_rejects_when_local_pin_missing(tmp_store):
    """S3：本机没设 PIN 时不能 fail-open 放行，必须 409 并提示去设置。"""
    W.G.share_pin = ""
    err = W.share_auth_error({"ver": 2})
    assert err is not None and err[0] == 409
    assert "PIN" in err[1]

# ---------------------------------------------------------------- 入库规则

def test_new_name_is_accepted_directly(tmp_store):
    res = W.receive_share(payload(items=[
        {"name": "弱网-A", "profile": {"down_kbps": 300}}]))
    assert res["ok"] is True
    assert res["accepted"] == ["弱网-A"]
    assert names() == ["弱网-A"]
    assert W.get_user_presets()[0]["profile"]["down_kbps"] == 300


def test_same_name_goes_to_inbox_not_overwrite(tmp_store):
    W.upsert_user_preset("弱网-A", {"down_kbps": 100})
    res = W.receive_share(payload(items=[
        {"name": "弱网-A", "profile": {"down_kbps": 999}}]))
    assert res["accepted"] == []
    assert [p["name"] for p in res["pending"]] == ["弱网-A"]
    assert len(W.G.inbox) == 1
    assert W.get_user_presets()[0]["profile"]["down_kbps"] != 999


def test_legacy_push_never_enters_library(tmp_store):
    res = W.receive_share(payload(ver=1, items=[
        {"name": "陌生人", "profile": {}}]), only_inbox=True)
    assert res["accepted"] == []
    assert res["pending"], "旧版推送应进收件箱等确认"
    assert names() == []
    assert len(W.G.inbox) == 1


def test_inbox_full_reports_dropped(tmp_store, monkeypatch):
    monkeypatch.setattr(C, "MAX_INBOX", 1)
    W.upsert_user_preset("甲", {})
    W.upsert_user_preset("乙", {})
    res = W.receive_share(payload(items=[{"name": "甲"}, {"name": "乙"}]))
    assert len(res["pending"]) == 1
    assert len(res["dropped"]) == 1
    assert res["dropped"][0]["reason"] == "收件箱已满"


def test_empty_push_is_rejected(tmp_store):
    res = W.receive_share(payload())
    assert res["ok"] is False
    assert res["error"]

# ---------------------------------------------------------------- 收件箱处理

def test_resolve_keep_keeps_local(tmp_store):
    W.upsert_user_preset("本地", {"down_kbps": 100})
    iid = W.receive_share(payload(items=[
        {"name": "本地", "profile": {"down_kbps": 900}}]))["pending"][0]["id"]
    res = W.resolve_inbox(iid, "keep")
    assert res["ok"] is True and res["action"] == "keep"
    assert W.get_user_presets()[0]["profile"]["down_kbps"] == 100


def test_resolve_overwrite_replaces_local(tmp_store):
    W.upsert_user_preset("本地", {"down_kbps": 100})
    iid = W.receive_share(payload(items=[
        {"name": "本地", "profile": {"down_kbps": 900}}]))["pending"][0]["id"]
    res = W.resolve_inbox(iid, "overwrite")
    assert res["ok"] is True and res["action"] == "overwrite"
    assert W.get_user_presets()[0]["profile"]["down_kbps"] == 900


def test_resolve_rename_saves_alongside(tmp_store):
    W.upsert_user_preset("本地", {"down_kbps": 100})
    iid = W.receive_share(payload(items=[
        {"name": "本地", "profile": {"down_kbps": 900}}]))["pending"][0]["id"]
    res = W.resolve_inbox(iid, "rename", "本地-副本")
    assert res["ok"] is True and res["name"] == "本地-副本"
    got = {it["name"]: it["profile"]["down_kbps"] for it in W.get_user_presets()}
    assert got == {"本地": 100, "本地-副本": 900}


def test_resolve_unknown_id_is_reported(tmp_store):
    res = W.resolve_inbox("nope", "keep")
    assert res["ok"] is False and res["error"]


def test_combo_with_local_steps_is_accepted(tmp_store):
    res = W.receive_share(payload(combos=[
        {"name": "通勤", "loop": False,
         "steps": [{"key": "wifi", "minutes": 1, "seconds": 0},
                   {"key": "4g", "minutes": 0, "seconds": 30}]}]))
    assert res["accepted"] == [W.COMBO_SHARE_MARK + "通勤"]
    got = [c for c in W.get_combos() if c["name"] == "通勤"]
    assert got and len(got[0]["steps"]) == 2


def test_combo_with_no_local_steps_is_dropped(tmp_store):
    res = W.receive_share(payload(combos=[
        {"name": "空组合", "steps": [{"key": "no-such-scene", "minutes": 1}]}]))
    assert res["accepted"] == []
    assert res["dropped"] and res["dropped"][0]["name"] == "空组合"


def test_shared_combo_keeps_valid_trigger(tmp_store):
    res = W.receive_share(payload(combos=[_combo("闭环共享", TRIGGER)]))
    assert res["ok"] is True
    got = W.find_combo([c["id"] for c in W.get_combos() if c["name"] == "闭环共享"][0])
    assert got["trigger"]["metric"] == "rtt_ms"
    assert got["trigger"]["threshold"] == 300
    assert got["trigger"]["min_samples"] == 2


def test_shared_combo_ignores_invalid_trigger_without_losing_steps(tmp_store):
    bad = dict(TRIGGER, op="==")
    res = W.receive_share(payload(combos=[_combo("坏规则", bad)]))
    assert res["ok"] is True
    got = W.get_combos()
    assert len(got) == 1 and len(got[0]["steps"]) == 1
    assert "trigger" not in got[0]


def test_inbox_overwrite_applies_and_clears_trigger(tmp_store):
    local, _ = W.upsert_combo("闭环共享", [{"key": "direct", "minutes": 1}],
                              trigger=TRIGGER)
    iid = W.receive_share(payload(combos=[_combo("闭环共享")]))["pending"][0]["id"]
    assert W.resolve_inbox(iid, "overwrite")["ok"] is True
    after = W.find_combo(local["id"])
    assert "trigger" not in after, "对方没带规则时，覆盖不能留下看不见的旧闭环"

    other, _ = W.upsert_combo("闭环共享", [{"key": "direct", "minutes": 1}],
                              trigger=TRIGGER)
    W.G.inbox.clear()
    iid = W.receive_share(payload(combos=[_combo("闭环共享", TRIGGER)]))["pending"][0]["id"]
    assert W.resolve_inbox(iid, "overwrite")["ok"] is True
    assert W.find_combo(other["id"])["trigger"]["metric"] == "rtt_ms"


def test_inbox_rename_keeps_trigger(tmp_store):
    remote = _combo("闭环共享", TRIGGER)
    W.upsert_combo("闭环共享", [{"key": "direct", "minutes": 1}])
    iid = W.receive_share(payload(combos=[remote]))["pending"][0]["id"]
    res = W.resolve_inbox(iid, "rename", "闭环副本")
    assert res["ok"] is True
    got = {c["name"]: c for c in W.get_combos()}
    assert got["闭环副本"]["trigger"]["action"] == "next"
    assert "trigger" not in got["闭环共享"]
