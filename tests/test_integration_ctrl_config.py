# -*- coding: utf-8 -*-
"""控制接口的「改配置」一族：组合 / 自定义场景 / 范围 / 监听 / 共享 / 收件箱。

为什么单独一个文件
------------------
`test_integration_ctrl.py` 已经 440 行、30 多条用例，主打「读状态 + 协议契约」。
再往里塞 25 条写配置的用例，那个文件就没人愿意读了。这里按「会改全局状态」
聚在一起，两边各自能一眼看完。

为什么这些端点以前一条没测
--------------------------
`/api/combos`、`/api/user-presets`、`/api/scope`、`/api/listen`、`/api/share/pin`
在 GUI 里都有对应按钮，所以「手工点过就算验过」—— 但脚本和 Android 端走的是
HTTP，回归里没人碰。结果是这些 handler 合计 140 行长期 0 覆盖，改坏了也发现
不了（例如删掉正在播放的组合却不复位 preset_key，界面上会一直显示一个已经不
存在的场景）。

断言口径
--------
只断言「语义」：状态码 + 返回字段 + **全局状态真的变了**。不断言具体文案，
文案改动不该让测试红。
"""
import time

import pytest

import weaknet as W

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- 只读入口

def test_root_page_says_console_is_gone(engine):
    """`/` 与 `/index.html` 都要给一句人话，不能是空白页。"""
    for path in ("/", "/index.html"):
        r = engine.api.get(path)
        assert r.status == 200, (path, r.body)
        assert "纯桌面界面" in r.body, r.body


def test_combos_and_user_presets_start_empty(engine):
    assert engine.api.get("/api/combos").body == {"items": []}
    assert engine.api.get("/api/upresets").body == {"items": []}


def test_targets_lists_processes_in_shared_shape(engine):
    """两端共用同一结构：{type, unit, items:[{id,name,desc}]}。"""
    body = engine.api.get("/api/targets").body
    assert body["type"] == "process"
    assert body["unit"]
    assert isinstance(body["items"], list)
    for row in body["items"]:
        assert set(row) == {"id", "name", "desc"}, row
        assert row["id"] and row["id"].lower() != "system"
        assert row["id"] != "<未识别>"


# ---------------------------------------------------------------- 弱网组合

def test_combo_save_then_list_then_delete(engine):
    """存 → 列表里能看见 → 删 → 列表空。"""
    r = engine.api.post("/api/combo", {
        "name": "三段", "loop": True,
        "steps": [{"key": "4g", "minutes": 0, "seconds": 5},
                  {"key": "wifi", "minutes": 1, "seconds": 0}],
    })
    assert r.status == 200, r.body
    cid = r.body["id"]
    assert r.body["steps"] == 2

    items = engine.api.get("/api/combos").body["items"]
    assert [c["id"] for c in items] == [cid]
    assert items[0]["name"] == "三段"

    assert engine.api.post("/api/combo/delete", {"id": cid}).body == {"ok": True}
    assert engine.api.get("/api/combos").body["items"] == []


def test_combo_save_overwrites_same_id(engine):
    """带 id 保存是覆盖，不是再存一支。"""
    cid = engine.api.post("/api/combo", {
        "name": "原名", "steps": [{"key": "4g", "seconds": 5}]}).body["id"]
    r = engine.api.post("/api/combo", {
        "id": cid, "name": "改名", "steps": [{"key": "wifi", "seconds": 5}]})
    assert r.body["id"] == cid
    items = engine.api.get("/api/combos").body["items"]
    assert len(items) == 1 and items[0]["name"] == "改名"


def test_combo_save_rejects_unknown_scene_reference(engine):
    """段里引用了不存在的场景：400，并指明是第几段。

    不校验的话会存下一支「看着排好了、播起来全空」的组合。
    """
    r = engine.api.post("/api/combo", {
        "name": "坏引用", "steps": [{"key": "4g", "seconds": 5},
                                    {"key": "u:nope", "seconds": 5}]})
    assert r.status == 400, r.body
    assert "第 2 段" in r.body["error"], r.body
    assert engine.api.get("/api/combos").body["items"] == []


def test_combo_save_rejects_empty_steps(engine):
    """一段都留不下时不许落库，否则库里多一支点开是空的组合。"""
    r = engine.api.post("/api/combo", {"name": "空", "steps": []})
    assert r.status == 400, r.body
    assert engine.api.get("/api/combos").body["items"] == []


def test_combo_save_rejects_non_dict_body(engine):
    r = engine.api.post("/api/combo", [1, 2, 3])
    assert r.status == 400, r.body


