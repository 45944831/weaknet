# -*- coding: utf-8 -*-
"""共享协议的数据规则：鉴权、同名进收件箱、旧版只读降级、收件箱满。

这些规则决定「别人推来的东西会不会悄悄覆盖你调好的场景」，
默认必须是保守的：同名不覆盖、旧版不强收、满了要回执。
"""
import pytest

import weaknet as W
from support import run_async

pytestmark = pytest.mark.unit


def payload(items=None, combos=None, name="同事", ver=2, pin=""):
    return {"ver": ver, "pin": pin, "from": name, "from_id": "peer1",
            "items": items or [], "combos": combos or []}


def names():
    return [it["name"] for it in W.get_user_presets()]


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
    monkeypatch.setattr(W, "MAX_INBOX", 1)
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


# ---------------------------------------------------------------- PIN 退避（S3）

def test_pin_failures_lock_source_after_threshold(tmp_store):
    """4 位 PIN 只有 1 万种组合，没有退避等于可以穷举。"""
    W.G.share_pin = "1234"
    W.G.share_fail.clear()
    ip = "192.168.1.50"
    for _ in range(W.SHARE_FAIL_FREE - 1):
        err = W.share_auth_error({"ver": 2, "pin": "0000"}, peer_ip=ip)
        assert err is not None and err[0] == 403

    err = W.share_auth_error({"ver": 2, "pin": "0000"}, peer_ip=ip)
    assert err is not None and err[0] == 429 and "锁定" in err[1]

    # 锁定期内即使 PIN 正确也拒绝——否则先锁再猜对就能绕过退避
    err = W.share_auth_error({"ver": 2, "pin": "1234"}, peer_ip=ip)
    assert err is not None and err[0] == 429

    # 退避只针对来源，别把正常设备一起关在门外
    assert W.share_auth_error({"ver": 2, "pin": "1234"},
                              peer_ip="192.168.1.51") is None


def test_pin_success_clears_failure_counter(tmp_store):
    W.G.share_pin = "1234"
    W.G.share_fail.clear()
    ip = "10.0.0.9"
    for _ in range(3):
        assert W.share_auth_error({"ver": 2, "pin": "0000"}, peer_ip=ip)[0] == 403
    assert W.share_auth_error({"ver": 2, "pin": "1234"}, peer_ip=ip) is None
    assert W.share_throttle_left(ip) == 0
    assert ip not in W.G.share_fail


def test_pin_backoff_does_not_break_loopback_without_ip(tmp_store):
    """没有来源 IP（单测/嵌入式调用）时不能误锁，行为保持原样。"""
    W.G.share_pin = "1234"
    W.G.share_fail.clear()
    for _ in range(10):
        assert W.share_auth_error({"ver": 2, "pin": "0000"})[0] == 403


# ---------------------------------------------------------------- 畸形输入

def test_unknown_inbox_action_is_rejected_not_treated_as_overwrite(tmp_store):
    """动作拼错不能默认按「覆盖」处理：那等于一个错参数就改掉本地场景。"""
    W.G.share_pin = "1234"
    W.G.allow_legacy = False
    W.receive_share(payload(items=[{"name": "甲", "profile": {}}]), only_inbox=True)
    iid = next(iter(W.G.inbox))
    res = W.resolve_inbox(iid, "overwrit")          # 少一个 e
    assert res["ok"] is False and "未知操作" in res["error"]
    assert iid in W.G.inbox                          # 条目还在，用户可以重试


def test_malformed_combo_minutes_does_not_lose_inbox_item(tmp_store):
    """对端把 minutes 写成字符串时，不能先 pop 再抛异常 —— 条目会凭空消失。"""
    W.G.share_pin = "1234"
    W.G.allow_legacy = False
    W.receive_share(payload(combos=[{
        "name": "坏段组合",
        "steps": [{"key": "5g", "minutes": "1", "seconds": None},
                  {"key": "5g", "minutes": "abc", "seconds": []}],
    }]), only_inbox=True)
    iid = next(iter(W.G.inbox))
    res = W.resolve_inbox(iid, "overwrite")
    # 畸形时长按 0 处理（第二段 0 秒被引擎丢弃），组合仍能落库
    assert res["ok"] is True, res
    assert iid not in W.G.inbox


