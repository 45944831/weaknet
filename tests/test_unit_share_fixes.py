# -*- coding: utf-8 -*-
"""补测缺陷回归：分享丢段回执、规则推送跨端一致、收件箱失败可重试、子网广播掩码。

覆盖报告 §#5 / §#10 与收件箱先删后写问题：
- PC 子网定向广播按真实掩码计算（/16 下不再误算成 172.16.3.255）；
- 组合部分丢段进 dropped 回执，推送方 GUI 如实提示丢段原因；
- 推送方「什么都没送达（accepted/pending 均空且有 dropped）」返回 ok=False，
  GUI 显示推送失败而非「已推送给」；
- 按域名规则仅 Windows 支持：纯规则推送 Windows→Windows 可用；发往 Android 时
  本地拒发/如实标 dropped，绝不谎称「进对方收件箱」；
- resolve_inbox 写库失败保留条目可重试。
"""
import asyncio

import pytest

import gui.share as SHARE
import weaknet as W
import wn_preset as P
import wn_rules as R
import wn_share as share
from support import run_async

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------- 子网广播（D11）

def test_subnet_broadcast_uses_real_prefix_not_24():
    assert share._subnet_broadcast("172.16.3.10", "255.255.0.0") == "172.16.255.255"
    assert share._subnet_broadcast("192.168.16.50", "255.255.255.0") == "192.168.16.255"
    # /21 下主机位跨两个八位组：绝不能靠「最后一段改 255」凑
    assert share._subnet_broadcast("10.1.5.20", "255.255.248.0") == "10.1.7.255"


def test_subnet_broadcast_rejects_invalid_or_non_broadcast():
    assert share._subnet_broadcast("127.0.0.1", "255.0.0.0") is None
    assert share._subnet_broadcast("", "255.255.255.0") is None
    assert share._subnet_broadcast("not-an-ip", "255.255.255.0") is None
    assert share._subnet_broadcast("10.0.0.5", "255.255.255.255") is None
    assert share._subnet_broadcast("10.0.0.5", "999.0.0.0") is None


def test_parse_ipconfig_netmask_english_and_chinese():
    en = (
        "Windows IP Configuration\r\n\r\n"
        "Wireless LAN adapter Wi-Fi:\r\n"
        "   IPv4 Address. . . . . . . . . . . : 172.16.3.10(Preferred)\r\n"
        "   Subnet Mask . . . . . . . . . . . : 255.255.0.0\r\n"
        "   Default Gateway . . . . . . . . . : 172.16.0.1\r\n"
    )
    zh = (
        "无线局域网适配器 WLAN:\r\n"
        "   IPv4 地址 . . . . . . . . . . . . : 192.168.1.23(首选)\r\n"
        "   子网掩码  . . . . . . . . . . . . : 255.255.255.0\r\n"
    )
    assert share._parse_ipconfig_netmask(en, "172.16.3.10") == "255.255.0.0"
    assert share._parse_ipconfig_netmask(zh, "192.168.1.23") == "255.255.255.0"
    assert share._parse_ipconfig_netmask(en, "10.0.0.1") is None


class _FakeDgramSock:
    sent = []

    def __init__(self, *_a, **_k):
        pass

    def setsockopt(self, *_a):
        pass

    def settimeout(self, *_a):
        pass

    def sendto(self, data, addr):
        _FakeDgramSock.sent.append(addr[0])

    def close(self):
        pass


def test_broadcast_presence_uses_lan_netmask(monkeypatch):
    _FakeDgramSock.sent = []
    monkeypatch.setattr(share.socket, "socket", _FakeDgramSock)
    monkeypatch.setattr(share.G, "lan_ip", "172.16.3.10")
    monkeypatch.setattr(share, "_lan_netmask", lambda ip: "255.255.0.0")
    share._broadcast_presence()
    assert "255.255.255.255" in _FakeDgramSock.sent
    assert "172.16.255.255" in _FakeDgramSock.sent
    assert "172.16.3.255" not in _FakeDgramSock.sent


def test_broadcast_presence_falls_back_when_netmask_unknown(monkeypatch):
    _FakeDgramSock.sent = []
    monkeypatch.setattr(share.socket, "socket", _FakeDgramSock)
    monkeypatch.setattr(share.G, "lan_ip", "192.168.7.8")
    monkeypatch.setattr(share, "_lan_netmask", lambda ip: None)
    share._broadcast_presence()
    assert "192.168.7.255" in _FakeDgramSock.sent


