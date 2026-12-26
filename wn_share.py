# -*- coding: utf-8 -*-
"""L4 局域网共享与发现：UDP 广播、收件箱、推送给对端、handle_share。

从 weaknet.py 拆出。依赖已下沉底座：wn_state(G)/wn_scope(事件环)/
wn_preset(组合)/wn_identity(身份)/wn_ctrl_http(HTTP 编解码)/
wn_conf(规格常量)/wn_ports(端口)。**不 import weaknet**。

打桩：`_bind_discover` / `_broadcast_presence` / `discovery_loop` /
`receive_share` / `_post_share` 的调用点全在本模块内，必须
`setattr(wn_share, sym, ...)`；打门面只改副本 —— LOAD_GLOBAL 语义。
`start_sharing` 的调用点在门面 serve()，门面保留包装转发到这里。
"""
import asyncio
import functools
import ipaddress
import json
import os
import socket
import subprocess
import time
import urllib.request

import wn_state as S
import wn_preset as P
import wn_identity as ID
import wn_ctrl_http as CH
import wn_ports as WP
from wn_base import IS_WIN
from wn_netutil import _tcp_nodelay
import wn_netutil as NU
import wn_conf as CF
from wn_conf import MAX_SHARED_STEPS, SHARE_PORT, SHARE_VER
from wn_scope import log_event
from wn_spec import limit_item_name

G = S.G
clean_name = ID.clean_name
normalize_pin = ID.normalize_pin
share_auth_error = ID.share_auth_error
share_proto_ver = ID.share_proto_ver
HttpError = CH.HttpError
JSON_CT = CH.JSON_CT
MAX_BODY_SHARE = CH.MAX_BODY_SHARE
read_http_request = CH.read_http_request
send_response = CH.send_response

# 发现端口常量（原在门面 Web 控制台区，随块下沉保持自包含）
DISCOVER_PORT = 18899
DISCOVER_SPAN = 8
DISCOVER_TAG = "weaknet-discover-v1"
PEER_TTL = 12.0
_NETMASK_CACHE = {}

class _DiscoverProtocol(asyncio.DatagramProtocol):
    """收到别人的广播就登记一下；自己的广播不算（靠 id 区分）"""

    def datagram_received(self, data, addr):
        try:
            msg = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if not isinstance(msg, dict) or msg.get("tag") != DISCOVER_TAG:
            return
        pid = str(msg.get("id") or "")
        if not pid or pid == G.self_id:
            return
        try:
            ver = int(msg.get("ver") or 1)
        except Exception:
            ver = 1
        try:
            share_port = int(msg.get("share") or SHARE_PORT)
        except Exception:
            share_port = SHARE_PORT
        if not (0 < share_port < 65536):
            share_port = SHARE_PORT
        G.peers[pid] = {
            "id": pid,
            "name": clean_name(msg.get("name"), "匿名"),
            "ip": addr[0],
            "platform": str(msg.get("platform") or "")[:16],
            "share": share_port,
            "ver": ver,
            "pin": normalize_pin(msg.get("pin")),
            "at": time.time(),
            # TTL 判定用单调钟（见 _reap_peers）：墙上时间会被校时改掉
            "seen": time.monotonic(),
        }

    def error_received(self, exc):
        pass


def _bind_discover():
    """在 DISCOVER_PORT 起的一段端口里挑一个能 bind 的，返回 (socket, port)。

    为什么不是一个固定端口：UDP 端口只能被一个进程占用，同机跑多个实例
    （调试时常见，用户也可能开着两个窗口）时只有第一个绑得上，其余实例
    收不到任何广播 —— 表现为「单向发现」：A 看得到 B，B 看不到 A。
    各占一个端口 + 广播时整段都发一份，两边就都能收到。
    """
    for i in range(DISCOVER_SPAN):
        p = DISCOVER_PORT + i
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            # 发现广播要收全网段：这是局域网发现功能本身，不是误开
            s.bind(("0.0.0.0", p))   # nosec B104
            return s, p
        except OSError:
            try:
                s.close()
            except Exception:
                pass
    return None, 0


