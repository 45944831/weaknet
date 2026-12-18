# -*- coding: utf-8 -*-
"""L5 控制路由服务：_route 路由表与 30 个 _h_* 处理函数、handle_ctrl。

从 weaknet.py 拆出。依赖全部是已下沉底座：wn_state(G)/wn_scope(事件环)/
wn_preset(组合)/wn_identity(身份)/wn_share(共享)/wn_snapshot(状态快照)/
wn_ctrl(运行时控制)/wn_session(会话)/wn_ctrl_http(HTTP 编解码)/
wn_sysproxy(系统代理)/wn_netutil(网络工具)/wn_proc(进程反查)。
**不 import weaknet**。

打桩：`ctrl_host_ok` 调用点在 handle_ctrl（本模块内），测试必须
`setattr(wn_ctrl_api, "ctrl_host_ok", ...)`。打门面只改副本。
"""
import json
import os
import time

import wn_state as S
import wn_preset as P
import wn_identity as ID
import wn_share as SH
import wn_snapshot as SN
import wn_ctrl as CT
import wn_sysproxy as SY
import wn_netutil as NU
import wn_proc as PR
import wn_rules as RULES
import wn_tun as TUN
import wn_ctrl_http as CH
from wn_base import IS_WIN
from wn_conf import (PARAM_SPECS, PIN_LEN, PRESETS,
                     SHARE_PORT, SHARE_VER, SPEC_HASH)
from wn_scope import log_event, set_scope
from wn_spec import default_profile

G = S.G

def ctrl_host_ok(headers):
    """Facade override point; codec checks the actual host representation."""
    return not headers.get("origin") and CH._ctrl_host_is_loopback(headers.get("host"))


def _body_obj(body):
    """请求体解析成 dict；非 JSON / 非对象一律当空对象。

    `json.loads("[]")` 与 `"null"` 都是合法 JSON，但结果没有 `.get()`：
    在 try 之外直接调会抛 AttributeError，未捕获就把连接打成崩断。
    """
    try:
        d = json.loads(body)
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


# ---- 控制接口路由表 ------------------------------------------------------
#
# 原先 handle_ctrl 是一条 300 多行的 if/elif：新增端点得在中间找位置，方法不对时
# 又只会落到末尾的 404，读起来很难确认「这个路径到底支持哪些方法」。现在按
# 「(方法, 路径) → 处理函数」建表：method 用 "*" 表示不限方法（与原 if/elif 的
# 判定顺序等价）；同一路径 GET/POST 语义不同时分别注册；未注册的 /api/* 一律回
# JSON 404，与旧行为一致。
_CTRL_ROUTES = {}


def _route(path, method="*"):
    def _reg(fn):
        _CTRL_ROUTES[(method, path)] = fn
        return fn
    return _reg


@_route("/")
@_route("/index.html")
async def _h_root(writer, method, body):
    # 网页控制台已下线（只保留 GUI）。留一句说明，免得浏览器打开是空白页、看不出原因
    CH.send_response(writer, 200, "text/plain; charset=utf-8",
                  ("WeakNet 控制台已改为纯桌面界面，网页端不再提供。\n"
                   "请运行 WeakNet.exe 使用图形界面；\n"
                   "本机 HTTP 控制接口仍可用，见 /api/status。\n").encode("utf-8"))


@_route("/api/status")
async def _h_status(writer, method, body):
    CH._json_ok(writer, SN.status_payload())


@_route("/api/share/status")
async def _h_share_status(writer, method, body):
    # 共享只读状态：与 Android 同名同构；POST /api/share 只在共享端口表示「提交推送」
    if method == "POST":
        CH.send_response(writer, 405, CH.JSON_CT,
                      b'{"error":"method not allowed, use POST /api/push"}',
                      extra="Allow: GET\r\n")
    else:
        CH._json_ok(writer, SN._share_status_payload())


@_route("/api/presets")
async def _h_presets(writer, method, body):
    data = [{"key": k, "name": v[0], "cat": v[1]} for k, v in PRESETS.items()]
    CH._json_ok(writer, data)


@_route("/api/params")
async def _h_params(writer, method, body):
    # 参数规格：两端由同一份 spec.json 生成，脚本/CI 用它做深度比对
    CH._json_ok(writer, {"spec_hash": SPEC_HASH, "items": PARAM_SPECS})