# ---------------------------------------------------------------- 丢段回执与全丢成败（D7）

def test_receive_share_partial_drop_enters_dropped_receipt(tmp_store):
    r = W.receive_share({"from": "对端", "combos": [{
        "name": "半可用",
        "steps": [{"key": "direct", "minutes": 1},
                  {"key": "no-such-scene", "minutes": 1}],
    }]})
    assert r["ok"] is True
    assert r["accepted"] == [W.COMBO_SHARE_MARK + "半可用"]
    assert any(d.get("name") == "半可用" and "第2段" in d.get("reason", "")
               for d in r["dropped"]), r


def test_push_to_peer_all_dropped_returns_not_ok_and_keeps_dropped(tmp_store, monkeypatch):
    c, _ = W.upsert_combo("推过去全丢", [{"key": "direct", "minutes": 1}])
    monkeypatch.setattr(share, "_post_share", lambda ip, port, payload, timeout=6: {
        "ok": True, "name": "对端", "accepted": [], "pending": [],
        "dropped": [{"name": "推过去全丢", "reason": "本机没有可用场景"}],
    })
    r = run_async(W.push_to_peer({"ip": "10.0.0.2", "share": 8900}, [], [c["id"]]))
    assert r["ok"] is False, r
    assert "本机没有可用场景" in r["error"], r
    assert r["dropped"] and r["dropped"][0]["name"] == "推过去全丢", r


@pytest.mark.integration
def test_push_to_peer_all_dropped_over_real_http_roundtrip(tmp_store):
    W.G.share_pin = "1234"
    up, _ = W.upsert_user_preset("马上删掉的场景", {"down_kbps": 123})
    c, _ = W.upsert_combo("HTTP全丢组合", [{"key": "u:" + up["id"], "minutes": 1}])
    # 组合仍引用已删场景（无快照可带），对端也没有同名自定义场景 → 一段都落不下
    P.delete_user_preset(up["id"])
    remote_store = tmp_store / "remote_presets.json"

    async def receiver(reader, writer):
        saved_files = P._PRESET_FILES
        saved_combos, saved_presets = W.G.combos, W.G.user_presets
        P._PRESET_FILES = [remote_store]
        W.G.combos, W.G.user_presets = None, None
        try:
            await W.handle_share(reader, writer)
        finally:
            P._PRESET_FILES = saved_files
            W.G.combos, W.G.user_presets = saved_combos, saved_presets

    async def go():
        srv = await asyncio.start_server(receiver, "127.0.0.1", 0)
        try:
            port = srv.sockets[0].getsockname()[1]
            return await W.push_to_peer({"ip": "127.0.0.1", "share": port,
                                         "pin": "1234"}, [], [c["id"]])
        finally:
            srv.close()
            await srv.wait_closed()

    r = run_async(go())
    assert r["ok"] is False, r
    assert r["dropped"] and "error" in r, r


# ---------------------------------------------------------------- 规则推送三路一致（D6 / D9）

@pytest.fixture
def clean_rules(monkeypatch):
    snapshot = list(R.get_rules())
    try:
        yield R
    finally:
        R.set_rules(snapshot)


def test_push_to_peer_pure_rules_to_windows_supported(tmp_store, clean_rules, monkeypatch):
    clean_rules.set_rules([{"match": "rules-ok.example.com",
                            "profile": {"down_kbps": 120}}])
    sent = {}

    def fake_post(ip, port, payload, timeout=6):
        sent.update(payload)
        return {"ok": True, "name": "对端PC", "accepted": [],
                "pending": [{"id": "r1", "name": "按域名规则（1 条）", "kind": "rules"}],
                "dropped": []}

    monkeypatch.setattr(share, "_post_share", fake_post)
    r = run_async(W.push_to_peer({"ip": "10.0.0.5", "platform": "windows"},
                                 [], [], include_rules=True))
    assert r["ok"] is True, r
    assert r["rules"] == 1, r
    assert len(sent.get("rules") or []) == 1, sent


def test_push_to_peer_pure_rules_to_android_rejected_clearly(tmp_store, clean_rules, monkeypatch):
    clean_rules.set_rules([{"match": "rules-no.example.com",
                            "profile": {"down_kbps": 120}}])
    called = []
    monkeypatch.setattr(share, "_post_share",
                        lambda *a, **k: called.append(1) or {"ok": True})
    r = run_async(W.push_to_peer({"ip": "10.0.0.6", "platform": "android"},
                                 [], [], include_rules=True))
    assert r["ok"] is False, r
    assert "Android" in r["error"] and "规则" in r["error"], r
    assert r["error"] != "没找到要推送的内容", r
    assert not called, "已知对方是 Android 且只推规则：本地就该拦下，不发无意义请求"