def _subnet_broadcast(ip, netmask):
    """按真实子网掩码算 IPv4 定向广播；非法、回环或 /31、/32（无子网广播）返回 None。"""
    try:
        addr = ipaddress.IPv4Address(str(ip or "").strip())
        net = ipaddress.IPv4Network("%s/%s" % (addr, netmask), strict=False)
    except ValueError:
        return None
    if addr.is_loopback or net.prefixlen > 30:
        return None
    bcast = str(net.broadcast_address)
    if bcast == str(addr) or bcast == "255.255.255.255":
        return None
    return bcast


def _is_netmask(s):
    try:
        net = ipaddress.IPv4Network("0.0.0.0/%s" % s)
        return 0 < net.prefixlen <= 32
    except ValueError:
        return False


def _parse_ipconfig_netmask(text, ip):
    """从 ipconfig 文本里找指定 IPv4 所属网卡的子网掩码（中英标签通用，认连续掩码位）。"""
    if not text or not ip:
        return None
    target = str(ip).strip()
    lines = str(text).replace("：", ":").splitlines()
    for idx, line in enumerate(lines):
        if ":" not in line:
            continue
        label, val = line.split(":", 1)
        if any(k in label for k in ("Gateway", "网关", "DNS")):
            continue
        if val.split("(", 1)[0].strip() != target:
            continue
        for nxt in lines[idx + 1: idx + 5]:
            nline = nxt.replace("：", ":")
            if ":" not in nline:
                if nline.strip() and not nline[:1].isspace():
                    break
                continue
            _lab, raw_val = nline.split(":", 1)
            fields = raw_val.strip().split()
            cand = fields[0] if fields else ""
            if _is_netmask(cand) and cand != target:
                return cand
            v2 = raw_val.strip().split("(", 1)[0].strip()
            try:
                ipaddress.IPv4Address(v2)
                break          # 撞到下一个 IPv4 地址行（下块网卡/网关）就停，不串行
            except ValueError:
                pass
    return None


def _lan_netmask(ip):
    """查本机该 IPv4 网卡的子网掩码（按 IP 缓存，最多缓存失败一次避免每 3s 起进程）。"""
    ip = str(ip or "").strip()
    if not ip or ip.startswith("127."):
        return None
    if ip in _NETMASK_CACHE:
        return _NETMASK_CACHE[ip]
    mask = None
    try:
        if IS_WIN:
            exe = os.path.join(os.environ.get("SystemRoot") or "C:\\Windows",
                               "System32", "ipconfig.exe")
            if os.path.isfile(exe):
                out = subprocess.run([exe], capture_output=True, timeout=3)
                text = (out.stdout or b"").decode("mbcs", "replace")
                mask = _parse_ipconfig_netmask(text, ip)
    except Exception:
        mask = None
    if len(_NETMASK_CACHE) >= 16:
        _NETMASK_CACHE.clear()
    _NETMASK_CACHE[ip] = mask
    return mask


def _broadcast_presence():
    """向本网段喊一声：255.255.255.255 与按真实掩码算出的定向广播地址都发，
    后者能绕开部分路由器/虚拟网卡对全广播地址的过滤；端口整段逐个发。"""
    payload = json.dumps({
        "tag": DISCOVER_TAG, "id": G.self_id, "name": G.user_name,
        "platform": "windows" if IS_WIN else os.name,
        "share": G.share_port or SHARE_PORT, "ver": SHARE_VER,
        "pin": G.share_pin,
    }, ensure_ascii=False).encode("utf-8")
    addrs = ["255.255.255.255"]
    try:
        ip = G.lan_ip
        if ip and ip != "127.0.0.1":
            bcast = _subnet_broadcast(ip, _lan_netmask(ip) or "255.255.255.0")
            if bcast and bcast not in addrs:
                addrs.append(bcast)
    except Exception as e:
        log_event("share", "计算子网定向广播地址失败（仅发全局广播）：%s" % str(e)[:60])
    for a in addrs:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.settimeout(0.5)
            for i in range(DISCOVER_SPAN):
                s.sendto(payload, (a, DISCOVER_PORT + i))
            s.close()
        except Exception:
            pass


