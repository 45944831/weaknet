# -*- coding: utf-8 -*-
"""共享服务引擎侧用例：推送 / 共享端口 HTTP。

从 `tests/test_integration_share_engine.py` 按分节拆出，用例体与原文件逐字一致。
共享的构造/桩类在 `tests/_share_engine_support.py`；tmp_store 夹具由 conftest
提供。真值来源：收件箱裁决与冲突处理是产品决策，协议字段是协议真值。
"""

import pytest

pytestmark = pytest.mark.integration
import json
import time
import weaknet as W
import wn_share as share
from support import run_async

from _share_engine_support import _share_call  # noqa: E402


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

    monkeypatch.setattr(share, "_post_share", fake)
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
    monkeypatch.setattr(share, "_post_share",
                        lambda ip, port, payload, timeout=6:
                        seen.update(payload=payload) or {"ok": True, "accepted": []})
    run_async(W.push_to_peer({"ip": "10.0.0.9"}, [it["id"]], []))
    assert seen["payload"]["pin"] == "4321", seen["payload"].get("pin")


def test_push_to_peer_reports_rejection(tmp_store, monkeypatch):
    """对端拒收（PIN 不对 / 版本不符）：把原因带回界面，不是只说失败。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())
    monkeypatch.setattr(share, "_post_share",
                        lambda *a, **k: {"ok": False, "error": "PIN 不对"})
    r = run_async(W.push_to_peer({"ip": "10.0.0.2"}, [it["id"]], []))
    assert r["ok"] is False
    assert "PIN" in r["error"], r


def test_push_to_peer_reports_transport_error(tmp_store, monkeypatch):
    """网络层直接炸（对方关机）：同样要回结构化失败。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())

    def boom(*a, **k):
        raise OSError("网络不可达")
    monkeypatch.setattr(share, "_post_share", boom)
    r = run_async(W.push_to_peer({"ip": "10.0.0.2"}, [it["id"]], []))
    assert r["ok"] is False
    assert "网络不可达" in r["error"], r


def test_push_to_peer_bad_port_falls_back_to_default(tmp_store, monkeypatch):
    """端口是垃圾值：退回默认共享端口，而不是拼一个非法 URL。"""
    it, _ = W.upsert_user_preset("推这个", W.default_profile())
    seen = {}
    monkeypatch.setattr(share, "_post_share",
                        lambda ip, port, payload, timeout=6:
                        seen.update(port=port) or {"ok": True, "accepted": []})
    run_async(W.push_to_peer({"ip": "10.0.0.2", "share": "abc"}, [it["id"]], []))
    assert seen["port"] == 8900, seen      # SHARE_PORT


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
