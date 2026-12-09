# -*- coding: utf-8 -*-
"""共享的引擎侧：收件箱裁决、推送、接收、共享端口 HTTP、局域网发现。

界面侧（`gui_share.py`）已有回调测试；这里测的是**没有界面也会跑**的那一半：
对端推来的东西怎么落库、同名冲突怎么裁决、共享端口收到畸形请求怎么回。
这几条出错都不会报错，只会「东西不见了」或「对面以为推成功了」。
"""
import asyncio
import json
import time

import weaknet as W
from support import run_async


def _inbox(kind="preset", name="场景A", **extra):
    rec = {"from": "对端", "from_id": "p1", "kind": kind, "name": name,
           "at": time.time()}
    rec.update(extra)
    return W._inbox_put(rec)


# ---------------------------------------------------------------- 收件箱裁决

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


# ---------------------------------------------------------------- 接收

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


# ---------------------------------------------------------------- 推送

def test_push_to_peer_rejects_empty_selection(tmp_store):
    assert run_async(W.push_to_peer({"ip": "127.0.0.1"}, [], []))["ok"] is False


def test_push_to_peer_sends_items_and_combos(tmp_store, monkeypatch):
    """环境与组合在同一次请求里过去，事件日志才对得上。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())
    c, _ = W.upsert_combo("推组合", [{"key": "direct", "minutes": 1}])
    seen = {}

    def fake(ip, port, payload, timeout=6):
        seen.update(ip=ip, port=port, payload=payload)
        return {"ok": True, "name": "对端", "accepted": ["推这个"],
                "pending": [], "dropped": []}

    monkeypatch.setattr(W, "_post_share", fake)
    r = run_async(W.push_to_peer({"ip": "10.0.0.2", "share": 8900},
                                 [it["id"]], [c["id"]]))
    assert r["ok"] is True
    assert seen["payload"]["items"][0]["name"] == "推这个"
    assert seen["payload"]["combos"][0]["name"] == "推组合"
    assert seen["port"] == 8900


def test_push_to_peer_fills_pin_from_discovery(tmp_store, monkeypatch):
    """只传 ip:port 时 PIN 从发现结果补 —— 否则每次推送都要手抄，抄错就 403。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())
    W.G.peers["p9"] = {"id": "p9", "ip": "10.0.0.9", "name": "同事",
                       "share": 8900, "ver": 2, "pin": "4321", "at": time.time()}
    seen = {}
    monkeypatch.setattr(W, "_post_share",
                        lambda ip, port, payload, timeout=6:
                        seen.update(payload=payload) or {"ok": True, "accepted": []})
    run_async(W.push_to_peer({"ip": "10.0.0.9"}, [it["id"]], []))
    assert seen["payload"]["pin"] == "4321", seen["payload"].get("pin")


def test_push_to_peer_reports_rejection(tmp_store, monkeypatch):
    """对端拒收（PIN 不对 / 版本不符）：把原因带回界面，不是只说失败。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())
    monkeypatch.setattr(W, "_post_share",
                        lambda *a, **k: {"ok": False, "error": "PIN 不对"})
    r = run_async(W.push_to_peer({"ip": "10.0.0.2"}, [it["id"]], []))
    assert r["ok"] is False
    assert "PIN" in r["error"], r


def test_push_to_peer_reports_transport_error(tmp_store, monkeypatch):
    """网络层直接炸（对方关机）：同样要回结构化失败。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())

    def boom(*a, **k):
        raise OSError("网络不可达")
    monkeypatch.setattr(W, "_post_share", boom)
    r = run_async(W.push_to_peer({"ip": "10.0.0.2"}, [it["id"]], []))
    assert r["ok"] is False
    assert "网络不可达" in r["error"], r