@_route("/api/rules")
async def _h_rules(writer, method, body):
    """按目标主机/端口的差异化参数（opt-in，默认空规则=零行为变化）。

    POST {"rules":[...]} 整批替换；任一条非法则整批拒绝，避免半套规则生效。
    Android 端当前没有这条路由：跨端对拍时需显式跳过，不能当成双端同构能力。
    """
    if method == "POST":
        data = CH._parse_json(body)
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            CH._json_err(writer, 400, "bad request")
            return
        try:
            rules = RULES.set_rules(data["rules"])
        except ValueError as e:
            CH._json_err(writer, 400, str(e))
            return
        log_event("config", "按域名规则已更新（%d 条）" % len(rules))
        CH._json_ok(writer, {"ok": True, "rules": rules})
    else:
        CH._json_ok(writer, {"rules": RULES.get_rules()})


@_route("/api/tun")
async def _h_tun(writer, method, body):
    """Windows 整机接管（TUN / WinDivert）：GET 查状态，POST {enable:bool} 开关。

    需要管理员权限与 WinDivert 驱动；不可用时回 200 + ok=false 与可执行原因，
    代理模式不受影响。Android 端对应能力是 /api/vpn，两端路径不共用。
    """
    if method == "POST":
        data = CH._parse_json(body)
        enable = data.get("enable") if isinstance(data, dict) else None
        if not isinstance(enable, bool):
            CH._json_err(writer, 400, "bad request")
            return
        res = TUN.enable() if enable else TUN.disable()
        CH._json_ok(writer, res)
    else:
        CH._json_ok(writer, TUN.status())


@_route("/api/upresets")
async def _h_upresets(writer, method, body):
    # 自定义栏：用户命名保存的参数。老版本客户端没有这个接口也照常工作
    CH._json_ok(writer, {"items": P._items_payload(P.get_user_presets())})


@_route("/api/combos")
async def _h_combos(writer, method, body):
    # 弱网组合列表（每支带 steps 与一行摘要）。字段与 Android 端同名，
    # 同一套脚本在两端都能跑，不用为平台各写一份
    CH._json_ok(writer, {"items": P._combos_payload()})


@_route("/api/combo", "POST")
async def _h_combo_save(writer, method, body):
    # 新增或覆盖一支组合：{id?, name, loop, steps:[{key,minutes,seconds}]}
    data = CH._parse_json(body)
    if not isinstance(data, dict):
        CH._json_err(writer, 400, "bad request")
        return
    raw_steps = data.get("steps") if isinstance(data.get("steps"), list) else []
    steps = []
    for s in raw_steps:
        if not isinstance(s, dict):
            continue
        steps.append({"key": str(s.get("key") or ""),
                      "minutes": max(0, P._safe_int(s.get("minutes", 0), 0)),
                      "seconds": max(0, P._safe_int(s.get("seconds", 0), 0))})
    # 保存前校验引用：存下一支「每段都指向已删除场景」的组合，播的时候只会空转
    missing = P.combo_missing_refs(steps)
    if missing:
        CH._json_err(writer, 400, "第 %s 段引用的场景不存在，请先在编辑器里改掉"
                  % "、".join(str(i) for i in missing))
        return
    combo, _all = P.upsert_combo(data.get("name") or "", steps,
                               loop=bool(data.get("loop")),
                               cid=data.get("id"),
                               trigger=data.get("trigger"))
    if combo is None:
        # 一段都留不下：不当成保存成功，否则调用方会以为库里多了一支空组合
        CH.send_response(writer, 400, CH.JSON_CT, json.dumps(
            {"error": "没有一段能用的场景"}, ensure_ascii=False).encode())
        return
    log_event("config", "保存弱网组合：" + combo["name"])
    CH._json_ok(writer, {"ok": True, "id": combo["id"], "name": combo["name"],
                      "steps": len(combo["steps"])})


