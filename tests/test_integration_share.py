# -*- coding: utf-8 -*-
"""推送链路的端到端用例：发起方 -> 真实共享端口 -> 接收方入库。

重点覆盖 P0 的根因类型：Content-Length 是字节数，中文名字一字 3 字节。
接收方按字节读满才解析，任何一端把「字符数」当长度都会卡住或截断 ——
本用例用长中文名推一次，长度不匹配会直接失败而不是静默丢内容。

接收服务与推送必须跑在同一个事件循环里：run_async 结束时会把循环关掉，
先起服务再单独跑推送的话，第二次连接会因为循环已关闭而失败。
"""
import asyncio

import pytest

import weaknet as W
from support import run_async

pytestmark = pytest.mark.integration


async def push_to_local(peer, item_ids, combo_ids=None):
    """在本进程起一个真实共享端口，然后把内容推给它。"""
    srv = await asyncio.start_server(W.handle_share, "127.0.0.1", 0)
    try:
        target = {"ip": "127.0.0.1", "share": srv.sockets[0].getsockname()[1]}
        target.update(peer)
        return await W.push_to_peer(target, item_ids, combo_ids)
    finally:
        srv.close()
        await srv.wait_closed()


def test_push_roundtrip_with_long_chinese_name(tmp_store):
    W.G.user_name = "本机"
    W.G.share_pin = "1234"                # S3：无 PIN 会被 409 拒收，先设好口令
    name = "地铁通勤弱网环境" * 3          # 27 个汉字 = 81 字节
    item, _ = W.upsert_user_preset(name, {"down_kbps": 500, "loss_pct": 3})

    res = run_async(push_to_local({"pin": "1234"}, [item["id"]]), timeout=20)

    assert res["ok"] is True, res
    # 本机与接收方是同一个临时库：同名一定进收件箱，内容必须完整到达
    assert [p["name"] for p in res["pending"]] == [item["name"]]
    rec = next(iter(W.G.inbox.values()))
    assert rec["name"] == item["name"]
    assert rec["profile"]["down_kbps"] == 500
    assert rec["profile"]["loss_pct"] == 3


def test_push_combo_roundtrip(tmp_store):
    W.G.user_name = "本机"
    W.G.share_pin = "1234"                # S3：无 PIN 会被 409 拒收，先设好口令
    combo, _ = W.upsert_combo("通勤组合", [
        {"key": "wifi", "minutes": 1, "seconds": 0},
        {"key": "4g", "minutes": 0, "seconds": 30},
    ], loop=True)

    res = run_async(push_to_local({"pin": "1234"}, [], [combo["id"]]), timeout=20)

    assert res["ok"] is True, res
    assert [p["name"] for p in res["pending"]] == ["通勤组合"]
    rec = next(iter(W.G.inbox.values()))
    assert rec["kind"] == "combo"
    assert len(rec["combo"]["steps"]) == 2


def test_push_carries_closed_loop_trigger(tmp_store):
    W.G.user_name = "本机"
    W.G.share_pin = "1234"
    trigger = {"metric": "rtt_ms", "op": ">=", "threshold": 300,
               "action": "next", "min_samples": 2}
    combo, _ = W.upsert_combo("闭环共享", [{"key": "wifi", "minutes": 1}], trigger=trigger)
    res = run_async(push_to_local({"pin": "1234"}, [], [combo["id"]]))
    assert res["ok"] is True and res["pending"]
    # 同一进程里同名组合会进收件箱：正好验证触发规则真的到了共享载荷里
    rec = next(i for i in W.G.inbox.values() if i.get("kind") == "combo")
    assert rec["combo"]["trigger"]["metric"] == "rtt_ms"
    assert rec["combo"]["trigger"]["threshold"] == 300


def test_push_rejected_when_pin_mismatch(tmp_store):
    W.G.user_name = "本机"
    W.G.share_pin = "1234"
    item, _ = W.upsert_user_preset("带PIN环境", {"down_kbps": 300})

    res = run_async(push_to_local({"pin": "0000"}, [item["id"]]), timeout=20)

    assert res["ok"] is False
    assert "PIN" in res["error"], res
    assert not W.G.inbox, "被拒的推送不应进入收件箱"


def test_push_with_correct_pin_reaches_receiver(tmp_store):
    W.G.user_name = "本机"
    W.G.share_pin = "1234"
    item, _ = W.upsert_user_preset("带PIN环境", {"down_kbps": 300})

    res = run_async(push_to_local({"pin": "1234"}, [item["id"]]), timeout=20)

    assert res["ok"] is True, res
    assert W.G.inbox


def test_push_unknown_id_is_rejected_locally(tmp_store):
    res = run_async(W.push_to_peer({"ip": "127.0.0.1", "share": 9}, ["nope"]),
                    timeout=5)
    assert res["ok"] is False
    assert "没找到" in res["error"]


def test_share_rules_package_only_via_inbox_confirmation(tmp_store):
    """规则包随推送进对方收件箱，必须显式覆盖才改本机规则，另存为被拒。"""
    import wn_rules as R
    import wn_share as SH
    W.G.user_name = "发送方"
    W.G.share_pin = "1234"
    rule = {"match": "shared.example.com", "profile": {"latency_down_ms": 80}}
    R.set_rules([rule])
    assert len(R.get_rules()) == 1
    # 直接以共享载荷形式接收（Android 端会忽略 rules 字段，Windows 端只进收件箱）
    res = SH.receive_share({"from": "对端", "from_id": "peer1", "ver": 1,
                            "items": [], "combos": [], "rules": [rule]}, only_inbox=True)
    assert res["ok"] and len(res["pending"]) == 1
    iid = res["pending"][0]["id"]
    assert W.G.inbox[iid]["kind"] == "rules" and len(R.get_rules()) == 1
    # 「另存为」拒绝，避免误当成覆盖
    assert SH.resolve_inbox(iid, "rename", "x")["ok"] is False
    assert iid in W.G.inbox
    # 显式覆盖才生效
    assert SH.resolve_inbox(iid, "overwrite")["ok"] is True
    assert iid not in W.G.inbox and len(R.get_rules()) == 1
    # 非法规则包进 dropped，不动本机规则
    bad = SH.receive_share({"from": "对端", "ver": 1, "rules": [{"match": ""}]},
                           only_inbox=True)
    assert bad["dropped"] and not bad["pending"]
    R.set_rules([])
