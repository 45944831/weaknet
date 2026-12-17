# -*- coding: utf-8 -*-
"""共享服务引擎侧用例：局域网发现 / 启动共享。

从 `tests/test_integration_share_engine.py` 按分节拆出，用例体与原文件逐字一致。
共享的构造/桩类在 `tests/_share_engine_support.py`；tmp_store 夹具由 conftest
提供。真值来源：收件箱裁决与冲突处理是产品决策，协议字段是协议真值。
"""

import pytest

pytestmark = pytest.mark.integration
import asyncio
import json
import time
import weaknet as W
import wn_share as share
import wn_netutil as N
import wn_ports
import wn_preset as P
from support import run_async

from _share_engine_support import _share_call, _ShareWriter  # noqa: E402


def test_discover_protocol_records_peer(tmp_store):
    """收到别人的广播：按 id 登记，IP 取源地址而不是报文里自称的。"""
    proto = W._DiscoverProtocol()
    data = json.dumps({"tag": W.DISCOVER_TAG, "id": "peer1", "name": "同事",
                       "share": 8900, "ver": 2, "pin": "1234"}).encode()
    proto.datagram_received(data, ("10.0.0.2", 5353))
    p = W.G.peers["peer1"]
    assert p["name"] == "同事"
    assert p["ip"] == "10.0.0.2", "IP 必须取源地址：报文里可以随便填"
    assert p["pin"] == "1234"


def test_discover_protocol_ignores_self_and_garbage(tmp_store):
    """自己发的、别的协议、坏 JSON：都不登记。"""
    proto = W._DiscoverProtocol()
    proto.datagram_received(b"not json", ("1.2.3.4", 1))
    proto.datagram_received(json.dumps({"tag": "other"}).encode(), ("1.2.3.4", 1))
    proto.datagram_received(json.dumps(
        {"tag": W.DISCOVER_TAG, "id": W.G.self_id}).encode(), ("1.2.3.4", 1))
    proto.datagram_received(json.dumps(
        {"tag": W.DISCOVER_TAG, "id": ""}).encode(), ("1.2.3.4", 1))
    assert W.G.peers == {}


def test_discover_protocol_sanitizes_bad_fields(tmp_store):
    """ver / share 是垃圾值：退回默认，不能把 peer 记成不可用。"""
    proto = W._DiscoverProtocol()
    proto.datagram_received(json.dumps({
        "tag": W.DISCOVER_TAG, "id": "p2", "share": "abc", "ver": "x",
    }).encode(), ("10.0.0.3", 1))
    assert W.G.peers["p2"]["share"] == 8900      # SHARE_PORT
    assert W.G.peers["p2"]["ver"] == 1


def test_discover_protocol_clamps_out_of_range_port(tmp_store):
    """端口越界：退回默认（否则推送会连到一个不可能存在的端口）。"""
    proto = W._DiscoverProtocol()
    proto.datagram_received(json.dumps({
        "tag": W.DISCOVER_TAG, "id": "p3", "share": 99999,
    }).encode(), ("10.0.0.4", 1))
    assert W.G.peers["p3"]["share"] == 8900      # SHARE_PORT


def test_discovery_loop_survives_bind_failure(tmp_store, monkeypatch):
    """整段 UDP 端口都被占：不收听，但仍要广播让别人发现自己。"""
    monkeypatch.setattr(share, "_bind_discover", lambda: (None, 0))
    sent = []
    monkeypatch.setattr(share, "_broadcast_presence", lambda: sent.append(1))
    W.G.discover_listen = True
    # 过期判定看的是 `seen`（单调钟）。`at` 只是给界面显示「x 秒前发现」用的
    # 墙上时间，单改它剔不掉条目 —— 校时回拨过一次之后，用墙上时间判超时的
    # 老写法会把已下线的设备永远留在列表里。
    W.G.peers["dead"] = {"id": "dead", "ip": "1.1.1.1", "name": "旧",
                         "at": time.time(),
                         "seen": time.monotonic() - W.PEER_TTL - 5}

    async def go():
        t = asyncio.ensure_future(W.discovery_loop())
        await asyncio.sleep(0.15)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    run_async(go())
    assert W.G.discover_listen is False
    assert sent, "绑不上端口就完全不广播了，对面永远发现不了本机"
    assert "dead" not in W.G.peers, "过期 peer 没被剔除"


def test_receive_share_skips_combo_without_name(tmp_store):
    """组合没名字同样跳过：空名会在列表里变成一行看不见的东西。"""
    r = W.receive_share({"from": "对端",
                         "combos": [{"name": "  ", "steps": []}]})
    assert r["accepted"] == [] and r["pending"] == []


def test_receive_share_combo_reports_partially_dropped_steps(tmp_store):
    """部分段能用、部分段用不了：能用的要收下，用不了的要说清丢在哪。"""
    r = W.receive_share({"from": "对端",
                         "combos": [{"name": "半可用",
                                     "steps": [{"key": "direct", "minutes": 1},
                                               {"key": "没有这一档", "minutes": 1}]}]})
    assert r["accepted"] == [W.COMBO_SHARE_MARK + "半可用"], r
    msgs = [e["msg"] for e in W.G.events]
    assert any("丢掉" in m for m in msgs), msgs