def test_push_to_peer_bad_port_falls_back_to_default(tmp_store, monkeypatch):
    """端口是垃圾值：退回默认共享端口，而不是拼一个非法 URL。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())
    seen = {}
    monkeypatch.setattr(W, "_post_share",
                        lambda ip, port, payload, timeout=6:
                        seen.update(port=port) or {"ok": True, "accepted": []})
    run_async(W.push_to_peer({"ip": "10.0.0.2", "share": "abc"}, [it["id"]], []))
    assert seen["port"] == 8900, seen      # SHARE_PORT


# ---------------------------------------------------------------- 共享端口

def _share_call(method, path, body=None, headers=None):
    """起一次真实共享服务，发一个请求，返回原始响应。"""
    async def go():
        srv = await asyncio.start_server(W.handle_share, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        try:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            head = "%s %s HTTP/1.1\r\nHost: 127.0.0.1\r\n" % (method, path)
            for k, v in (headers or {}).items():
                head += "%s: %s\r\n" % (k, v)
            if body is not None:
                head += "Content-Length: %d\r\n" % len(body)
            w.write(head.encode() + b"\r\n" + (body or b""))
            await w.drain()
            data = await r.read(1 << 20)
            w.close()
            return data
        finally:
            srv.close()
            await srv.wait_closed()

    return run_async(go())


def test_share_hello_announces_identity(tmp_store):
    """/api/hello 是本机名片的唯一来源：缺字段对面就没法显示。"""
    raw = _share_call("GET", "/api/hello")
    assert b"200" in raw.split(b"\r\n", 1)[0], raw[:120]
    body = json.loads(raw.split(b"\r\n\r\n", 1)[1])
    assert body["app"] == "weaknet"
    assert body["need_pin"] is True


def test_share_unknown_path_is_404(tmp_store):
    """只认两个路径：其余一律 404，暴露面越小越好。"""
    raw = _share_call("GET", "/api/secret")
    assert b"404" in raw.split(b"\r\n", 1)[0], raw[:120]


def test_share_requires_pin_when_set(tmp_store):
    """设了 PIN：不带 PIN 的推送必须被拒（403）。

    必须声明 ver=SHARE_VER，否则先撞上「旧版无 PIN → 409」那条，测不到 PIN 校验。
    """
    W.G.share_pin = "1234"
    payload = json.dumps({"from": "对端", "ver": W.SHARE_VER, "items": [
        {"name": "x", "profile": {}}]}).encode()
    raw = _share_call("POST", "/api/share", payload,
                      {"Content-Type": "application/json"})
    assert b"403" in raw.split(b"\r\n", 1)[0], raw[:160]


def test_share_accepts_with_correct_pin(tmp_store):
    """带对 PIN：正常接收并回执 accepted。"""
    W.G.share_pin = "1234"
    payload = json.dumps({"from": "对端", "ver": W.SHARE_VER, "pin": "1234",
                          "items": [
                              {"name": "带PIN来的",
                               "profile": W.default_profile()}]}).encode()
    raw = _share_call("POST", "/api/share", payload,
                      {"Content-Type": "application/json"})
    assert b"200" in raw.split(b"\r\n", 1)[0], raw[:160]
    body = json.loads(raw.split(b"\r\n\r\n", 1)[1])
    assert body["ok"] is True
    assert "带PIN来的" in body["accepted"]


def test_share_rejects_legacy_without_allow(tmp_store):
    """旧版（ver<2，无 PIN）：默认 409 拒收，不能因为「兼容」就放行。"""
    payload = json.dumps({"from": "旧版", "items": [
        {"name": "x", "profile": {}}]}).encode()
    raw = _share_call("POST", "/api/share", payload,
                      {"Content-Type": "application/json"})
    assert b"409" in raw.split(b"\r\n", 1)[0], raw[:160]


def test_share_accepts_legacy_when_allowed(tmp_store):
    """用户显式允许旧版：放行，但内容只进收件箱（不自动入库）。"""
    W.G.allow_legacy = True
    payload = json.dumps({"from": "旧版", "items": [
        {"name": "旧版推的", "profile": W.default_profile()}]}).encode()
    raw = _share_call("POST", "/api/share", payload,
                      {"Content-Type": "application/json"})
    assert b"200" in raw.split(b"\r\n", 1)[0], raw[:160]
    body = json.loads(raw.split(b"\r\n\r\n", 1)[1])
    assert body["accepted"] == [], "旧版推送不能直接入库"
    assert body["pending"][0]["name"] == "旧版推的"


def test_share_bad_json_is_rejected_not_crashed(tmp_store):
    """body 不是 JSON：当成空 payload 走鉴权，回 4xx 而不是把连接挂死。"""
    raw = _share_call("POST", "/api/share", b"not-json",
                      {"Content-Type": "application/json"})
    code = raw.split(b"\r\n", 1)[0]
    assert b"200" not in code, raw[:160]


def test_share_oversized_body_gets_413(tmp_store):
    """超过共享接口上限：413（MAX_BODY_SHARE 是 256KB）。"""
    big = b'{"from":"x","items":[]}' + b" " * (W.MAX_BODY_SHARE + 1024)
    raw = _share_call("POST", "/api/share", big,
                      {"Content-Type": "application/json"})
    assert b"413" in raw.split(b"\r\n", 1)[0], raw[:160]


# ---------------------------------------------------------------- 局域网发现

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
    monkeypatch.setattr(W, "_bind_discover", lambda: (None, 0))
    sent = []
    monkeypatch.setattr(W, "_broadcast_presence", lambda: sent.append(1))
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
    monkeypatch.setattr(W, "upsert_combo", lambda *a, **k: (None, []))
    r = W.receive_share({"from": "对端",
                         "combos": [{"name": "被拒", "steps": [{"key": "direct",
                                                                "minutes": 1}]}]})
    assert r["dropped"][0]["name"] == "被拒", r
    assert r["dropped"][0]["reason"] == "没有可用的段", r


def test_share_rejects_non_dict_json(tmp_store):
    """JSON 是数组/字符串而不是对象：按空包处理（鉴权会拒），不能 500。"""
    raw = _share_call("POST", "/api/share", b"[1,2,3]")
    assert raw.startswith(b"HTTP/1.1 4"), raw[:40]


class _ShareWriter:
    def __init__(self, close_raises=False):
        self.chunks = []
        self.closed = False
        self.close_raises = close_raises

    def get_extra_info(self, name, default=None):
        return default

    def write(self, b):
        self.chunks.append(bytes(b))

    async def drain(self):
        pass

    def close(self):
        self.closed = True
        if self.close_raises:
            raise OSError("close 失败")

    @property
    def data(self):
        return b"".join(self.chunks)


def test_share_handler_swallows_errors_and_close_failure(tmp_store, monkeypatch):
    """处理中途抛异常：记一条带原因的事件，连接照样关掉。

    静默吞掉的后果是推送方只看到「连接被关闭」，而接收方其实已经收下了
    一部分 —— 两边状态对不上，是最难排查的一类。
    """
    before = len(W.G.events)

    def boom(*_a, **_k):
        raise RuntimeError("落库炸了")

    monkeypatch.setattr(W, "receive_share", boom)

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


# ---------------------------------------------------------------- 启动共享

def test_start_sharing_falls_back_to_free_port(tmp_store, monkeypatch):
    """默认端口被占：换一个空闲端口起来，而不是直接放弃共享。"""
    monkeypatch.setattr(W, "can_bind", lambda p, h: False)
    monkeypatch.setattr(W, "find_free_port", lambda p, h: 9123)
    real_start = asyncio.start_server
    used = []

    async def fake(handler, host, port, **kw):
        # 真绑 0.0.0.0 会在跑测试的机器上开一个局域网可达的端口（还会弹防火墙
        # 授权框）。这里只验「用了 find_free_port 给的端口」，所以收到回环上。
        used.append(port)
        return await real_start(handler, "127.0.0.1", 0, **kw)

    monkeypatch.setattr(asyncio, "start_server", fake)
    monkeypatch.setattr(W, "discovery_loop", lambda: asyncio.sleep(0))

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
    monkeypatch.setattr(W, "discovery_loop", lambda: asyncio.sleep(0))
    before = len(W.G.events)
    run_async(W.start_sharing())
    assert W.G.share_port == 0
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("未能开启" in m for m in msgs), msgs


def test_start_sharing_survives_discovery_spawn_failure(tmp_store, monkeypatch):
    """发现任务拉不起来（极端情况）：共享服务本身照常可用。"""
    monkeypatch.setattr(W, "discovery_loop", None)   # 不可调用 → create_task 抛错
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
