# -*- coding: utf-8 -*-
"""L3 代理入口：CONNECT 隧道与普通 HTTP 转发的 accept 侧处理。

从 weaknet.py 拆出。依赖全部是已下沉的底座：wn_state(G)/wn_scope(事件环)/
wn_proc(进程反查)/wn_data(数据面)/wn_http(目标校验与中继)/wn_spec(直通档)。
**不 import weaknet** —— 门面在模块级 `from wn_proxy import handle_proxy`，
反向 import 会形成 partially initialized module。
"""
import asyncio
import random
import time
import urllib.parse

import wn_state as S
import wn_data as D
import wn_http as H
import wn_proc as P
import wn_rules as RULES
import wn_spec as SP
import wn_tun as TUN
from wn_ctrl_http import MAX_HEADER_BYTES, MAX_HEADER_LINES
import wn_scope as SC
from wn_scope import log_event, scope_hit
from wn_netutil import _tcp_nodelay

G = S.G
Abort, ConnCtx, abort_writer, run_tunnel = (D.Abort, D.ConnCtx,
                                            D.abort_writer, D.run_tunnel)
UPSTREAM_403, UPSTREAM_502 = H.UPSTREAM_403, H.UPSTREAM_502
BYPASS_PROFILE = SP.BYPASS_PROFILE
_redact_url, _split_host_port = H._redact_url, H._split_host_port
_is_ip_literal, _target_host, _proxy_target_blocked = (
    H._is_ip_literal, H._target_host, H._proxy_target_blocked)
http_keepalive_relay = H.http_keepalive_relay

# 请求行/请求头的读取超时：30s 只掐「连上来就晾着」的半开连接。
REQ_HEADER_TIMEOUT = 30

async def read_proxy_headers(reader, max_bytes=MAX_HEADER_BYTES,
                             max_lines=MAX_HEADER_LINES):
    """读代理请求头，返回原始行列表；超限返回 None（调用方回 431 并断开）。

    行数与总字节同时限制：只限字节挡不住「十万行空头」，只限行数挡不住
    「一行 16MB」。
    """
    hs = []
    total = 0
    while True:
        h = await reader.readline()
        if not h or h in (b"\r\n", b"\n"):
            return hs
        total += len(h)
        if total > max_bytes or len(hs) >= max_lines:
            return None
        hs.append(h)


async def _proxy_peer_and_scope(writer):
    """识别来源进程并记账，返回进程名（None 表示未识别）。"""
    pname = None
    try:
        peer = writer.get_extra_info("peername")
        if peer and len(peer) >= 2:
            # 进程名反查是阻塞的（≈94 ms/连接），必须走 async 版本，
            # 否则会卡住事件循环里的所有其他连接。
            pname = await P._proc_name_of_peer_async(peer[1], G.proxy_port)
    except Exception:
        pname = None
    if pname:
        G.scope_seen[pname] = G.scope_seen.get(pname, 0) + 1
    else:
        # 反查失败也要记账：用户看到「仅接管 A」却仍有流量放行时要有据可查。
        G.scope_seen["<未识别>"] = G.scope_seen.get("<未识别>", 0) + 1
    return pname


