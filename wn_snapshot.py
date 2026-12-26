# -*- coding: utf-8 -*-
"""L5 状态快照：GUI /api/status 与共享状态只读快照。

从 weaknet.py 拆出。纯读全局状态 + 已下沉的会话统计/系统代理判定/身份工具，
**不 import weaknet**。门面 re-export 保持 W.status_payload() 旧路径。
"""
import time

import wn_session as SE
import wn_identity as ID
import wn_sysproxy as SY
import wn_state as S
import wn_tun as TUN
from wn_conf import MAX_INBOX, SHARE_VER, SPEC_HASH
from wn_base import IS_WIN
from version import BUILD, VERSION

G = S.G
full_fault_counts = SE.full_fault_counts
test_session_payload = SE.test_session_payload
normalize_pin = ID.normalize_pin
sysproxy_enabled = SY.sysproxy_enabled
sysproxy_owned = SY.sysproxy_owned

async def snapshot_status():
    """GUI 将快照请求交回引擎 owner 线程，与配置变更串行。"""
    return status_payload()


def status_payload():
    G.snapshot_seq += 1
    ev = list(G.events)[-60:]
    ev.reverse()
    return {
        "schema_version": 2,
        "snapshot_id": G.snapshot_seq,
        "captured_at": time.time(),
        "captured_mono": time.monotonic(),
        "metrics_contract": "local_write_succeeded; payload/rewritten_HTTP_headers; not_peer_receipt",
        "metrics": {k: dict(v) for k, v in G.metrics.items()},
        "version": VERSION,
        "build": BUILD,
        # 必须快照：GUI 导出报告时先取这个字典，再弹两个模态框；期间引擎在
        # 后台线程继续跑，set_profile 原地 clear/update G.profile。若这里直接
        # 给活引用，报告会把「导出后才切换」的参数记成测过的参数。
        "profile": dict(G.profile),
        # 最后一次真正生效过的弱网场景（停止限速后 G.profile 会回到直连，
        # 但 last_profile 保留着测过的内容）——报告据此还原「测了什么」，
        # 否则测完点导出只会看到直连，把真实测过的场景丢掉。
        "last_profile": dict(G.last_profile) if G.last_profile else None,
        "preset_key": G.preset_key,
        "limit_on": G.limit_on,
        "gate_open": G.gate_open,
        "listen": {"host": G.proxy_host, "port": G.proxy_port},
        "lan_ip": G.lan_ip,
        # sysproxy = 系统代理当前是否开启（不区分谁开的）；
        # sysproxy_owned = 是否由本实例接管。报告与界面必须用后者，
        # 否则「公司代理开着」会被写成「本次已接管」，是错的归因。
        "sysproxy": sysproxy_enabled(),
        "sysproxy_owned": sysproxy_owned(),
        "stats": {
            "total": G.conns_total,
            "active": G.conns_active,
            "up": G.bytes_up,
            "down": G.bytes_down,
            "bypass": G.bytes_bypass,
            "uptime": max(0, int(time.monotonic() - G.started_mono)),
        },
        # 本次测试的增量（连接/字节/故障）。报告优先读它：累计值会把开始测试
        # 之前的历史流量算进本次样本。老快照没有这个键时，报告退回累计口径。
        "session": test_session_payload(),
        "events": ev,
        # 闭环触发结构化记录（按发生顺序最旧→最新，最多 50 条，不受上面 60 条事件截断影响）
        "closed_loop_events": [dict(x) for x in G.closed_loop_events],
        # 事件时间线仍是最近 60 条，但故障计数单独从全量缓冲算，
        # report_gen 优先读它，避免早期故障被后来的连接/错误事件挤出后漏报。
        "fault_counts_full": full_fault_counts(),
        "scope": {
            "mode": G.scope_mode,
            "list": list(G.scope_list),
            "supported": IS_WIN,          # 非 Windows 无法按进程识别，只能接管全部
            "seen": sorted(G.scope_seen.keys(),
                           key=lambda k: -G.scope_seen[k])[:20],
        },
        "me": {
            "name": G.user_name,
            "id": G.self_id,
            "share": G.share_port,
            "discover": G.discover_listen,
            "share_ver": SHARE_VER,
            "allow_legacy": G.allow_legacy,
        },
        "inbox_count": len(G.inbox),
        "spec_hash": SPEC_HASH,
        # 接管范围（本端口径）：报告用它写进「口径说明」。放进快照而不是让
        # report_gen 直接读 spec，是因为 report_gen 刻意不依赖引擎全局状态。
        # 整机接管开启时换成 TUN 口径（IPv4 TCP/UDP/ICMP），不再谎称只有代理 TCP。
        "scope_note": TUN.scope_note(),
        # 整机接管（WinDivert）状态：available/active/reason/stats。
        # 未开启时也带（available 与原因），界面与脚本不用另发请求就能判断。
        "tun": TUN.status(),
    }


def _share_peer_rows():
    """共享对端列表：/api/peers 与 /api/share/status 共用一份，避免字段漂移。"""
    now = time.time()
    return [{"id": p["id"], "name": p["name"], "ip": p["ip"],
             "platform": p["platform"], "share": p["share"],
             "ver": p.get("ver") or 1,
             "pin_ok": bool(normalize_pin(p.get("pin"))),
             # 时钟回拨时 now - at 会变成负数：界面上显示「-600 秒前发现」
             # 比显示 0 更容易让人以为程序坏了
             "ago": max(0, int(now - p["at"]))}
            for p in sorted(G.peers.values(), key=lambda x: x["name"].lower())]


def _share_status_payload():
    """共享只读状态：与 Android /api/share/status 同名同构（Android 旧路径 GET /api/share 为别名）"""
    now = time.time()
    return {
        "name": G.user_name,
        "id": G.self_id,
        "share_port": G.share_port,
        "discover": G.discover_listen,
        "lan_ip": G.lan_ip,
        "inbox_count": len(G.inbox),
        "share_ver": SHARE_VER,
        "allow_legacy": G.allow_legacy,
        "inbox_max": MAX_INBOX,
        "peers": _share_peer_rows(),
        "inbox": [{"id": it["id"], "from": it["from"], "name": it["name"],
                   "ago": int(now - it["at"])}
                  for it in G.inbox.values()],
    }