def test_push_to_peer_mixed_rules_to_android_does_not_lie(tmp_store, clean_rules, monkeypatch):
    clean_rules.set_rules([{"match": "rules-mix.example.com",
                            "profile": {"down_kbps": 120}}])
    it, _ = W.upsert_user_preset("带场景推手机", W.default_profile())

    def fake_post(ip, port, payload, timeout=6):
        if payload.get("rules"):
            # 即使调用方把 rules 发过去，Android 也只会在 dropped 里拒收
            return {"ok": True, "name": "手机", "accepted": ["带场景推手机"],
                    "pending": [],
                    "dropped": [{"name": "按域名规则",
                                 "reason": "Android 不支持按域名规则（仅 Windows 支持）"}]}
        return {"ok": True, "name": "手机", "accepted": ["带场景推手机"],
                "pending": [], "dropped": []}

    monkeypatch.setattr(share, "_post_share", fake_post)
    r = run_async(W.push_to_peer({"ip": "10.0.0.6", "platform": "android"},
                                 [it["id"]], [], include_rules=True))
    assert r["ok"] is True and r["accepted"], r
    assert r["rules"] == 0, "规则没到对方收件箱就不能在 rules 里报已推条数：%r" % (r,)
    assert any("规则" in str(d.get("reason", "")) for d in r["dropped"]), r


def test_receive_share_pure_unsupported_rule_payload_shape(tmp_store):
    # Windows 自身收到合法规则包：进收件箱；非法规则包：进 dropped（不静默丢）
    r = W.receive_share({"from": "对端", "rules": [
        {"match": "pc-rules.example.com", "profile": {"down_kbps": 50}}]})
    assert r["ok"] and len(r["pending"]) == 1 and r["pending"][0]["kind"] == "rules"


# ---------------------------------------------------------------- 收件箱失败可重试（D7）