def test_combo_delete_unknown_id_is_false_not_error(engine):
    """删不存在的 id 是「没删到」，不是请求非法。"""
    assert engine.api.post("/api/combo/delete", {"id": "nope"}).body == {"ok": False}
    assert engine.api.post("/api/combo/delete", {}).status == 400


def test_deleting_active_combo_resets_to_direct(engine):
    """删掉正在选中的组合后，preset_key 必须复位。

    不复位的话界面会一直显示一个已经不存在的场景，参数也无限期残留 ——
    这正是这条用例要钉住的行为。
    """
    cid = engine.api.post("/api/combo", {
        "name": "当前", "steps": [{"key": "4g", "seconds": 5}]}).body["id"]
    sel = engine.api.post("/api/preset", {"key": "c:" + cid})
    assert sel.status == 200 and sel.body["kind"] == "combo", sel.body
    assert engine.status()["preset_key"] == "c:" + cid

    assert engine.api.post("/api/combo/delete", {"id": cid}).body["ok"] is True
    st = engine.status()
    assert st["preset_key"] == "direct", st["preset_key"]
    assert st["limit_on"] is False


# ---------------------------------------------------------------- 自定义场景

def test_user_preset_save_and_delete(engine):
    r = engine.api.post("/api/upreset", {
        "name": "我的场景", "profile": {"down_kbps": 512, "loss_pct": 3}})
    assert r.status == 200, r.body
    pid = r.body["id"]
    assert [x["id"] for x in r.body["items"]] == [pid]

    got = engine.api.get("/api/upresets").body["items"]
    assert got[0]["name"] == "我的场景"
    assert got[0]["profile"]["down_kbps"] == 512

    d = engine.api.post("/api/upreset/del", {"id": pid})
    assert d.body == {"ok": True, "items": []}


def test_user_preset_delete_unknown_is_false(engine):
    assert engine.api.post("/api/upreset/del", {"id": "nope"}).body["ok"] is False
    assert engine.api.post("/api/upreset/del", {}).status == 400


def test_user_preset_save_rejects_bad_body(engine):
    assert engine.api.post("/api/upreset", {"name": "没有 profile"}).status == 400
    assert engine.api.post("/api/upreset", "不是对象").status == 400


# ---------------------------------------------------------------- 场景选择

def test_preset_select_unknown_key_is_400(engine):
    assert engine.api.post("/api/preset", {"key": "不存在"}).status == 400
    assert engine.api.post("/api/preset", {"key": "c:nope"}).status == 400
    assert engine.api.post("/api/preset", {}).status == 400


def test_preset_select_without_limit_only_selects(engine):
    """没开限速时选场景只记下来，不许替用户偷偷开始限速。"""
    r = engine.api.post("/api/preset", {"key": "4g"})
    assert r.status == 200 and r.body == {"ok": True, "applied": False, "kind": "preset"}
    st = engine.status()
    assert st["preset_key"] == "4g"
    assert st["limit_on"] is False


def test_run_get_is_query_and_post_needs_real_bool(engine):
    """"false" 这种字符串不许被 bool() 当成「开」。"""
    assert engine.api.get("/api/run").body == {"ok": True, "limit_on": False}
    assert engine.api.post("/api/run", {"enable": "false"}).status == 400
    assert engine.api.post("/api/run", {"enable": True}).body["limit_on"] is True
    assert engine.api.post("/api/run", {"enable": False}).body["limit_on"] is False


# ---------------------------------------------------------------- 接管范围

def test_scope_defaults_to_all(engine):
    body = engine.api.get("/api/scope").body
    assert body["mode"] == "all"
    assert body["list"] == []


def test_scope_only_normalizes_names(engine):
    """名单要小写、去重、丢空项 —— 大小写不一致会让匹配悄悄失效。"""
    r = engine.api.post("/api/scope", {
        "mode": "only", "list": ["Chrome.exe", " chrome.exe ", "", "  ",
                                 "WeChat.exe"]})
    assert r.status == 200, r.body
    assert r.body["mode"] == "only"
    assert r.body["list"] == ["chrome.exe", "wechat.exe"]


def test_scope_unknown_mode_falls_back_to_all(engine):
    """拼错的 mode 不能变成「只接管空名单」——那等于全都不接管。"""
    r = engine.api.post("/api/scope", {"mode": "ony", "list": ["a.exe"]})
    assert r.body["mode"] == "all"


def test_scope_rejects_non_object_body(engine):
    assert engine.api.post("/api/scope", ["only"]).status == 400
    # 拒绝之后不能把已有设置改坏
    assert engine.api.get("/api/scope").body["mode"] == "all"


# ---------------------------------------------------------------- 监听地址