def test_receive_share_combo_inbox_full_drops_with_reason(tmp_store):
    """同名组合进不了收件箱：回执要说明是「满了」，不是「没有可用段」。"""
    W.upsert_combo("撞名组合", [{"key": "direct", "minutes": 1}])
    for i in range(W.MAX_INBOX):
        W.G.inbox["y%d" % i] = {"name": "占位"}
    r = W.receive_share({"from": "对端",
                         "combos": [{"name": "撞名组合",
                                     "steps": [{"key": "direct", "minutes": 1}]}]})
    assert r["dropped"][0]["reason"] == "收件箱已满", r


def test_receive_share_combo_rejected_by_engine_is_reported(tmp_store, monkeypatch):
    """引擎兜底拒收（归一化后没段）：也要回执，不能静默消失。"""
    monkeypatch.setattr(P, "upsert_combo", lambda *a, **k: (None, []))
    r = W.receive_share({"from": "对端",
                         "combos": [{"name": "被拒", "steps": [{"key": "direct",
                                                                "minutes": 1}]}]})
    assert r["dropped"][0]["name"] == "被拒", r
    assert r["dropped"][0]["reason"] == "没有可用的段", r


def test_share_rejects_non_dict_json(tmp_store):
    """JSON 是数组/字符串而不是对象：按空包处理（鉴权会拒），不能 500。"""
    raw = _share_call("POST", "/api/share", b"[1,2,3]")
    assert raw.startswith(b"HTTP/1.1 4"), raw[:40]


def test_share_handler_swallows_errors_and_close_failure(tmp_store, monkeypatch):
    """处理中途抛异常：记一条带原因的事件，连接照样关掉。

    静默吞掉的后果是推送方只看到「连接被关闭」，而接收方其实已经收下了
    一部分 —— 两边状态对不上，是最难排查的一类。
    """
    before = len(W.G.events)

    def boom(*_a, **_k):
        raise RuntimeError("落库炸了")

    monkeypatch.setattr(share, "receive_share", boom)

    W.G.share_pin = "1234"        # 没设 PIN 时共享口一律 409，走不到落库那一步

    async def go():
        r = asyncio.StreamReader()
        body = json.dumps({"ver": W.SHARE_VER, "pin": "1234",
                           "items": []}).encode()
        r.feed_data(b"POST /api/share HTTP/1.1\r\nHost: x\r\n"
                    b"Content-Length: " + str(len(body)).encode() +
                    b"\r\n\r\n" + body)
        r.feed_eof()
        w = _ShareWriter(close_raises=True)
        await W.handle_share(r, w)
        return w

    w = run_async(go())
    assert w.closed is True
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("共享服务处理出错" in m for m in msgs), msgs


def test_start_sharing_falls_back_to_free_port(tmp_store, monkeypatch):
    """默认端口被占：换一个空闲端口起来，而不是直接放弃共享。"""
    monkeypatch.setattr(wn_ports, "can_bind", lambda p, h: False)
    monkeypatch.setattr(N, "find_free_port", lambda p, h: 9123)
    real_start = asyncio.start_server
    used = []

    async def fake(handler, host, port, **kw):
        # 真绑 0.0.0.0 会在跑测试的机器上开一个局域网可达的端口（还会弹防火墙
        # 授权框）。这里只验「用了 find_free_port 给的端口」，所以收到回环上。
        used.append(port)
        return await real_start(handler, "127.0.0.1", 0, **kw)

    monkeypatch.setattr(asyncio, "start_server", fake)
    monkeypatch.setattr(share, "discovery_loop", lambda: asyncio.sleep(0))

    async def go():
        await W.start_sharing()
        srv, port = W.G.share_server, W.G.share_port
        W.G.share_server, W.G.share_port = None, 0
        if srv is not None:
            srv.close()
            await srv.wait_closed()
        return port

    port = run_async(go())
    assert used == [9123], used
    assert port > 0


def test_start_sharing_reports_bind_failure(tmp_store, monkeypatch):
    """起不来就记一条并置 0：弱网主功能不受影响，界面能提示「共享未开启」。"""
    async def boom(*_a, **_k):
        raise OSError("端口被防火墙拦了")

    monkeypatch.setattr(asyncio, "start_server", boom)
    monkeypatch.setattr(share, "discovery_loop", lambda: asyncio.sleep(0))
    before = len(W.G.events)
    run_async(W.start_sharing())
    assert W.G.share_port == 0
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("未能开启" in m for m in msgs), msgs


def test_start_sharing_survives_discovery_spawn_failure(tmp_store, monkeypatch):
    """发现任务拉不起来（极端情况）：共享服务本身照常可用。"""
    monkeypatch.setattr(share, "discovery_loop", None)   # 不可调用 → create_task 抛错
    real_start = asyncio.start_server

    async def fake(handler, host, port, **kw):
        return await real_start(handler, "127.0.0.1", 0, **kw)

    monkeypatch.setattr(asyncio, "start_server", fake)

    async def go():
        await W.start_sharing()
        srv, port = W.G.share_server, W.G.share_port
        W.G.share_server, W.G.share_port = None, 0
        if srv is not None:
            srv.close()
            await srv.wait_closed()
        return port

    assert run_async(go()) > 0, "发现失败不该把共享服务一起拖垮"