async def discovery_loop():
    """广播 + 收听，并剔除已下线的 peer"""
    sock, port = _bind_discover()
    if sock is None:
        # 整段都被占了：不收听，但仍能向外广播让别人发现自己
        G.discover_listen = False
        log_event("share", "局域网发现未能监听（UDP %d-%d 均被占用）"
                  % (DISCOVER_PORT, DISCOVER_PORT + DISCOVER_SPAN - 1))
    else:
        try:
            # 传 sock= 时不能再带 allow_broadcast 之类的 socket 修饰参数
            #（Python 3.13 起会直接抛 "socket modifier keyword arguments..."），
            # 广播开关在 _bind_discover 里已经用 setsockopt 设好了
            await asyncio.get_running_loop().create_datagram_endpoint(
                _DiscoverProtocol, sock=sock)
            G.discover_listen = True
            log_event("share", "局域网发现已开启（UDP %d）" % port)
        except Exception as e:
            try:
                sock.close()
            except Exception:
                pass
            G.discover_listen = False
            log_event("share", "局域网发现未能监听（%s）" % str(e)[:40])
    bc = 0
    while True:
        try:
            _broadcast_presence()
            bc += 1
            if bc == 1:
                log_event("share", "已向局域网广播本机名称：" + G.user_name)
        except Exception as e:
            log_event("share", "广播失败：" + str(e)[:60])
        _reap_peers()
        await asyncio.sleep(3)


def _reap_peers():
    """剔除已下线的 peer。

    用**单调钟**判超时，不用 `at`（墙上时间）：系统校时 / 手动改表把时钟
    回拨之后，`now - at` 会变成负数，已下线的设备就永远留在「局域网里的
    设备」列表里，点它推送只会连到一个已经关掉的端口。`at` 仍保留墙上时间，
    供界面显示「x 秒前发现」。

    没有 `seen` 的条目（老代码留下的、或手工塞进去的）当作「刚发现」：
    宁可多留一条等它下次广播，也不要把一台正在线的设备误删掉 —— 删错了
    用户点不到它，多留一条最多是列表里多一行。
    """
    mono = time.monotonic()
    for pid in [k for k, v in list(G.peers.items())
                if mono - v.get("seen", mono) > PEER_TTL]:
        G.peers.pop(pid, None)


COMBO_SHARE_MARK = "🔀 "          # 推文 / 日志里标出「这是个组合」的前缀


def _shared_combo_trigger(raw, name):
    """共享载荷里的闭环规则：只让 spec 合法的规则跟着组合走。

    空字典是显式的「没有规则」，用来覆盖本地旧规则；None 只表示老入口没提这件事，
    由 upsert_combo 自行保留。字段不合法时记事件，不静默把死规则送给对端。
    """
    if raw is None:
        return {}
    t = P.norm_combo_trigger(raw)
    if t is None:
        log_event("share", "组合「%s」的闭环规则不合法，共享时已忽略" % name)
        return {}
    return t


def _inbox_put(rec):
    """收件箱入队并返回 id；满了返回 None（调用方必须给推送方回执）。"""
    if len(G.inbox) >= CF.MAX_INBOX:
        return None
    iid = P._new_pid(set(G.inbox))
    rec["id"] = iid
    G.inbox[iid] = rec
    return iid