@_route("/api/combo/delete", "POST")
async def _h_combo_delete(writer, method, body):
    try:
        cid = json.loads(body).get("id")
    except Exception:
        cid = None
    if not cid:
        CH._json_err(writer, 400, "bad request")
        return
    combo = P.find_combo(cid)
    # 删的这支是不是「当前这支」：正在播放（combo_id）或被选中（preset_key）
    # 都要在删除后复位，否则 preset_key 悬挂指向已删除的组合、弱网参数无限期残留。
    active = (str(G.combo_id) == str(cid)
              or G.preset_key == P.COMBO_KEY_PREFIX + str(cid))
    ok = bool(combo) and P.delete_combo(cid)[0]
    if ok:
        if active:
            # 与界面删除同一条路径：停播放 + 回直连（CT.set_profile 会同时把
            # preset_key 置 direct、limit_on 置 False）
            await CT.stop_combo()
            await CT.set_profile(default_profile(), "direct")
            log_event("config", "删除组合后切回直连")
        log_event("config", "删除弱网组合：" + combo["name"])
    CH._json_ok(writer, {"ok": ok})


@_route("/api/upreset", "POST")
async def _h_upreset_save(writer, method, body):
    # 保存（带 id 则覆盖更新那一条，否则新建）
    try:
        data = json.loads(body)
        prof = data.get("profile")
    except Exception:
        data, prof = None, None
    if not isinstance(data, dict) or not isinstance(prof, dict):
        CH._json_err(writer, 400, "bad request")
        return
    item, _items = P.upsert_user_preset(data.get("name"), prof, data.get("id"))
    log_event("config", "保存自定义场景：" + item["name"])
    CH._json_ok(writer, {"ok": True, "id": item["id"], "name": item["name"],
                      "items": P._items_payload(P.get_user_presets())})


@_route("/api/upreset/del", "POST")
async def _h_upreset_del(writer, method, body):
    try:
        pid = json.loads(body).get("id")
    except Exception:
        pid = None
    if not pid:
        CH._json_err(writer, 400, "bad request")
        return
    ok, left = P.delete_user_preset(pid)
    if ok:
        log_event("config", "删除自定义场景")
    CH._json_ok(writer, {"ok": ok, "items": P._items_payload(left)})


@_route("/api/preset", "POST")
async def _h_preset_select(writer, method, body):
    key = None
    try:
        key = json.loads(body).get("key")
    except Exception:
        key = None
    if str(key or "").startswith(P.COMBO_KEY_PREFIX):
        # "c:<id>" = 弱网组合：与 GUI 点组合按钮走同一条路
        # （已开限速就立刻按序播放，没开只选中，不替用户偷偷开始限速）
        cid = str(key)[len(P.COMBO_KEY_PREFIX):]
        if P.find_combo(cid) is None:
            CH._json_err(writer, 400, "bad request")
            return
        try:
            applied = await CT.select_combo(cid)
        except ValueError as e:
            # 组合还在但场景全没了：如实报错，别回一个 applied=false 让人以为只是没开限速
            CH._json_err(writer, 400, str(e))
            return
        CH._json_ok(writer, {"ok": True, "applied": bool(applied),
                          "kind": "combo"})
        return
    try:
        prof = P.build_preset_profile(key)
    except Exception:
        prof = None
    if prof is None:
        CH._json_err(writer, 400, "bad request")
    else:
        # 与 GUI 同一条规矩：切场景只是选中，没开启限速时不施加。
        # CT.select_scene 的返回值就是「是否真正生效」，据此区分文案，
        # 别让「选择场景：」被 report_gen 当成已落地场景。
        applied = await CT.select_scene(prof, key)
        log_event("config", ("切换场景：" if applied else "选择场景：") + prof["name"])
        # 与 combo 分支同形——ok 表示「点选中这个操作成功」，applied 才表示
        # 「真的落到引擎参数上」。没开限速时 applied=false 仍是 200。
        CH._json_ok(writer, {"ok": True, "applied": bool(applied),
                          "kind": "preset"})