async def _proxy_apply_faults(writer, prof, target, ctx=None):
    """施加拒连 / 黑洞 / DNS 故障；返回更新后的 profile，None 表示连接已结束。"""
    if prof["reject_pct"] and random.random() * 100 < prof["reject_pct"]:
        writer.write(UPSTREAM_502)
        await writer.drain()
        log_event("reject", "模拟拒连（完全断网）：" + _redact_url(target)[:80])
        return None
    if prof["timeout_pct"] and random.random() * 100 < prof["timeout_pct"]:
        log_event("timeout", "模拟黑洞（无响应）：" + _redact_url(target)[:80])
        # 挂起期间若用户切换场景 / 点停止，立即放行，按新参数继续处理。
        if not await SC.nap(600, G.gen):
            return None
        prof = getattr(ctx, "prof_override", None) or G.profile
        log_event("config", "黑洞解除，恢复处理：" + _redact_url(target)[:40])
    # DNS 故障只影响需要解析域名的连接；IP 字面量不经过 DNS。
    if (prof["dns_fail_pct"] and not _is_ip_literal(_target_host(target))
            and random.random() * 100 < prof["dns_fail_pct"]):
        writer.write(b"HTTP/1.1 502 DNS resolution failed (simulated)"
                     b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        log_event("dns", "模拟 DNS 故障：" + _redact_url(target)[:80])
        return None
    return prof


async def _open_upstream(writer, host, port, label):
    """解析并连接转发目标；被拒回 403、解析/连接失败回 502，返回 None。

    两个建连分支（CONNECT 隧道 / 绝对地址 HTTP）共用同一套判定，
    避免只修好其中一条。多地址回退与「解析 + 尝试共用截止时间」在
    `H.open_proxy_target` 里。
    """
    try:
        return await H.open_proxy_target(host, port)
    except H.TargetRejected as e:
        log_event("reject", "拒绝转发（解析后命中本机）：%s（%s）" % (label, e))
        try:
            writer.write(UPSTREAM_403)
            await writer.drain()
        except Exception:
            pass
        return None
    except OSError as e:
        log_event("error", "%s 目标解析失败：%s" % (label, e))
        try:
            writer.write(UPSTREAM_502)
            await writer.drain()
        except Exception:
            pass
        return None
    except Exception as e:
        log_event("error", f"{label} 上游连接失败：{type(e).__name__}")
        try:
            writer.write(UPSTREAM_502)
            await writer.drain()
        except Exception:
            pass
        return None


async def _proxy_connect_tunnel(ctx, reader, writer, target, prof):
    """处理 CONNECT 隧道；返回是否已完整接管这条连接。"""
    # 方括号 IPv6 字面量（[::1]:443）按第一个冒号切分会得到 host="["。
    host, port = _split_host_port(target, 443)
    if not host:
        return False
    label = f"{host}:{port}"
    ctx.label = label
    if _proxy_target_blocked(host, port):
        # 绑 0.0.0.0 时同网段任何人都能 CONNECT 到本机控制口。
        log_event("reject", "拒绝转发到本机/控制口目标：" + label)
        try:
            writer.write(UPSTREAM_403)
            await writer.drain()
        except Exception:
            pass
        return False
    # HTTPS（CONNECT）没有明文响应头可读，闭环 RTT 只能取「CONNECT 请求到达
    # → 上游建连完成」这段实测耗时。与 HTTP 段的「请求→响应头」一样是请求侧
    # 实际等待时间，避免开了闭环后绝大多数 HTTPS 流量一条样本都采不到。
    rtt_start = time.monotonic()
    conn = await _open_upstream(writer, host, port, label)
    if conn is None:
        return False
    if not ctx.fixed:
        _rtt_now = time.monotonic()
        G.rtt_samples.append((_rtt_now, (_rtt_now - rtt_start) * 1000.0))
    s_reader, s_writer = conn
    ctx.register(writer)
    ctx.register(s_writer)
    log_event("connect", (label + " 直通（未接管）") if ctx.fixed
              else ("建立隧道 " + label))
    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    await writer.drain()
    await run_tunnel(ctx, reader, s_writer, s_reader, writer, prof)
    return True


async def _proxy_absolute_http(ctx, reader, writer, method, target, headers,
                               prof, req_version):
    """处理绝对 URL 的明文 HTTP 代理；返回是否已交给 keep-alive 转发。"""
    u = urllib.parse.urlsplit(target)
    host = u.hostname or ""
    port = u.port or (443 if u.scheme == "https" else 80)
    if not host:
        # `http://:` 的 hostname 是空串，交给 open_connection("") 会先解析空名字
        # 再超时 4 秒；这里直接回 400（CONNECT 分支早就有同样的守卫）。
        try:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n"
                         b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        except Exception:
            pass
        log_event("reject", "绝对地址缺少主机：" + _redact_url(target)[:80])
        return False
    label = f"{host}:{port}"
    ctx.label = label
    if _proxy_target_blocked(host, port):
        # 与 CONNECT 同一套判据：普通 HTTP 绝对地址同样能打到本机端口。
        log_event("reject", "拒绝转发到本机/控制口目标：" + label)
        try:
            writer.write(UPSTREAM_403)
            await writer.drain()
        except Exception:
            pass
        return False
    conn = await _open_upstream(writer, host, port, label)
    if conn is None:
        return False
    s_reader, s_writer = conn
    ctx.register(writer)
    ctx.register(s_writer)
    # Expect: 100-continue / TE 非 chunked 都交给 relay 按 RFC 处理，
    # 不能把长度不明的报文原样放行（见 http_keepalive_relay 的说明）。
    await http_keepalive_relay(ctx, reader, writer, s_reader,
                               s_writer, prof, method, target, headers,
                               req_version=req_version)
    return True


async def handle_proxy(reader, writer):
    """代理 accept 入口：判定接管范围 → 读请求 → 施加故障 → 分流到隧道或 HTTP 转发。

    连接级记账（总数/活跃数/ConnCtx 生命周期）留在本函数，具体分流交给
    `_proxy_connect_tunnel` / `_proxy_absolute_http`；任何早退路径都由 finally
    统一清理 writer 与 ConnCtx。
    """
    _tcp_nodelay(writer)               # accept 侧默认开着 Nagle，见 _tcp_nodelay 注释
    G.conns_total += 1
    G.conns_active += 1
    ctx = ConnCtx("?")
    # 客户端侧的 writer 立刻登记：这样 finally 里的 ctx.cleanup() 在任何
    # 返回路径上都能把客户端 socket 关掉。以前只有走到 register() 之后才登记，
    # 「请求头读到一半超时」这类早退路径会把客户端连接漏掉 —— 连接一直挂着，
    # 客户端要等自己的超时，服务端这边则一直占着 fd。
    ctx.register(writer)
    try:
        # ---- 识别来源进程，决定这条连接是否被接管 ----
        # 整机接管（TUN）开启时，流量在 IP 层已按包损伤；代理层必须直通，
        # 否则同一份流量会被两层各削弱一次（浏览器经代理时最明显）。
        if TUN.is_active():
            pname = None
            bypass = True
        else:
            pname = await _proxy_peer_and_scope(writer)
            bypass = not scope_hit(pname)
        if bypass:
            ctx.fixed = True
            ctx.bypassed = True
            ctx.prof = BYPASS_PROFILE
        # 判定完成。此前 ctx 已在 G.contexts 里（空闲回收看得见），
        # 但 flap 会跳过 pending 的它；到这里才纳入 flap 的掐断范围。
        ctx.bypass_pending = False

        # 周期断网黑窗期：只掐断被接管的连接（未接管的程序不受影响）
        if (not G.gate_open) and not bypass:
            log_event("flap", "黑窗期：拒绝新连接")
            abort_writer(writer)
            return

        try:
            line = await asyncio.wait_for(reader.readline(), timeout=REQ_HEADER_TIMEOUT)
        except (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError):
            return
        if not line:
            return
        try:
            method, target, _ver = line.decode("latin1").split()
        except ValueError:
            return
        method = method.upper()

        # 读完请求头（整体 30s 超时）。原来逐行裸 readline：客户端发个请求行就
        # 晾着的话，连接会无限期挂起，占着 ctx/writer/G.active 条目。
        # 超限（16KB / 100 行）时 read_proxy_headers 返回 None，回 431 断开。
        try:
            headers = await asyncio.wait_for(read_proxy_headers(reader),
                                             timeout=REQ_HEADER_TIMEOUT)
        except (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError):
            return
        if headers is None:
            log_event("error", "代理请求头超限（>%d 字节或 >%d 行），已断开"
                      % (MAX_HEADER_BYTES, MAX_HEADER_LINES))
            try:
                writer.write(b"HTTP/1.1 431 Request Header Fields Too Large"
                             b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
            except Exception:
                pass
            return

        # 绑定 0.0.0.0 时本端口对整个网段开放，这是「手机 Wi-Fi 代理直连」
        # 的必要前提——Android 原生代理设置没有凭据输入口，任何鉴权都会让
        # 这条路径直接不可用。风险改由开启时的一次确认与顶栏提示承担。

        # 直通连接用固定全零参数：不注入任何弱网效果，也不随场景切换而变化
        prof = ctx.prof if ctx.fixed else G.profile
        rule = None
        if not ctx.fixed and RULES.RULES:
            # 按目标主机/端口挑选这条连接的参数：只在新连接出生时选一次，
            # 后续数据块由 pipe 读 ctx.prof_override，切全局场景不会改写它。
            rule_host, rule_port = "", 0
            if method == "CONNECT":
                rule_host, rule_port = _split_host_port(target, 443)
            elif target.startswith("http://") or target.startswith("https://"):
                u = urllib.parse.urlsplit(target)
                rule_host = u.hostname or ""
                rule_port = u.port or (443 if u.scheme == "https" else 80)
            rule = RULES.match_rule(rule_host, rule_port)
            if rule:
                ctx.prof_override = rule["profile"]
                prof = rule["profile"]
        if ctx.fixed:
            ctx.label = "直通·" + (pname or "未知进程")

        # ---- 规则注入的连接级故障（状态码 / RST / 半开 / 慢响应体）----
        if rule is not None and not await RULES.apply_faults(writer, ctx, rule, target):
            return

        # ---- 故障模拟（每连接判定）----
        prof = await _proxy_apply_faults(writer, prof, target, ctx)
        if prof is None:
            return

        # ---- CONNECT 隧道（HTTPS 主流量）----
        if method == "CONNECT":
            await _proxy_connect_tunnel(ctx, reader, writer, target, prof)
            return

        # ---- 普通 HTTP 绝对地址代理 ----
        if target.startswith("http://") or target.startswith("https://"):
            await _proxy_absolute_http(ctx, reader, writer, method, target,
                                       headers, prof, _ver)
    except Abort:
        pass
    except (ConnectionError, OSError) as e:
        # 客户端取消、App 切后台、上游 reset 都是常态，不该打印栈；但完全
        # 静默会让「这条连接为什么失败」在事件环里查不到任何线索。
        log_event("error", "%s 转发中断：%s" % (ctx.label, type(e).__name__))
    finally:
        G.conns_active -= 1
        ctx.cleanup()


# --------------------------------------------------------------------------
# 周期性断网（网络切换模拟）
# --------------------------------------------------------------------------

# ---- L4 后台循环已拆到 wn_loops.py；门面 re-export 保持 W.xxx 用法 ----
# flap_loop / idle_reap_loop 在门面装配；打桩必须打 wn_loops：
# `setattr(W, "IDLE_REAP_INTERVAL", v)` 改不到 wn_loops.__dict__。
from wn_loops import (  # noqa: F401
    IDLE_REAP_INTERVAL, TUNNEL_IDLE_SEC, flap_loop, idle_reap_loop)