def receive_share(payload, only_inbox=False):
    """别人推给我的东西（自定义环境 + 弱网组合）：不同名直接入库；同名先进收件箱。

    两类走完全同一套规则 —— 组合跟自定义环境一样，同名就是两条不同内容撞了名字，
    静默覆盖会把对面排好的段序冲掉，所以一样进收件箱等本机用户决定。

    only_inbox=True 用于「允许旧版设备」的兼容模式：没有 PIN 的推送不可信，
    连重名判断都不做，一律只进收件箱、不自动入库。
    """
    items = payload.get("items") if isinstance(payload.get("items"), list) else []
    combos = payload.get("combos") if isinstance(payload.get("combos"), list) else []
    rules_in = payload.get("rules") if isinstance(payload.get("rules"), list) else []
    if not items and not combos and not rules_in:
        return {"ok": False, "error": "没有内容"}
    from_name = clean_name(payload.get("from"), "某人")
    from_id = str(payload.get("from_id") or "")[:32]
    accepted, pending, dropped = [], [], []
    for it in items[:20]:
        if not isinstance(it, dict):
            continue
        name = limit_item_name(it.get("name"))
        if not name:
            continue
        prof = P._norm_user_profile(name, it.get("profile") or {})
        if not only_inbox and P._find_preset_by_name(name) is None:
            newit, _all = P.upsert_user_preset(name, prof)   # 返回 (item, items)
            accepted.append(newit["name"])
            log_event("share", "收到 %s 推送的环境：%s" % (from_name, newit["name"]))
        else:
            iid = _inbox_put({"from": from_name, "from_id": from_id,
                              "kind": "preset", "name": name, "profile": prof,
                              "at": time.time()})
            if iid is None:
                dropped.append({"name": name, "reason": "收件箱已满"})
                log_event("share", "收件箱已满，丢弃 %s 推送的「%s」" % (from_name, name))
                continue
            pending.append({"id": iid, "name": name, "kind": "preset"})
            why = "（旧版无 PIN，只进收件箱）" if only_inbox else "与本地同名"
            log_event("share", "%s 推送的「%s」%s，等你决定" % (from_name, name, why))
    for c in combos[:20]:
        if not isinstance(c, dict):
            continue
        name = limit_item_name(c.get("name"))
        if not name:
            continue
        raw_steps = c.get("steps") if isinstance(c.get("steps"), list) else []
        raw_steps = raw_steps[:MAX_SHARED_STEPS]
        loop = bool(c.get("loop"))
        trigger = _shared_combo_trigger(c.get("trigger"), name)
        if not only_inbox and P._find_combo_by_name(name) is None:
            steps, dropped_steps = P._resolve_shared_steps(raw_steps)
            if not steps:
                # 一段都落不下来：对方这台机器上没法播这个组合。
                # 关键是要回执给推送方 —— 静默丢弃的话，发送的人会以为推成功了。
                why = "、".join(dropped_steps) if dropped_steps else "没有可用的段"
                dropped.append({"name": name, "reason": why})
                log_event("share", "%s 推送的组合「%s」没有一段能落在本机，已丢弃：%s"
                          % (from_name, name, why))
                continue
            newc, _all = P.upsert_combo(name, steps, loop, trigger=trigger)
            if newc is None:
                # 引擎再兜一道：归一化后没段可用就不落库（不能收下一支空壳组合）
                dropped.append({"name": name, "reason": "没有可用的段"})
                log_event("share", "%s 推送的组合「%s」没有一段能落在本机，已丢弃"
                          % (from_name, name))
                continue
            accepted.append(COMBO_SHARE_MARK + newc["name"])
            log_event("share", "收到 %s 推送的弱网组合：%s" % (from_name, newc["name"]))
            if dropped_steps:
                log_event("share", "组合「%s」丢掉 %s" % (newc["name"], "、".join(dropped_steps)))
                # 组合入库了，但丢掉的段也要进回执：只写本机日志的话推送方以为整支全落
                dropped.append({"name": newc["name"],
                                "reason": "部分段未采用：" + "、".join(dropped_steps)})
        else:
            inbox_combo = {"loop": loop, "steps": raw_steps}
            if trigger:
                inbox_combo["trigger"] = trigger
            iid = _inbox_put({"from": from_name, "from_id": from_id,
                              "kind": "combo", "name": name,
                              "combo": inbox_combo,
                              "at": time.time()})
            if iid is None:
                dropped.append({"name": name, "reason": "收件箱已满"})
                log_event("share", "收件箱已满，丢弃 %s 推送的组合「%s」" % (from_name, name))
                continue
            pending.append({"id": iid, "name": name, "kind": "combo"})
            why = "（旧版无 PIN，只进收件箱）" if only_inbox else "与本地同名"
            log_event("share", "%s 推送的组合「%s」%s，等你决定" % (from_name, name, why))
    if rules_in:
        # 规则包是全局表、没有「同名」概念：无论本地有没有规则都只进收件箱，
        # 绝不静默覆盖对方规则的既有防线（Android 不支持域名规则，会在 dropped 里拒收说明）。
        import wn_rules as R
        clean_rules, bad = [], ""
        for i, r in enumerate(rules_in[:50], 1):
            norm, err = R.normalize_rule(r)
            if err:
                bad = "第 %d 条：%s" % (i, err)
                break
            clean_rules.append(norm)
        if bad:
            dropped.append({"name": "按域名规则", "reason": bad})
            log_event("share", "%s 推送的规则包非法，已丢弃：%s" % (from_name, bad))
        else:
            rname = "按域名规则（%d 条）" % len(clean_rules)
            iid = _inbox_put({"from": from_name, "from_id": from_id,
                              "kind": "rules", "name": rname, "rules": clean_rules,
                              "at": time.time()})
            if iid is None:
                dropped.append({"name": rname, "reason": "收件箱已满"})
                log_event("share", "收件箱已满，丢弃 %s 推送的规则包" % from_name)
            else:
                pending.append({"id": iid, "name": rname, "kind": "rules"})
                log_event("share", "%s 推送了 %s，等你确认是否覆盖本机规则" % (from_name, rname))
    return {"ok": True, "accepted": accepted, "pending": pending,
            "dropped": dropped, "name": G.user_name}