@_route("/api/profile", "POST")
async def _h_profile(writer, method, body):
    data = CH._parse_json(body)
    if not isinstance(data, dict):
        CH._json_err(writer, 400, "bad request")
        return
    # 与「保存/应用用户预设」走同一套收敛逻辑（P._norm_user_profile）：
    # 排除布尔、按 spec 的 params.max 夹上限、忽略未知键。
    #
    # 早期这里自己写了一份 `max(0, v)`，与 P._norm_user_profile 不一致，后果：
    #   {"down_kbps": true}  → True 落库（isinstance(True, int) 为真），
    #                          /api/status 返回 "down_kbps": true，前端与令牌桶都读不懂；
    #   {"down_kbps": 1e18}  → 原样落库，而 Android 侧同一请求会被夹到 spec 上限，
    #                          两端对同一份配置给出不同状态 —— 违反「双端同构」。
    # 自定义参数是**唯一直接接收外部任意 JSON 的入口**，恰恰最该用最强的校验。
    prof = P._norm_user_profile("自定义", data)
    await CT.set_profile(prof, "custom")
    log_event("config", "应用自定义参数")
    CH.send_response(writer, 200, CH.JSON_CT, b'{"ok":true}')


@_route("/api/run")
async def _h_run(writer, method, body):
    # 限速总开关。GET 视为查询，POST {enable:true/false} 为切换。
    if method == "POST" and body:
        try:
            enable_raw = json.loads(body).get("enable")
        except Exception:
            enable_raw = None
        # 只认真正的布尔值：字符串 "false"、数字 1 等一律视为非法，
        # 否则 bool("false") == True 会把「停止」误执行为「开启限速」
        enable = enable_raw if isinstance(enable_raw, bool) else None
        if enable is None:
            CH._json_err(writer, 400, "bad request")
        else:
            await CT.set_limit(enable)
            log_event("config", ("开启限速：" + G.profile["name"]) if enable
                      else "停止限速（恢复直连，场景保留：" + G.preset_key + "）")
            CH.send_response(writer, 200, CH.JSON_CT,
                          ('{"ok":true,"limit_on":%s}' % ("true" if G.limit_on else "false")).encode())
    else:
        CH.send_response(writer, 200, CH.JSON_CT,
                      ('{"ok":true,"limit_on":%s}' % ("true" if G.limit_on else "false")).encode())


@_route("/api/stop")
async def _h_stop(writer, method, body):
    # 不限方法：页面若以 GET 发出也要能停（历史上前端漏带 body 导致 GET 404、按钮点了没反应）
    await CT.set_limit(False)
    log_event("config", "停止限速，恢复直连")
    CH.send_response(writer, 200, CH.JSON_CT, b'{"ok":true}')


@_route("/api/sysproxy", "POST")
async def _h_sysproxy(writer, method, body):
    data = CH._parse_json(body)
    # 只认真布尔：bool("false") == True 会把「关闭」误执行成「接管」；
    # 缺字段/类型不对一律 400，不再静默当作 False 去关别人的系统代理。
    enable = data.get("enable") if isinstance(data, dict) else None
    if not isinstance(enable, bool):
        CH._json_err(writer, 400, "bad request")
        return
    ok = SY.set_sysproxy(enable)
    if ok:
        log_event("config", "一键" + ("接管本机流量（系统代理已开启）" if enable else "解除接管（系统代理已关闭）"))
    else:
        # 失败也照样记「已开启」的话，日志和现实对不上，排查时会被带偏
        log_event("error", ("开启" if enable else "解除") + "系统代理接管失败（注册表写入被拒或被策略锁定）")
    CH.send_response(writer, 200, CH.JSON_CT,
                  ('{"ok":%s}' % ("true" if ok else "false")).encode())


@_route("/api/scope")
async def _h_scope(writer, method, body):
    # 不限方法：GET 取当前设置，POST 更新
    if method == "POST" and body:
        try:
            data = json.loads(body)
            mode, lst = set_scope(data.get("mode"), data.get("list"))
            if mode == "all":
                log_event("config", "接管范围：全部程序")
            elif mode == "only":
                log_event("config", "接管范围：仅 " + (", ".join(lst) or "（空名单=不接管任何程序）"))
            else:
                log_event("config", "接管范围：排除 " + (", ".join(lst) or "（空名单=全部接管）"))
        except Exception:
            CH._json_err(writer, 400, "bad request")
            return
    CH._json_ok(writer, {
        "mode": G.scope_mode, "list": G.scope_list,
        "supported": IS_WIN,
    })