def test_listen_rejects_host_outside_whitelist(engine):
    """白名单只有回环与全零两个地址：别把控制/代理口暴露到任意网卡。"""
    for host in ("8.8.8.8", "192.168.1.10", "", None, "0.0.0.0 "):
        r = engine.api.post("/api/listen", {"host": host})
        assert r.status == 400, (host, r.body)


def test_listen_same_host_keeps_serving(engine):
    """切到当前地址要成功，且切完代理口仍然能用（不能把自己关掉）。"""
    r = engine.api.post("/api/listen", {"host": "127.0.0.1"})
    assert r.status == 200, r.body
    assert r.body["listen"]["host"] == "127.0.0.1"
    assert r.body["listen"]["port"] == engine.proxy_port
    assert engine.api.get("/api/status").status == 200


# ---------------------------------------------------------------- 本机名称与共享

def test_me_rename_roundtrip(engine):
    before = engine.api.get("/api/me").body
    r = engine.api.post("/api/me", {"name": "测试机"})
    assert r.status == 200
    assert r.body["name"] == "测试机"
    assert r.body["id"] == before["id"], "改名不该换 id"


def test_share_pin_set_and_reject(engine):
    ok = engine.api.post("/api/share/pin", {"pin": "1234"})
    assert ok.status == 200 and ok.body["pin"] == "1234", ok.body
    assert engine.api.get("/api/share/pin").body["pin"] == "1234"

    bad = engine.api.post("/api/share/pin", {"pin": "12"})
    assert bad.status == 400, bad.body
    assert engine.api.get("/api/share/pin").body["pin"] == "1234", "非法 PIN 不该改掉旧值"


def test_share_pin_refresh_changes_pin(engine):
    engine.api.post("/api/share/pin", {"pin": "1234"})
    r = engine.api.post("/api/share/pin", {"refresh": True})
    assert r.status == 200, r.body
    assert r.body["pin"] != "1234"
    assert len(r.body["pin"]) == 4 and r.body["pin"].isdigit()


def test_share_allow_legacy_toggle(engine):
    on = engine.api.post("/api/share/pin", {"allow_legacy": True})
    assert on.status == 200 and on.body["allow_legacy"] is True
    off = engine.api.post("/api/share/pin", {"allow_legacy": False})
    assert off.body["allow_legacy"] is False


def test_push_rejects_bad_peer_and_accepts_ip_port_string(engine):
    assert engine.api.post("/api/push", {"peer": "", "ids": []}).status == 400
    assert engine.api.post("/api/push", {"peer": {"name": "无 ip"}}).status == 400
    # "ip:port" 是兼容写法；端口 1 上没人监听，应当是「推失败」而不是 400
    r = engine.api.post("/api/push", {"peer": "127.0.0.1:1", "ids": []})
    assert r.status == 200, r.body
    assert r.body.get("ok") is False, r.body


# ---------------------------------------------------------------- 收件箱

def test_inbox_rows_carry_kind_specific_payload(engine):
    now = time.time()
    W.G.inbox.clear()
    W.G.inbox["a"] = {"id": "a", "from": "10.0.0.2", "name": "组合来了",
                      "at": now - 5, "kind": "combo", "combo": {"steps": []}}
    W.G.inbox["b"] = {"id": "b", "from": "10.0.0.3", "name": "场景来了",
                      "at": now, "kind": "preset", "profile": {"down_kbps": 1}}
    W.G.inbox["c"] = {"id": "c", "from": "10.0.0.4", "name": "旧条子", "at": now}

    items = engine.api.get("/api/inbox").body["items"]
    assert [x["id"] for x in items] == ["a", "b", "c"], "按到达时间升序"
    by_id = {x["id"]: x for x in items}
    assert by_id["a"]["combo"] == {"steps": []} and "profile" not in by_id["a"]
    assert by_id["b"]["profile"] == {"down_kbps": 1} and "combo" not in by_id["b"]
    # 没有 kind 的老条子按场景处理，别让前端拿到 undefined
    assert by_id["c"]["kind"] == "preset" and by_id["c"]["profile"] == {}
    assert by_id["a"]["ago"] >= 5


def test_inbox_resolve_unknown_and_bad_action(engine):
    r = engine.api.post("/api/inbox/resolve", {"id": "nope", "action": "keep"})
    assert r.status == 200 and r.body["ok"] is False, r.body

    W.G.inbox.clear()
    W.G.inbox["x"] = {"id": "x", "from": "10.0.0.2", "name": "n",
                      "at": time.time(), "kind": "preset",
                      "profile": {"down_kbps": 1}}
    bad = engine.api.post("/api/inbox/resolve", {"id": "x", "action": "拼错了"})
    assert bad.body["ok"] is False and "未知操作" in bad.body["error"], bad.body
    # 未知动作不能把条子吃掉
    assert "x" in W.G.inbox