def resolve_inbox(iid, action, new_name=None):
    """处理收件箱里的一条：overwrite=覆盖本地 / keep=保留本地 / rename=另存为新名字。

    自定义环境与弱网组合共用这套处理（kind 区分）：组合要在这一步才把段映射到本机
    场景 —— 收件箱里的条子随时可能被「保留本地」丢掉，提前写库会白留一堆自定义场景。
    """
    item = G.inbox.get(iid)
    if item is None:
        return {"ok": False, "error": "该请求已处理或不存在"}
    if action not in ("keep", "rename", "overwrite"):
        # 未知动作不能默认按「覆盖」处理：那等于一个拼错的参数就改掉了本地场景
        return {"ok": False, "error": "未知操作：%s" % (action or "(空)")}
    name = item["name"]
    kind = item.get("kind") or "preset"
    if action == "keep":
        G.inbox.pop(iid, None)
        log_event("share", "保留本地的「%s」，丢弃 %s 推送的版本" % (name, item["from"]))
        return {"ok": True, "action": "keep", "name": name, "kind": kind}
    if kind == "rules":
        if action == "rename":
            return {"ok": False, "error": "规则包不支持另存为，请选择覆盖本机规则或保留本地"}
        import wn_rules as R
        try:
            R.set_rules(item.get("rules") or [])
        except ValueError as e:
            return {"ok": False, "error": str(e)[:160]}
        G.inbox.pop(iid, None)
        log_event("share", "已用 %s 推送的规则包覆盖本机按域名规则（%d 条）"
                  % (item["from"], len(R.get_rules())))
        return {"ok": True, "action": "overwrite", "name": name, "kind": kind}
    if kind == "combo":
        raw = item.get("combo") or {}
        steps, dropped = P._resolve_shared_steps(raw.get("steps"))
        if not steps:
            # 条目留在收件箱里：以前先 pop 再校验，畸形段（minutes:"abc"）
            # 一抛异常条目就凭空消失，用户既没覆盖也没保留，还查不出原因
            log_event("share", "%s 推送的组合「%s」没有一段能落在本机，已丢弃"
                      % (item["from"], name))
            return {"ok": False, "error": "这个组合里没有任何一段在本机可用"}
        loop = bool(raw.get("loop"))
        # 收件箱里的组合是对方那一份的完整快照：没带 trigger 就要清掉本地旧规则，
        # 否则「覆盖」之后旧闭环还在跑，但界面上已经看不到了。
        trigger = _shared_combo_trigger(raw.get("trigger"), name)
        try:
            if action == "rename":
                nm = limit_item_name(new_name) or limit_item_name(
                    "%s（来自 %s）" % (name, item["from"]), "收到的组合")
                combo, _all = P.upsert_combo(nm, steps, loop, trigger=trigger)
            else:
                cur = P._find_combo_by_name(name)
                combo, _all = P.upsert_combo(name, steps, loop,
                                             cid=(cur or {}).get("id"), trigger=trigger)
        except Exception as e:
            # 写库失败保留收件箱条目供重试（以前先 pop 后写，失败就永远丢了）
            return {"ok": False, "error": "保存失败：%s" % (str(e)[:140] or "未知错误")}
        if combo is None:
            return {"ok": False, "error": "这个组合里没有任何一段在本机可用"}
        G.inbox.pop(iid, None)
        if action == "rename":
            log_event("share", "已把 %s 推送的组合另存为「%s」" % (item["from"], combo["name"]))
        else:
            log_event("share", "已用 %s 推送的版本覆盖组合「%s」" % (item["from"], combo["name"]))
        if dropped:
            log_event("share", "组合「%s」丢掉 %s" % (combo["name"], "、".join(dropped)))
        return {"ok": True, "action": action, "name": combo["name"], "kind": kind}
    try:
        if action == "rename":
            nm = limit_item_name(new_name) or limit_item_name(
                "%s（来自 %s）" % (name, item["from"]), "自定义")
            it, _all = P.upsert_user_preset(nm, item["profile"])
        else:
            exists = P._find_preset_by_name(name)
            it, _all = P.upsert_user_preset(name, item["profile"],
                                            pid=(exists or {}).get("id"))
    except Exception as e:
        return {"ok": False, "error": "保存失败：%s" % (str(e)[:140] or "未知错误")}
    if it is None:
        return {"ok": False, "error": "环境保存失败，请重试或选择保留本地"}
    G.inbox.pop(iid, None)          # 写库成功后才从收件箱移除
    if action == "rename":
        log_event("share", "已把 %s 推送的环境另存为「%s」" % (item["from"], it["name"]))
    else:
        log_event("share", "已用 %s 推送的版本覆盖「%s」" % (item["from"], it["name"]))
    return {"ok": True, "action": action, "name": it["name"], "kind": kind}