def test_resolve_shared_steps_clamps_and_survives_garbage():
    steps, dropped = W._resolve_shared_steps([
        {"key": "5g", "minutes": "7", "seconds": "30.9"},
        {"key": "5g", "minutes": None, "seconds": []},
        {"key": "no_such_scene", "minutes": 1, "seconds": 0},
        "not a dict",
    ])
    assert len(steps) == 2
    assert steps[0]["minutes"] == 7 and steps[0]["seconds"] == 30
    assert steps[1]["minutes"] == 0 and steps[1]["seconds"] == 0
    assert len(dropped) == 1


def test_safe_int_handles_common_garbage():
    assert W._safe_int("5") == 5
    assert W._safe_int("5.9") == 5
    assert W._safe_int(None) == 0
    assert W._safe_int([]) == 0
    assert W._safe_int("abc", 9) == 9
    assert W._safe_int(float("inf"), 3) == 3


def test_clean_name_strips_control_chars():
    """设备名会进日志/事件环/报告：ANSI 转义能伪造终端输出，NUL 会截断下游。"""
    assert W.clean_name("\x1b[31m红\x1b[0m") == "[31m红[0m"
    assert W.clean_name("a\x00b") == "ab"
    assert W.clean_name("正常 设备") == "正常 设备"
    assert W.clean_name("   ") == "WeakNet"
    assert len(W.clean_name("超" * 50)) == 24


# ---------------------------------------------------------------- 局域网发现

class _Sock:
    """只够让 create_datagram_endpoint 拒绝它：用来走「监听失败」分支。"""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_bind_discover_gives_up_when_every_port_taken(monkeypatch):
    """整段 UDP 端口都被占：返回空，调用方据此关掉「收听」但仍能广播。"""
    import socket as _s

    def boom(*_a, **_k):
        raise OSError("端口被占")

    monkeypatch.setattr(_s, "socket", boom)
    assert W._bind_discover() == (None, 0)


def test_discovery_loop_without_listen_socket_still_broadcasts(monkeypatch):
    """端口全占时不能整条停掉：别人还得能发现本机。"""
    import asyncio

    sent = []
    monkeypatch.setattr(W, "_bind_discover", lambda: (None, 0))
    monkeypatch.setattr(W, "_broadcast_presence", lambda: sent.append(1))
    bak = W.G.discover_listen
    before = len(W.G.events)

    async def go():
        t = asyncio.create_task(W.discovery_loop())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    try:
        run_async(go())
    finally:
        W.G.discover_listen = bak
    assert W.G.discover_listen is False
    assert sent, "没有监听 socket 时也必须继续广播"
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("未能监听" in m for m in msgs), msgs


def test_discovery_loop_survives_endpoint_failure(monkeypatch):
    """UDP 端点建不起来（sock 不可用）：关掉 socket、记一条，循环继续。"""
    import asyncio

    sock = _Sock()
    monkeypatch.setattr(W, "_bind_discover", lambda: (sock, 12345))
    monkeypatch.setattr(W, "_broadcast_presence", lambda: None)
    bak = W.G.discover_listen
    before = len(W.G.events)

    async def go():
        t = asyncio.create_task(W.discovery_loop())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    try:
        run_async(go())
    finally:
        W.G.discover_listen = bak
    assert sock.closed is True, "建端点失败必须把 socket 关掉，否则端口一直被占"
    assert W.G.discover_listen is False
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("未能监听" in m for m in msgs), msgs


def test_discovery_loop_logs_broadcast_failure(monkeypatch):
    """广播发不出去（没有网卡 / 被防火墙拦）：记一条，别让循环退出。"""
    import asyncio

    calls = []

    def boom():
        calls.append(1)
        raise OSError("网络不可达")

    monkeypatch.setattr(W, "_bind_discover", lambda: (None, 0))
    monkeypatch.setattr(W, "_broadcast_presence", boom)
    before = len(W.G.events)

    async def go():
        t = asyncio.create_task(W.discovery_loop())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    run_async(go())
    assert calls, "广播根本没被调用"
    msgs = [e["msg"] for e in list(W.G.events)[before:]]
    assert any("广播失败" in m for m in msgs), msgs