@_route("/api/targets")
async def _h_targets(writer, method, body):
    # 可接管的目标。Windows 是进程名，Android 是包名 —— 用同一结构便于两端共用控制台。
    names = set(PR.list_procs()) | set(G.scope_seen.keys()) | set(G.scope_list)
    names = {n for n in names if n and n.lower() != "system"
             and n != "<未识别>"}
    CH._json_ok(writer, {
        "type": "process",
        "unit": "程序（exe）",
        "items": [{"id": n, "name": n, "desc": ""} for n in sorted(names)],
    })


# 控制口只允许在这两个地址之间切换监听：127.0.0.1（默认，只有本机能连）与
# 0.0.0.0（手机 Wi-Fi 直连场景，用户在界面上明确点过才切）。
# 拆成常量是为了让「白名单就这两项」一眼可见。
# 这里用不带 ID 的 nosec：B104 只认字符串字面量，写 `nosec B104` 的话 bandit
# 会对同一条语句里的 127.0.0.1 报一句 "nosec but no failed test" 的噪音。
_LISTEN_HOSTS = (
    "127.0.0.1",
    "0.0.0.0",   # nosec
)


@_route("/api/listen", "POST")
async def _h_listen(writer, method, body):
    try:
        req = json.loads(body)
        if not isinstance(req, dict):
            req = {}
    except Exception:
        req = {}
    host = req.get("host")
    if host not in _LISTEN_HOSTS:
        CH._json_err(writer, 400, "bad host")
    else:
        await CT.restart_proxy(host)
        log_event("config", f"代理监听切换为 {host}:{G.proxy_port}")
        out = {"ok": True,
               "listen": {"host": G.proxy_host, "port": G.proxy_port}}
        CH._json_ok(writer, out)


# ---- 平台专属能力：Android 有 VPN / 悬浮窗，桌面端没有 ----
# 回 501 而不是 404，脚本才能区分「路径写错」与「该平台没这个能力」
@_route("/api/vpn")
@_route("/api/float")
@_route("/api/float/show")
async def _h_platform_unsupported(writer, method, body):
    CH.send_response(writer, 501, CH.JSON_CT,
                  b'{"error":"not supported on this platform"}')


# ---- 环境共享：用户名 / 局域网 peer / 推送 / 收件箱 ----

@_route("/api/me")
async def _h_me(writer, method, body):
    if method == "POST":
        try:
            nm = json.loads(body).get("name")
        except Exception:
            nm = None
        if nm is not None:
            ID.set_user_name(nm)
            log_event("share", "本机名称改为：" + G.user_name)
    CH._json_ok(writer, {
        "name": G.user_name, "id": G.self_id, "share": G.share_port,
        "discover": G.discover_listen, "lan_ip": G.lan_ip,
        "platform": "windows" if IS_WIN else os.name,
        "share_ver": SHARE_VER, "pin_len": PIN_LEN,
        "allow_legacy": G.allow_legacy,
    })


@_route("/api/share/pin")
async def _h_share_pin(writer, method, body):
    # 与 Android CtrlServer 同名同语义：GET 看状态，POST 改 PIN / 兼容开关
    if method == "POST":
        try:
            d = json.loads(body)
        except Exception:
            d = {}
        if not isinstance(d, dict):
            d = {}
        if "allow_legacy" in d:
            res = ID.set_allow_legacy(d.get("allow_legacy"))
        else:
            res = ID.set_share_pin(d.get("pin"), bool(d.get("refresh")))
        CH.send_response(writer, 200 if res.get("ok") else 400, CH.JSON_CT,
                      json.dumps(res, ensure_ascii=False).encode())
    else:
        CH._json_ok(writer, {
            "ok": True, "pin": G.share_pin, "len": PIN_LEN,
            "allow_legacy": G.allow_legacy, "ver": SHARE_VER,
        })


@_route("/api/peers")
async def _h_peers(writer, method, body):
    CH._json_ok(writer, {
        "items": SN._share_peer_rows(),
        "self": {"name": G.user_name, "id": G.self_id,
                 "share": G.share_port, "lan_ip": G.lan_ip},
        "discover": G.discover_listen,
    })