def _post_share(ip, port, payload, timeout=6):
    req = urllib.request.Request(
        "http://%s:%d/api/share" % (ip, port),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        # scheme 在上一句写死 http://；ip 只来自发现广播的源地址 addr[0]
        # 或本机控制口的显式调用，都不是网络对端能任意填的字段
        with urllib.request.urlopen(req, timeout=timeout) as r:   # nosec B310
            return json.loads(r.read(1 << 20).decode("utf-8"))
    except urllib.error.HTTPError as e:
        # 403/409/413 也带 JSON 原因：不能让调用方只看到「HTTP Error 403」
        try:
            d = json.loads(e.read(1 << 20).decode("utf-8"))
        except Exception:
            d = {}
        if not isinstance(d, dict):
            d = {}
        d.setdefault("ok", False)
        d.setdefault("error", "HTTP %d" % e.code)
        d["http"] = e.code
        return d


async def push_to_peer(peer, item_ids, combo_ids=None, include_rules=False):
    """把选中的自定义环境 / 弱网组合推给一个 peer。同步 HTTP 放线程池，别卡住事件循环。

    组合随环境在同一次请求里过去：同类内容在对方那边各自判同名，但整体只是一次
    推送、事件日志上也只留一条「谁推来了什么」，事后回溯两边对得上。
    """
    by_id = {p["id"]: p for p in P.get_user_presets()}
    items = []
    for iid in (item_ids or []):
        p = by_id.get(iid)
        if p:
            items.append({"id": p["id"], "name": p["name"], "profile": p["profile"]})
    by_cid = {c["id"]: c for c in P.get_combos()}
    combos = []
    for cid in (combo_ids or []):
        c = by_cid.get(cid)
        if c:
            row = {"id": c["id"], "name": c["name"], "loop": bool(c.get("loop")),
                   "steps": P.share_steps(c)}
            trigger = _shared_combo_trigger(c.get("trigger"), c["name"])
            if trigger:
                row["trigger"] = trigger
            combos.append(row)
    rules_out = []
    if include_rules:
        import wn_rules as R
        rules_out = R.get_rules()
    if not items and not combos and not rules_out:
        err = ("没找到要推送的内容（本机按域名规则为空）" if include_rules
               else "没找到要推送的内容")
        return {"ok": False, "error": err}
    ip = str(peer.get("ip") or "")
    try:
        port = int(peer.get("share") or SHARE_PORT)
    except Exception:
        port = SHARE_PORT
    if not (0 < port < 65536):
        port = SHARE_PORT
    if not normalize_pin(peer.get("pin")) or not peer.get("platform"):
        # 调用方（控制 API / 脚本）通常只传 ip:port：PIN 从发现结果里补，
        # 否则每次推送都得把 PIN 抄一遍，抄错就是 403；平台也顺带补齐用于规则兼容判断。
        for p in G.peers.values():
            if (peer.get("id") and p["id"] == peer.get("id")) or p["ip"] == ip:
                peer = dict(peer,
                            pin=peer.get("pin") or p.get("pin") or "",
                            ver=p.get("ver") or peer.get("ver") or 1,
                            platform=peer.get("platform") or p.get("platform") or "")
                break
    target_is_android = "android" in str(peer.get("platform") or "").lower()
    local_dropped = []
    send_rules = bool(rules_out)
    if rules_out and target_is_android:
        why = "对方是 Android，不支持按域名规则（仅 Windows 支持）"
        if not items and not combos:
            log_event("share", "未推送给 %s：对方是 Android，不支持按域名规则" % (peer.get("name") or ip))
            return {"ok": False,
                    "error": "对方是 Android，不支持按域名规则推送（仅 Windows 间支持）",
                    "accepted": [], "pending": [],
                    "dropped": [{"name": "按域名规则", "reason": why}], "rules": 0}
        send_rules = False
        local_dropped.append({"name": "按域名规则", "reason": why})
    payload = {"from": G.user_name, "from_id": G.self_id,
               "platform": "windows" if IS_WIN else os.name,
               "ver": SHARE_VER, "pin": normalize_pin(peer.get("pin")),
               "items": items, "combos": combos}
    if send_rules:
        payload["rules"] = rules_out
    rule_count = len(rules_out) if send_rules else 0
    who = peer.get("name") or ip
    if not ip:
        return {"ok": False, "error": "对方地址为空"}
    try:
        res = await asyncio.get_running_loop().run_in_executor(
            None, functools.partial(_post_share, ip, port, payload))
    except Exception as e:
        log_event("share", "推送给 %s 失败：%s" % (who, str(e)[:60]))
        return {"ok": False, "error": str(e)[:160]}
    if res.get("ok") is False:
        msg = str(res.get("error") or "对方拒收")[:160]
        log_event("share", "推送给 %s 被拒：%s" % (who, msg))
        return {"ok": False, "error": msg, "accepted": [], "pending": [],
                "dropped": res.get("dropped") or [], "rules": 0}
    accepted = [str(x) for x in (res.get("accepted") or [])]
    pending = res.get("pending") or []
    dropped = list(res.get("dropped") or []) + local_dropped
    # 只有对方确认规则进了收件箱（pending 里 kind=="rules"）才算规则送达；
    # 对方在 dropped 里拒收规则（例如平台未知的 Android）时 rules 必须为 0。
    rules_delivered = 0
    if rule_count:
        for p in pending:
            if isinstance(p, dict) and p.get("kind") == "rules":
                rules_delivered = rule_count
                break
    if accepted:
        log_event("share", "已推送给 %s：%s" % (res.get("name") or who, "、".join(accepted)))
    if pending:
        pnames = [str(p.get("name") if isinstance(p, dict) else p) for p in pending]
        log_event("share", "%s 那边已有同名内容，等对方确认：%s"
                  % (res.get("name") or who, "、".join(pnames)))
    for d in dropped:
        if not isinstance(d, dict):
            continue
        log_event("share", "%s 那边收不下「%s」：%s"
                  % (res.get("name") or who, d.get("name") or "",
                     d.get("reason") or "没有可用的段"))
    if not accepted and not pending and dropped:
        # 一件都没落库/进收件箱：不能返回 ok=True 让界面说「已推送给」
        parts = ["%s（%s）" % (d.get("name"), d["reason"])
                 if isinstance(d, dict) and d.get("reason")
                 else str(d.get("name") if isinstance(d, dict) else d) for d in dropped]
        msg = "对方那边收不下：" + "、".join(parts)
        log_event("share", "推送给 %s 未成功：%s" % (who, msg[:160]))
        return {"ok": False, "error": msg, "to": res.get("name") or who,
                "accepted": accepted, "pending": pending, "dropped": dropped,
                "rules": rules_delivered}
    return {"ok": True, "to": res.get("name") or who,
            "accepted": accepted, "pending": pending, "dropped": dropped,
            "rules": rules_delivered}


async def handle_share(reader, writer):
    """共享端口上的小 HTTP 服务：只认 /api/hello 与 /api/share。
    刻意不复用控制台那一套 —— 这个端口是对局域网开放的，暴露面越小越好。"""
    _tcp_nodelay(writer)
    try:
        try:
            method, path, headers, body = await read_http_request(
                reader, MAX_BODY_SHARE, header_timeout=5.0)
        except HttpError as e:
            send_response(writer, e.code, JSON_CT, json.dumps(
                {"ok": False, "error": e.msg}, ensure_ascii=False).encode())
            return

        if path == "/api/hello":
            send_response(writer, 200, JSON_CT, json.dumps({
                "app": "weaknet", "name": G.user_name, "id": G.self_id,
                "platform": "windows" if IS_WIN else os.name,
                "ver": SHARE_VER, "need_pin": True,
            }, ensure_ascii=False).encode())
        elif method == "POST" and path == "/api/share":
            try:
                d = json.loads(body.decode("utf-8"))
            except Exception:
                d = {}
            if not isinstance(d, dict):
                d = {}
            _peer = writer.get_extra_info("peername")
            _pip = _peer[0] if _peer else None
            err = share_auth_error(d, peer_ip=_pip)
            if err:
                code, msg = err
                log_event("share", "拒收 %s 的推送（HTTP %d）：%s"
                          % (clean_name(d.get("from"), "未知设备"), code, msg))
                send_response(writer, code, JSON_CT, json.dumps(
                    {"ok": False, "error": msg}, ensure_ascii=False).encode())
                return
            legacy = share_proto_ver(d) < SHARE_VER
            res = receive_share(d, only_inbox=legacy)
            send_response(writer, 200, JSON_CT,
                          json.dumps(res, ensure_ascii=False).encode())
        else:
            send_response(writer, 404, JSON_CT, b'{"error":"not found"}')
    except Exception as e:
        # 不静默吞掉：这里一旦出错，推送方只会看到「连接被关闭」，
        # 而接收方其实已经把环境收下了，两边对不上最难排查
        log_event("share", "共享服务处理出错：%s" % str(e)[:100])
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def start_sharing():
    """开启共享服务与局域网发现。任何一步失败都不影响弱网功能本身。"""
    port = SHARE_PORT
    try:
        # 环境共享本来就要对同网段开放（用户点「开启局域网访问」才走到这里）
        if not WP.can_bind(port, "0.0.0.0"):        # nosec B104
            port = NU.find_free_port(port, "0.0.0.0")   # nosec B104
        G.share_server = await asyncio.start_server(handle_share, "0.0.0.0", port)  # nosec B104
        G.share_port = port
        log_event("share", "环境共享已开启（端口 %d）" % port)
    except Exception as e:
        G.share_port = 0
        log_event("share", "环境共享未能开启：%s" % str(e)[:60])
    try:
        asyncio.get_running_loop().create_task(discovery_loop())
    except Exception:
        pass


# 故障类型：与 report_gen.FAULT_TYPES 对齐（本模块不 import 报告层，避免反向依赖）。
from wn_session import (  # noqa: F401
    FAULT_EVENT_TYPES,
    ALL_EVENT_TYPES,
    full_fault_counts,
    ensure_test_session,
    begin_test_session,
    record_test_scene,
    end_test_session,
    test_session_payload,
)

# ---- L5 状态快照已拆到 wn_snapshot.py；门面 re-export 保持 W.xxx 用法 ----
from wn_snapshot import (  # noqa: F401
    _share_peer_rows, _share_status_payload, snapshot_status, status_payload)