def test_resolve_inbox_combo_upsert_failure_keeps_item_for_retry(tmp_store, monkeypatch):
    W.upsert_combo("同名组合", [{"key": "direct", "minutes": 1}])
    res = W.receive_share({"from": "对端", "combos": [
        {"name": "同名组合", "steps": [{"key": "4g", "minutes": 2}]}]})
    iid = res["pending"][0]["id"]

    real_upsert = P.upsert_combo
    calls = []

    def flaky_upsert(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("模拟落盘失败")
        return real_upsert(*a, **k)

    monkeypatch.setattr(P, "upsert_combo", flaky_upsert)
    r1 = W.resolve_inbox(iid, "overwrite")
    assert r1["ok"] is False and r1.get("error"), r1
    assert iid in W.G.inbox, "写库抛异常后收件箱条目被删了，用户无法重试"

    r2 = W.resolve_inbox(iid, "overwrite")
    assert r2["ok"] is True and iid not in W.G.inbox, r2


def test_resolve_inbox_combo_upsert_none_keeps_item_for_retry(tmp_store, monkeypatch):
    W.upsert_combo("兜底组合", [{"key": "direct", "minutes": 1}])
    res = W.receive_share({"from": "对端", "combos": [
        {"name": "兜底组合", "steps": [{"key": "4g", "minutes": 2}]}]})
    iid = res["pending"][0]["id"]
    monkeypatch.setattr(P, "upsert_combo", lambda *a, **k: (None, []))
    r1 = W.resolve_inbox(iid, "overwrite")
    assert r1["ok"] is False and iid in W.G.inbox, (r1, dict(W.G.inbox))


def test_resolve_inbox_preset_upsert_failure_keeps_item_for_retry(tmp_store, monkeypatch):
    W.upsert_user_preset("同名环境", {"down_kbps": 100})
    res = W.receive_share({"from": "对端", "items": [
        {"name": "同名环境", "profile": {"down_kbps": 300}}]})
    iid = res["pending"][0]["id"]

    real_upsert = P.upsert_user_preset
    calls = []

    def flaky_upsert(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("磁盘忙")
        return real_upsert(*a, **k)

    monkeypatch.setattr(P, "upsert_user_preset", flaky_upsert)
    r1 = W.resolve_inbox(iid, "overwrite")
    assert r1["ok"] is False and r1.get("error"), r1
    assert iid in W.G.inbox, "自定义环境写库失败不应丢收件箱条目"

    r2 = W.resolve_inbox(iid, "overwrite")
    assert r2["ok"] is True and iid not in W.G.inbox, r2
    assert W.get_user_presets()[0]["profile"]["down_kbps"] == 300


# ---------------------------------------------------------------- GUI 推送提示与按钮（D6 / D7 / D9）

class _Var:
    def __init__(self, v=False):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


class _Btn:
    def __init__(self, sel=()):
        self._sel = tuple(sel)
        self.kw = {}

    def config(self, **kw):
        self.kw.update(kw)

    configure = config

    def curselection(self):
        return self._sel


class _GuiFake:
    def __init__(self, peer_sel=(0,), mine_sel=(), combo_sel=(), peer=None):
        self.share_win = object()
        self.share_peers = _Btn(peer_sel)
        self.share_mine = _Btn(mine_sel)
        self.share_combo = _Btn(combo_sel)
        self.share_inbox = _Btn(())
        self.share_peer_list = [peer or {"id": "p1", "name": "对端",
                                         "ip": "10.0.0.6", "platform": "windows"}]
        self.share_mine_list = [{"id": "m1", "name": "场景A"}]
        self.share_combo_list = []
        self.share_inbox_list = []
        self.btn_push = _Btn()
        self.btn_in_over = _Btn()
        self.btn_in_keep = _Btn()
        self.btn_in_save = _Btn()
        self.lab_share_tip = _Btn()
        self.share_include_rules = _Var(False)

    def _run(self, coro):
        if hasattr(coro, "close"):
            coro.close()
        return self.next_res

    def reload_share(self):
        pass

    def refresh(self):
        pass


def test_gui_push_button_enabled_for_rules_only_when_checked():
    o = _GuiFake(peer_sel=(0,), mine_sel=(), combo_sel=())
    o.share_include_rules.set(True)
    SHARE.ShareMixin._share_sync_btns(o)
    assert o.btn_push.kw.get("state") == "normal", o.btn_push.kw
    o.share_include_rules.set(False)
    SHARE.ShareMixin._share_sync_btns(o)
    assert o.btn_push.kw.get("state") == "disabled"


def test_gui_push_pure_rules_success_tip_has_no_dangling_colon():
    o = _GuiFake(peer_sel=(0,))
    o.share_include_rules.set(True)
    o.next_res = {"ok": True, "to": "书房PC", "accepted": [],
                  "pending": [{"name": "按域名规则（2 条）", "kind": "rules"}],
                  "dropped": [], "rules": 2}
    SHARE.ShareMixin.push_share(o)
    txt = o.lab_share_tip.kw.get("text", "")
    assert "已推送给" in txt and "按域名规则" in txt and "进对方收件箱" in txt, txt
    assert "：\n" not in txt and not txt.endswith("：") and "：（" not in txt, txt


def test_gui_push_android_rules_dropped_never_says_into_inbox():
    o = _GuiFake(peer_sel=(0,), mine_sel=(0,),
                 peer={"id": "p1", "name": "手机", "ip": "10.0.0.6",
                       "platform": "android"})
    o.share_include_rules.set(True)
    o.next_res = {
        "ok": True, "to": "手机", "accepted": ["场景A"], "pending": [],
        "dropped": [{"name": "按域名规则",
                     "reason": "Android 不支持按域名规则（仅 Windows 支持）"}],
        "rules": 0,
    }
    SHARE.ShareMixin.push_share(o)
    txt = o.lab_share_tip.kw.get("text", "")
    assert "已推送给" in txt, txt
    assert "进对方收件箱" not in txt, txt
    assert "规则" in txt and ("收不下" in txt or "未" in txt), txt
    assert "Android" in txt and "不支持" in txt, "丢段提示要带出具体原因，不能只报名字：%r" % txt


def test_gui_push_all_dropped_shows_failure_not_pushed():
    o = _GuiFake(peer_sel=(0,), mine_sel=(0,))
    o.next_res = {"ok": False, "error": "对方那边收不下：场景A（没有可用的段）",
                  "accepted": [], "pending": [],
                  "dropped": [{"name": "场景A", "reason": "没有可用的段"}]}
    SHARE.ShareMixin.push_share(o)
    txt = o.lab_share_tip.kw.get("text", "")
    assert txt.startswith("推送失败"), txt
    assert "已推送给" not in txt and "没有可用的段" in txt, txt


# ---------------------------------------------------------------- 掩码/缓存/回执边界补全（覆盖率守卫）


def test_subnet_broadcast_and_netmask_more_edges():
    # 本身已是子网广播地址时不重复当定向广播发；0.0.0.0/0 的全网广播地址也不用
    assert share._subnet_broadcast("172.16.255.255", "255.255.0.0") is None
    assert share._subnet_broadcast("0.0.0.0", "0.0.0.0") is None
    assert share._is_netmask("not-a-mask") is False
    assert share._is_netmask("0.0.0.0") is False
    assert share._is_netmask("255.255.255.0") is True
    assert share._parse_ipconfig_netmask("", "10.0.0.1") is None
    assert share._parse_ipconfig_netmask("IPv4 : 10.0.0.1", "") is None


def test_parse_ipconfig_skips_blank_nonmask_and_stops_at_next_ip():
    # 1) 紧跟无冒号非缩进行 → 认为已到下一块，立即停（不误取别块掩码）
    txt_break_plain = (
        "无线局域网适配器标题无冒号\n"
        "   IPv4 地址 : 10.1.2.3(首选)\n"
        "下一个配置段标题\n"
        "   子网掩码 : 255.255.255.0\n"
    )
    assert share._parse_ipconfig_netmask(txt_break_plain, "10.1.2.3") is None

    # 2) 空行无冒号 → 继续；非掩码说明文字 → 跳过；随后拿到真掩码
    txt_skip_blank = (
        "   IPv4 地址 : 10.1.2.4(首选)\n"
        "   \n"
        "   备注 : 普通说明abc\n"
        "   子网掩码 : 255.255.255.0\n"
    )
    assert share._parse_ipconfig_netmask(txt_skip_blank, "10.1.2.4") == "255.255.255.0"

    # 3) 空值字段也走 ValueError 跳过；撞到下一行合法 IPv4（非掩码）→ 停止串行
    txt_next_ip = (
        "   IPv4 地址 : 10.1.2.5\n"
        "   空值行 :   \n"
        "   其它地址 : 172.16.0.1\n"
        "   子网掩码 : 255.0.0.0\n"
    )
    assert share._parse_ipconfig_netmask(txt_next_ip, "10.1.2.5") is None


def test_lan_netmask_cache_and_win_subprocess_paths(monkeypatch, tmp_store):
    from types import SimpleNamespace
    saved_cache = dict(share._NETMASK_CACHE)
    share._NETMASK_CACHE.clear()
    try:
        assert share._lan_netmask("") is None
        assert share._lan_netmask("127.0.0.1") is None

        # 非 Windows：直接返回 None 并写入缓存（二次调用命中缓存）
        monkeypatch.setattr(share, "IS_WIN", False)
        assert share._lan_netmask("10.20.30.40") is None
        assert share._NETMASK_CACHE["10.20.30.40"] is None
        assert share._lan_netmask("10.20.30.40") is None

        # 缓存满 16 条触发清空，防无限增长
        share._NETMASK_CACHE.clear()
        for i in range(16):
            share._NETMASK_CACHE["10.99.0.%d" % i] = "255.255.255.0"
        assert share._lan_netmask("10.20.30.41") is None
        assert len(share._NETMASK_CACHE) == 1

        # Windows + ipconfig 正常输出：解析出对应网卡掩码
        ipconfig_en = (
            "Windows IP Configuration\r\n"
            "   IPv4 Address : 10.20.30.50\r\n"
            "   Subnet Mask : 255.255.0.0\r\n"
        )
        monkeypatch.setattr(share, "IS_WIN", True)
        monkeypatch.setattr(share.subprocess, "run",
                            lambda *a, **k: SimpleNamespace(
                                stdout=ipconfig_en.encode("ascii")))
        assert share._lan_netmask("10.20.30.50") == "255.255.0.0"

        # Windows + ipconfig 超时/异常：不向外抛，记 None 缓存
        def _boom(*_a, **_k):
            raise RuntimeError("ipconfig timeout")

        monkeypatch.setattr(share.subprocess, "run", _boom)
        assert share._lan_netmask("10.20.30.51") is None
        assert share._NETMASK_CACHE["10.20.30.51"] is None
    finally:
        share._NETMASK_CACHE.clear()
        share._NETMASK_CACHE.update(saved_cache)


def test_broadcast_presence_skips_loopback_and_survives_netmask_error(monkeypatch, tmp_store):
    _FakeDgramSock.sent = []
    monkeypatch.setattr(share.socket, "socket", _FakeDgramSock)
    monkeypatch.setattr(share.G, "lan_ip", "127.0.0.1")
    share._broadcast_presence()
    assert set(_FakeDgramSock.sent) == {"255.255.255.255"}

    _FakeDgramSock.sent = []
    monkeypatch.setattr(share.G, "lan_ip", "172.16.3.10")
    monkeypatch.setattr(share, "_lan_netmask",
                        lambda ip: (_ for _ in ()).throw(RuntimeError("netmask boom")))
    share._broadcast_presence()     # 计算掩码异常只写日志，仍保底发全局广播
    assert "255.255.255.255" in _FakeDgramSock.sent
    assert "172.16.255.255" not in _FakeDgramSock.sent


def test_receive_share_rules_inbox_full_reports_dropped(tmp_store, monkeypatch):
    monkeypatch.setattr(W.G, "inbox", {"old": {"id": "old", "name": "已有条目"}})
    monkeypatch.setattr(share.CF, "MAX_INBOX", 1)
    r = W.receive_share({"from": "对端满", "rules": [
        {"match": "inbox-full-cov.example.com", "profile": {"down_kbps": 50}}]})
    assert r["ok"] is True and r["pending"] == []
    assert any(d.get("reason") == "收件箱已满" and "按域名规则" in d.get("name", "")
               for d in r["dropped"]), r
    assert list(W.G.inbox) == ["old"], "收件箱满时不能挤掉或覆盖原有条目"


def test_resolve_inbox_rules_bad_payload_and_preset_none_keep_item(tmp_store, monkeypatch):
    monkeypatch.setattr(W.G, "inbox", {
        "rbad": {"id": "rbad", "name": "坏规则", "from": "对端",
                 "kind": "rules", "rules": {"not": "a list"}},
        "p1": {"id": "p1", "name": "环境", "from": "对端",
               "kind": "preset", "profile": {"down_kbps": 100}},
    })
    r_rename = W.resolve_inbox("rbad", "rename")
    assert r_rename["ok"] is False and "不支持另存为" in r_rename["error"]

    r_rules = W.resolve_inbox("rbad", "overwrite")
    assert r_rules["ok"] is False and "数组" in r_rules["error"], r_rules
    assert "rbad" in W.G.inbox, "规则落库失败不能删收件箱条目"

    monkeypatch.setattr(P, "upsert_user_preset", lambda *a, **k: (None, []))
    r_p = W.resolve_inbox("p1", "overwrite")
    assert r_p["ok"] is False and "环境保存失败" in r_p["error"], r_p
    assert "p1" in W.G.inbox


def test_push_to_peer_invalid_port_fallback_and_empty_ip(tmp_store):
    it, _ = W.upsert_user_preset("边界推送场景", {"down_kbps": 100})
    # share 端口超范围回落 SHARE_PORT，但 ip 为空最终如实返回「对方地址为空」
    r = run_async(W.push_to_peer(
        {"ip": "", "share": 70000, "pin": "1234", "platform": "windows"}, [it["id"]]))
    assert r == {"ok": False, "error": "对方地址为空"}, r


def test_push_to_peer_non_rules_pending_and_mixed_dropped_receipts(tmp_store, clean_rules, monkeypatch):
    clean_rules.set_rules([{"match": "cov-pend.example.com", "profile": {"down_kbps": 120}}])
    it, _ = W.upsert_user_preset("待推送场景", {"down_kbps": 100})
    monkeypatch.setattr(share, "_post_share", lambda ip, port, payload, timeout=6: {
        "ok": True, "name": "对端",
        "accepted": ["待推送场景"],
        "pending": ["纯字符串条目", {"name": "普通环境", "kind": "preset"}],
        "dropped": ["非字典dropped", {"name": "小项", "reason": "收不下"}],
    })
    r = run_async(W.push_to_peer(
        {"ip": "10.0.0.9", "share": 8900, "pin": "1234", "platform": "windows"},
        [it["id"]], [], include_rules=True))
    assert r["ok"] is True and r["accepted"] == ["待推送场景"], r
    assert r["rules"] == 0, "对方 pending 里没有 kind=rules 的项，rules 不能报已送达"
    assert "非字典dropped" in r["dropped"], r