@_route("/api/push", "POST")
async def _h_push(writer, method, body):
    d = _body_obj(body)
    ids = d.get("ids")
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, list):
        ids = []
    cids = d.get("combo_ids")
    if isinstance(cids, str):
        cids = [cids]
    if not isinstance(cids, list):
        cids = []
    peer = d.get("peer")
    if isinstance(peer, str) and ":" in peer:      # 兼容 "ip:port" 写法
        ip, _, pstr = peer.partition(":")
        peer = {"ip": ip, "share": P._safe_int(pstr, SHARE_PORT), "name": ip}
    if not isinstance(peer, dict) or not peer.get("ip"):
        CH._json_err(writer, 400, "bad peer")
    else:
        res = await SH.push_to_peer(peer, ids, cids)
        CH._json_ok(writer, res)


@_route("/api/inbox")
async def _h_inbox(writer, method, body):
    items = []
    for it in sorted(G.inbox.values(), key=lambda x: x["at"]):
        row = {"id": it["id"], "from": it["from"], "name": it["name"],
               "kind": it.get("kind") or "preset",
               "ago": int(time.time() - it["at"])}
        if row["kind"] == "combo":
            row["combo"] = it.get("combo") or {}
        else:
            row["profile"] = it.get("profile") or {}
        items.append(row)
    CH._json_ok(writer, {"items": items})


@_route("/api/inbox/resolve", "POST")
async def _h_inbox_resolve(writer, method, body):
    d = _body_obj(body)
    res = SH.resolve_inbox(str(d.get("id") or ""), str(d.get("action") or ""),
                        d.get("name"))
    CH._json_ok(writer, res)


async def handle_ctrl(reader, writer):
    NU._tcp_nodelay(writer)               # 控制接口是小包高频路径，见 NU._tcp_nodelay 注释
    try:
        try:
            method, path, headers, body = await CH.read_http_request(
                reader, CH.MAX_BODY_CTRL, header_timeout=10.0)
        except CH.HttpError as e:
            CH.send_response(writer, e.code, CH.JSON_CT, json.dumps(
                {"error": e.msg}, ensure_ascii=False).encode())
            return

        if not ctrl_host_ok(headers):
            # Host/Origin 是攻击者可控的，绝不把原值写进日志或事件环
            # （两者会被 GUI 展示并随报告导出）。只留固定原因 + 脱敏摘要。
            host = headers.get("host") or ""
            origin = headers.get("origin") or ""
            loopback = CH._ctrl_host_is_loopback(host)
            if origin:
                reason = "带 Origin"
            elif not host.strip():
                reason = "缺少 Host"
            elif not loopback:
                reason = "Host 非回环"
            else:
                reason = "校验未通过"
            log_event("share", "控制接口拒绝（%s，回环=%s，host_len=%d，origin_len=%d）"
                      % (reason, "是" if loopback else "否", len(host), len(origin)))
            CH.send_response(writer, 403, CH.JSON_CT, b'{"error":"forbidden"}')
            return

        # 控制接口只接受 GET / POST。以前完全不看方法，DELETE /api/status 也会返回 200，
        # 脚本里写错方法时会静默「成功」，很难发现。
        if method not in ("GET", "POST") and path.startswith("/api/"):
            CH.send_response(writer, 405, CH.JSON_CT,
                          b'{"error":"method not allowed"}',
                          extra="Allow: GET, POST\r\n")
            return

        # 浏览器发起的 GET 写操作一律拒绝（见 _GET_WRITE_PATHS 的说明）。
        # 放在 Host/Origin 校验之后、分发之前：拒绝时记一条不含原值的日志。
        if CH._browser_get_write_blocked(method, path, headers):
            log_event("share", "控制接口拒绝：浏览器发起的 GET 写操作（%s）" % path)
            CH.send_response(writer, 403, CH.JSON_CT, b'{"error":"forbidden"}')
            return

        handler = _CTRL_ROUTES.get((method, path)) or _CTRL_ROUTES.get(("*", path))
        if handler is not None:
            await handler(writer, method, body)
        elif path.startswith("/api/"):
            # 未实现的 API 也回 JSON：脚本按 Content-Type 解析时不会拿到一段
            # 纯文本而崩在「不是 dict」上（Android 端同形）
            CH.send_response(writer, 404, CH.JSON_CT, b'{"error":"not found"}')
        else:
            CH.send_response(writer, 404, "text/plain; charset=utf-8", b"not found")
        await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------
