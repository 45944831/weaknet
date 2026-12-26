# -*- coding: utf-8 -*-
"""L3 HTTP 协议层：转发目标校验 + 明文 HTTP 的请求改写与 keep-alive 转发。

职责
----
* **目标校验**（纯函数）：`_forbidden_target_ports` / `_target_forbidden` /
  `_proxy_exposed` / `_proxy_target_blocked` / `_target_host` / `_is_ip_literal`
  —— 决定「哪些转发目标绝不放行」（回环、控制口、共享口、代理自身端口）。
  放在本模块最前面是因为 HTTP 层与代理入口（门面的 `handle_proxy`）都要用它，
  留在代理入口就成了反向边。
* **请求/响应编解码**：`_rewrite_origin_request`、`_hdr_*`、`_resp_frame`、
  `_resp_keepalive`、`_client_keepalive`、`_req_framing_error`、`_read_msg_head`、
  `_down_head`、`_client_502`、`_redact_url`、`_split_host_port`
* **正文转发**：`_forward_req_body`、`http_keepalive_relay`（含 CONNECT 隧道
  建立后的 keep-alive 复用、DNS 故障注入、延迟线与令牌桶接入）

边界
----
依赖方向：`wn_conf / wn_spec / wn_state / wn_scope / wn_data → wn_http → wn_proxy`。
本文件**不 import `weaknet`**；代理入口 `handle_proxy` 在 `wn_proxy.py`，门面只 re-export。

搬出前的打桩语义
--------------
`UPSTREAM_502` / `UPSTREAM_403` 两个常量被门面的 `handle_proxy` 与本报文层共用。
它们随本模块下沉（门面 re-export），所以下游读到的是同一份对象；若将来要改
这两个回包的内容，改本模块即可。
"""
import asyncio
import ipaddress
import random
import socket
import time
import urllib.parse

from wn_conf import BITS_PER_KBPS, DEFAULT_CTRL_PORT, SHARE_PORT
from wn_data import (Abort, DelayLine, MeteredWriter, _record_stage, write_block, _latency_delay,
                     run_tunnel)
from wn_scope import log_event, nap
from wn_spec import LossState, loss_rate, reorder_extra_delay
from wn_state import G


# --------------------------------------------------------------------------
# 转发目标校验（纯函数）
# --------------------------------------------------------------------------

def _forbidden_target_ports():
    ports = {DEFAULT_CTRL_PORT, SHARE_PORT}
    for p in (G.ctrl_port, G.share_port, G.proxy_port):
        try:
            if int(p or 0) > 0:
                ports.add(int(p))
        except (TypeError, ValueError):
            pass
    return ports


def _target_forbidden(host, port):
    """这个转发目标是否属于「绝不该被代理转发」的一类（纯函数，便于单测）。

    两类目标：
      * 回环 / 本机地址（localhost、*.localhost、127.*、::1、0.0.0.0、::）
        —— 经代理隧道访问它们会绕过控制面的 Host 校验，把局域网请求直接
        送进只服务本机的端口；
      * 控制口 / 共享口（8899 / 8900 及实际占用的那两个端口）。
    弱网转发本身不需要这两种目标，所以拒绝它们不增加任何使用门槛。

    只看精确值与后缀：`localhost.example.com` 是普通域名，必须放行。
    """
    h = (host or "").strip().strip("[]").strip().lower().rstrip(".")
    if h == "localhost" or h.endswith(".localhost"):
        return True
    # 按 IP 解析判回环，而不是只匹配 "127." 前缀：`::ffff:127.0.0.1` 是
    # IPv4-mapped IPv6 写法，字符串上既不以 127. 开头、也不等于 ::1，
    # 旧实现会直接放行；而它连的就是本机。`0x7f.0.0.1` / `127.1` 不是
    # 合法 IP 字面量（open_connection 也不会按回环解析），解析失败即放行。
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        ip = None
    if ip is not None:
        if getattr(ip, "ipv4_mapped", None) is not None:
            ip = ip.ipv4_mapped
        if ip.is_loopback or ip.is_unspecified:
            return True
    try:
        p = int(port)
    except (TypeError, ValueError):
        return False
    return p in _forbidden_target_ports()


def _proxy_exposed():
    """代理是否绑在回环之外（--proxy-host 0.0.0.0，手机 Wi-Fi 直连场景）。"""
    return (G.proxy_host or "").strip().lower() not in (
        "", "127.0.0.1", "localhost", "::1", "[::1]")


def _proxy_target_blocked(host, port):
    """运行时判定：这条转发要不要拒。

    控制口 / 共享口 / 代理自身一律拒（本机、局域网都不转发）；回环目标只在
    代理对局域网开放时才拒 —— 绑 127.0.0.1 时代理本来就只有本机进程能用，
    而本机进程直接连 127.0.0.1:8899 根本不需要绕代理。

    为什么必须把代理自身端口也拒掉：只拒 8899/8900 等于给嵌套代理留门。
    `CONNECT 127.0.0.1:8888` 隧道建立后，客户端可在隧道内再发
    `CONNECT 127.0.0.1:8899`，第二层的目标校验发生在代理内部、看不到外层
    发起者；代理一旦绑到局域网，外部请求就能经第一层隧道打到控制口。
    把代理端口加进黑名单后，这条链在第一跳就被切断。

    取舍：远端主机上恰好也用 8899/8900/8888 的服务无法经本代理做弱网测试。
    这是有意的——控制口是本工具的本地管理面，不能因为「可能有人要测远端
    同端口服务」就留一条可被利用的隧道。
    """
    try:
        p = int(port)
    except (TypeError, ValueError):
        return False
    if p in _forbidden_target_ports():
        return True
    return _proxy_exposed() and _target_forbidden(host, p)


class TargetRejected(Exception):
    """目标解析后落在本机 / 链路本地地址，必须拒绝转发。"""


PROXY_CONNECT_TIMEOUT = 15.0


async def resolve_proxy_target(host, port):
    """代理建连前的目标解析与校验，返回**通过校验的候选地址列表**。

    为什么只看字面量不够：`_target_forbidden` 判的是字符串，`localtest.me`、
    `127.0.0.1.nip.io` 这类域名 A 记录直接指向 127.0.0.1，字面量校验放行后
    `open_connection` 会把隧道送进本机回环服务（同网段任何人可用）。

    为什么返回解析后的 IP 列表：校验与连接必须用同一个地址，否则 DNS rebinding
    可以做到「校验时是公网、连接时变回环」。**必须返回全部候选而不是首项**：
    asyncio 的 `create_connection` 原本会按顺序逐个尝试解析结果，只取首项会把
    「IPv6 不可达但 IPv4 可达」「首个 A 记录挂了但备地址活着」这类目标直接判死，
    把代理自身的失败算进被测应用（复审 11）。

    只在代理对局域网开放（`_proxy_exposed()`）时才解析：绑 127.0.0.1 时代理
    本来只有本机进程能用，本机进程直连这些地址不需要绕代理；额外解析只会
    增加延迟和失败面。IP 字面量同样直接返回——它已在 `_proxy_target_blocked`
    里判过，且不存在「解析后变化」的问题。
    """
    if not _proxy_exposed() or _is_ip_literal(host):
        return [host]
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise OSError("目标域名解析失败：%s（%s）" % (host, type(e).__name__))
    if not infos:
        raise OSError("目标域名没有可用地址：%s" % host)
    out, seen = [], set()
    for info in infos:
        ip_s = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_s)
        except ValueError:
            continue
        if getattr(ip, "ipv4_mapped", None) is not None:
            ip = ip.ipv4_mapped
        if ip.is_loopback or ip.is_unspecified or ip.is_link_local:
            raise TargetRejected(
                "目标 %s 解析到本机地址 %s，拒绝转发" % (host, ip))
        key = str(ip)
        if key not in seen:
            seen.add(key)
            out.append(key)
    if not out:
        raise OSError("目标域名没有可用地址：%s" % host)
    return out


async def open_proxy_target(host, port, timeout=PROXY_CONNECT_TIMEOUT):
    """解析 + 按候选顺序逐个连接，**解析与所有尝试共用一个截止时间**。

    返回 `(reader, writer)`。解析被拒抛 `TargetRejected`；解析失败/超时、
    所有候选都连不上抛 `OSError` 或 `TimeoutError`（最后一个失败原因）。

    预解析拿到的是冻结的候选列表，后续只连 IP、不再按域名二次解析 ——
    既保住 DNS rebinding 防护，又把 asyncio 原本的多地址回退补回来。
    """
    deadline = time.monotonic() + timeout
    try:
        ips = await asyncio.wait_for(
            resolve_proxy_target(host, port),
            timeout=max(0.01, deadline - time.monotonic()))
    except (asyncio.TimeoutError, TimeoutError):
        raise OSError("目标域名解析超时：%s" % host) from None
    last = None
    for ip in ips:
        remain = deadline - time.monotonic()
        if remain <= 0:
            last = asyncio.TimeoutError()
            break
        try:
            return await asyncio.wait_for(asyncio.open_connection(ip, port),
                                          timeout=remain)
        except (OSError, asyncio.TimeoutError) as e:
            last = e
    if last is None:
        last = asyncio.TimeoutError()
    raise last


def _target_host(target):
    """从请求目标里取出主机部分（兼容 CONNECT 的 host:port 与绝对 URI）"""
    t = target
    if "://" in t:
        t = t.split("://", 1)[1]
    t = t.split("/", 1)[0]
    if t.startswith("["):                       # IPv6 字面量 [::1]:443
        return t[1:].split("]", 1)[0]
    return t.rsplit(":", 1)[0] if ":" in t else t


def _is_ip_literal(host):
    """是否 IP 字面量（v4/v6）。IP 直连不经过 DNS，DNS 故障档不应误伤它"""
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


# --------------------------------------------------------------------------
# 明文 HTTP 的 keep-alive 转发
# --------------------------------------------------------------------------

from wn_http_codec import (  # noqa: F401
    _rewrite_origin_request,
    _hdr_get,
    _hdr_values,
    _hdr_tokens,
    _resp_frame,
    _resp_keepalive,
    _client_keepalive,
    _req_framing_error,
    _read_msg_head,
    _down_head,
    UPSTREAM_502,
    UPSTREAM_403,
    _IDEMPOTENT_METHODS,
    _client_502,
    _redact_url,
    _split_host_port,
)

async def _forward_req_body(c_reader, s_writer, headers, ctx):
    """把客户端请求体原样转给上游（定长 / 分块两种边界）。

    旧实现只写请求头就往下走：带体的 POST/PUT 在 keep-alive 路径上会被截断，
    剩下的正文还会被当成「下一个请求」解析 —— 整条连接从此错位，后续请求
    全部返回垃圾。边界按 RFC 9112 §6.3 处理：有 Transfer-Encoding: chunked
    就按块读，否则按 Content-Length 读。
    """
    te = _hdr_tokens(headers, b"transfer-encoding")
    chunked = bool(te) and te[-1].split(b";", 1)[0].strip() == b"chunked"
    cl = _hdr_get(headers, b"content-length")

    async def _emit(block):
        if not block:
            return
        _record_stage(ctx, "up", len(block), "accepted")
        # 直通连接也要记账（进 bypass）：否则「仅接管 A」时 B 的 POST 请求体
        # 既不算上下行、也不算直通，报告里的直通流量一栏永远是 0。
        if not ctx.fixed:
            bucket = G.bucket_up
            if bucket is not None:
                bucket.sync((getattr(ctx, "prof_override", None) or G.profile).get("up_kbps", 0))
                await bucket.consume(len(block))
        await write_block(s_writer, block, ctx, "up")

    if te:
        # RFC 9112 §6.3 第 3 步：有 Transfer-Encoding 就不再按 Content-Length 读。
        # chunked 不是末尾编码的请求已由 _req_framing_error 挡成 400，走到这里
        # 只剩「按块读」；读完必须 return —— 旧实现落进下面的 CL 分支，从下一条
        # 请求里又读走 CL 个字节，keep-alive 连接从此整条错位。
        if not chunked:
            return
        while True:
            line = await c_reader.readline()
            if not line:
                raise ConnectionError("client closed while sending chunk header")
            await _emit(line)
            try:
                sz = int(line.split(b";")[0].strip() or b"0", 16)
            except ValueError:
                raise ConnectionError("bad chunk size")
            if sz == 0:
                while True:                    # trailer
                    t = await c_reader.readline()
                    if not t:
                        return
                    await _emit(t)
                    if t in (b"\r\n", b"\n"):
                        return
            remain = sz
            while remain > 0:
                blk = await c_reader.read(min(65536, remain))
                if not blk:
                    raise ConnectionError("client closed while sending body")
                await _emit(blk)
                remain -= len(blk)
            crlf = await c_reader.readline()
            if not crlf:
                raise ConnectionError("client closed after chunk data")
            await _emit(crlf)
    if cl is None:
        return
    try:
        remain = int(cl.split(b",")[0])
    except ValueError:
        return
    while remain > 0:
        blk = await c_reader.read(min(65536, remain))
        if not blk:
            raise ConnectionError("client closed while sending body")
        await _emit(blk)
        remain -= len(blk)


def _keepalive_request_framing(headers, req_version):
    """解析请求定界，返回 (错误原因, TE+CL 并存, 有请求体, 期待 100-continue)。"""
    framing_bad = _req_framing_error(headers)
    if framing_bad:
        return framing_bad, False, False, False
    te_tokens = _hdr_tokens(headers, b"transfer-encoding")
    cl = _hdr_get(headers, b"content-length")
    framing_ambiguous = bool(te_tokens) and cl is not None
    req_has_body = bool(te_tokens)
    if not req_has_body and cl is not None:
        try:
            req_has_body = int(cl.split(b",")[0]) > 0
        except ValueError:
            req_has_body = True      # 已被上面的校验挡掉，这里只做兜底
    expect_continue = (req_has_body
                       and b"100-continue" in _hdr_tokens(headers, b"expect")
                       and not str(req_version).upper().startswith("HTTP/1.0"))
    return None, framing_ambiguous, req_has_body, expect_continue


async def _keepalive_final_head(head, s_reader, send_down, method):
    """跳过 1xx 临时响应，返回最终响应的报文信息；上游关闭则返回 None。"""
    upgrade = False
    while True:
        try:
            status = int(head[0].split(b" ", 2)[1])
        except Exception:
            status = 0
        resp_headers = [h for h in head[1:] if h.strip()]
        mode, length = _resp_frame(status, resp_headers, method)
        if mode == "interim":
            # 1xx 只是过渡：原样转发后继续读最终响应；HEAD 的 103 也一样。
            await send_down(b"".join(head))
            head = await _read_msg_head(s_reader, 60)
            if not head:
                return None
            continue
        if status == 101:
            upgrade = True
        return head, resp_headers, mode, length, upgrade


def _keepalive_resp_flags(head, resp_headers, mode, headers,
                          req_version, framing_ambiguous):
    """决定响应读完后上游与客户端连接各自的去留。"""
    upstream_keep = _resp_keepalive(head[0], resp_headers, mode)
    if mode == "eof":
        # 没有长度边界：上游读完后必须关，客户端也只能靠关闭判断结束。
        upstream_keep = False
        client_keep = False
    elif not _client_keepalive(headers, req_version):
        client_keep = False
    else:
        client_keep = True
    if framing_ambiguous:
        # RFC 9112 §6.1：处理过 TE+CL 并存的请求后 MUST 关闭连接，
        # 否则残留字节会被当成下一条请求 —— 请求走私的经典载体。
        client_keep = False
    return upstream_keep, client_keep


async def _relay_response_body(mode, length, s_reader, send_down):
    """按 Content-Length / chunked / EOF 边界转发响应正文；False 表示上游提前关闭。"""
    if mode == "nobody":
        return True
    if mode == "cl":
        remain = length
        while remain > 0:
            blk = await s_reader.read(min(65536, remain))
            if not blk:
                return False
            await send_down(blk)
            remain -= len(blk)
        return True
    if mode == "chunked":
        while True:
            line = await s_reader.readline()
            if not line:
                return False
            await send_down(line)
            try:
                size = int(line.split(b";", 1)[0].strip() or b"0", 16)
            except ValueError:
                return False
            if size == 0:
                while True:                # trailer 读到空行为止
                    trailer = await s_reader.readline()
                    if not trailer:
                        return False
                    await send_down(trailer)
                    if trailer in (b"\r\n", b"\n"):
                        return True
            remain = size
            while remain > 0:
                blk = await s_reader.read(min(65536, remain))
                if not blk:
                    return False
                await send_down(blk)
                remain -= len(blk)
            crlf = await s_reader.readline()
            if not crlf:
                return False
            await send_down(crlf)
    # mode == "eof"：读到 EOF 为止，length 恒为 0
    while True:
        blk = await s_reader.read(65536)
        if not blk:
            return True
        await send_down(blk)


async def http_keepalive_relay(ctx, c_reader, c_writer, s_reader, s_writer,
                               prof, method, target, headers,
                               req_version="HTTP/1.1"):
    """明文 HTTP 的 keep-alive 转发。

    原来的实现是「单请求短连接」：客户端每请求一个资源就重开一条上游 TCP，
    浏览器开一个 50 资源的页面就是 50 次握手，每次还吃满连接延迟 ——
    比真实网络更残，页面级测试的曲线整个失真。

    这里在一条客户端连接上串行处理多个请求：响应边界明确
    （Content-Length / chunked / 无体）就复用上游连接，否则这一请求
    结束后关掉上游、下个请求重连。请求体按 CL / chunked 边界完整转发。

    延迟/限速/丢包的注入与 pipe() 同规则：请求头吃上行延迟，响应按块吃
    下行延迟 + 下行带宽，切场景对已在途的连接立即生效（每块重读 G.profile）。
    """
    dl = DelayLine(MeteredWriter(c_writer, ctx, "down"), ctx.label).start()
    # 这条连接的下行丢包状态（突发相关性要跨块保持，见 LossState）
    loss = LossState()
    cur_target = None
    client_keep = True

    async def _reconnect(host, port):
        """换一条上游连接（返回 False 表示失败、已回 502）"""
        nonlocal s_reader, s_writer
        try:
            s_writer.close()
        except Exception:
            pass
        # 摘掉旧 writer 的登记：多次重连不能让 ctx.writers / G.active 累积死引用
        old_writer = s_writer
        ctx.unregister(old_writer)
        try:
            # 重连也要重新校验：keep-alive 期间 DNS 可能变（rebinding），
            # 上一次校验通过不代表这一次还指向同一台机器。解析与候选连接
            # 共用一个 15s 截止时间，且保留多地址回退（复审 11）。
            s_reader, s_writer = await open_proxy_target(host, port)
            ctx.register(s_writer)
            log_event("connect", f"HTTP 代理 {host}:{port}（重连）")
            return True
        except TargetRejected as e:
            log_event("reject", "拒绝重连到本机目标：%s:%s（%s）" % (host, port, e))
            await _client_502(c_writer)
            return False
        except OSError as e:
            log_event("error", f"{host}:{port} 目标解析失败：{e}")
            await _client_502(c_writer)
            return False
        except Exception as e:
            log_event("error", f"{host}:{port} 上游连接失败：{type(e).__name__}")
            await _client_502(c_writer)
            return False

    async def _send_down(block):
        """一块响应数据：丢包停顿 + 断连 + 下行带宽 + 下行延迟（与 pipe() 同规则）"""
        _record_stage(ctx, "down", len(block), "accepted")
        if ctx.fixed:
            # 直通连接同样要记 bypass：漏掉这一行，未接管程序的下行流量在
            # 报告里就是 0（实测：直通 GET 2000 B，bytes_bypass 停在 0）。
            _record_stage(ctx, "down", len(block), "scheduled")
            await dl.submit(block, 0, G.gen)
            # 持续下行也是「有进展」：不刷新的话，一个长下载在空闲回收看来
            # 和挂死连接没区别，60s 后被误杀（请求已发完、正文还在传）。
            ctx.touch()
            return
        p = getattr(ctx, "prof_override", None) or G.profile
        # 与 pipe() 相同的丢包/断连判定：明文 keep-alive 的 GET/HEAD/DELETE
        # 过去只吃带宽+延迟，完全不吃 loss_pct/disconnect_pct，故障计数与
        # 实际表现不一致。每块重读 G.profile，切场景立即生效。
        if loss.hit(loss_rate(p, "down"), p.get("loss_burst_len", 1), G.gen,
                    p.get("loss_gap_len", 0)):
            G.loss_hits.append(time.monotonic())
            await nap(p["stall_ms"] / 1000.0 * (0.5 + random.random()), G.gen)
            p = getattr(ctx, "prof_override", None) or G.profile
        if p["disconnect_pct"] and random.random() * 100 < p["disconnect_pct"]:
            log_event("disconnect", "模拟断连：" + ctx.label)
            ctx.abort_all()
            raise Abort()
        bucket = G.bucket_down
        if bucket is not None:
            bucket.sync(p.get("down_kbps", 0))
            await bucket.consume(len(block))
        _record_stage(ctx, "down", len(block), "scheduled")
        sbm = p.get("slow_body_ms", 0)
        if sbm:
            await nap(sbm / 1000.0, G.gen)
        rp = p.get("reorder_pct", 0) or 0
        do_reorder = bool(rp) and random.random() * 100 < rp
        delay = _latency_delay(p, "down")
        if do_reorder:
            delay += reorder_extra_delay(p)
        await dl.submit(block, delay, G.gen, reorder=do_reorder)
        ctx.touch()

    try:
        first = True
        while True:
            # ---------- 取一个请求（第一个由调用方读好传入） ----------
            req_has_body = False
            if first:
                first = False
                u = urllib.parse.urlsplit(target)
                path = (u.path or "/") + (("?" + u.query) if u.query else "")
                cur_target = (u.hostname or "", u.port or 80)
            else:
                head = await _read_msg_head(c_reader, 65)
                if not head:
                    return
                ctx.touch()
                try:
                    method, target, req_version = head[0].decode("latin1").split()
                except ValueError:
                    return
                method = method.upper()
                u = urllib.parse.urlsplit(target)
                if not u.scheme or not u.hostname:
                    return
                headers = [h for h in head[1:] if h.strip()]   # 去掉结尾空行
                path = (u.path or "/") + (("?" + u.query) if u.query else "")
                new_target = (u.hostname, u.port or (443 if u.scheme == "https" else 80))
                # 目标限制必须与首请求同一套判据：否则客户端只要在同一条连接上
                # 发第二个请求，就能绕过「不许打到控制口/回环」的检查。
                if _proxy_target_blocked(new_target[0], new_target[1]):
                    log_event("reject", "拒绝转发到本机/控制口目标：%s:%d" % new_target)
                    try:
                        c_writer.write(UPSTREAM_403)
                        await c_writer.drain()
                    except Exception:
                        pass
                    return
                if s_writer.is_closing() or new_target != cur_target:
                    if not await _reconnect(new_target[0], new_target[1]):
                        return
                    cur_target = new_target
                # 后续请求也要吃每请求的故障注入（拒连/黑洞/DNS）
                # 三处都必须 log_event：故障计数（fault_cum）只在 log_event 里累加，
                # 漏记的后果是「事件时间线里看得见 502、报告的故障次数却是 0」
                # （实测：keep-alive 第 2 个请求被拒，reject 增量为 0）。
                # 首请求走 handle_proxy 那一份判定，两条路径的文案保持一致。
                p2 = ctx.prof if ctx.fixed else (getattr(ctx, "prof_override", None) or G.profile)
                if not ctx.fixed:
                    if p2["reject_pct"] and random.random() * 100 < p2["reject_pct"]:
                        c_writer.write(UPSTREAM_502)
                        await c_writer.drain()
                        log_event("reject", "模拟拒连（完全断网）：" + _redact_url(target)[:80])
                        return
                    if p2["timeout_pct"] and random.random() * 100 < p2["timeout_pct"]:
                        log_event("timeout", "模拟黑洞（无响应）：" + _redact_url(target)[:80])
                        if not await nap(600, G.gen):
                            return
                        p2 = getattr(ctx, "prof_override", None) or G.profile
                        log_event("config", "黑洞解除，恢复处理：" + _redact_url(target)[:40])
                    if (p2["dns_fail_pct"] and not _is_ip_literal(_target_host(target))
                            and random.random() * 100 < p2["dns_fail_pct"]):
                        c_writer.write(b"HTTP/1.1 502 DNS resolution failed (simulated)"
                                       b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                        await c_writer.drain()
                        log_event("dns", "模拟 DNS 故障：" + _redact_url(target)[:80])
                        return

            # ---------- 请求定界校验（RFC 9112 §6.3） ----------
            (framing_bad, framing_ambiguous, req_has_body,
             expect_continue) = _keepalive_request_framing(headers, req_version)
            if framing_bad:
                log_event("error", "请求定界不合法（%s），已回 400" % framing_bad)
                try:
                    c_writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n"
                                   b"Connection: close\r\n\r\n")
                    await c_writer.drain()
                except Exception:
                    pass
                return

            ctx.label = f"{cur_target[0]}:{cur_target[1]}"

            # ---------- 转发请求头（吃上行延迟） ----------
            prof = ctx.prof if ctx.fixed else (getattr(ctx, "prof_override", None) or G.profile)
            hdr = _rewrite_origin_request(method, path, headers)
            # 闭环 RTT 起点放在上行预延迟之前：让样本包含上行注入延迟，而不只是
            # 上游建连/服务端处理耗时（此前起点在预延迟之后、终点又在下行入队前，记成 0ms）。
            req_started = time.monotonic()
            if not ctx.fixed:
                d = _latency_delay(prof, "up")
                while d > 0 and await nap(d, G.gen):
                    prof = getattr(ctx, "prof_override", None) or G.profile
                    d = _latency_delay(prof, "up")

            # ---------- 发请求 + 读响应头（幂等且无体时才允许重试） ----------
            # RFC 9110 §9.2.2：请求一旦可能已被处理，只有幂等方法能重放；
            # 带体的请求连重放所需的正文都没留着，一律不重试。
            retryable = (method in _IDEMPOTENT_METHODS and not req_has_body
                         and not ctx.fixed)
            head = None
            body_sent = False
            continue_sent = False
            for attempt in (0, 1):
                try:
                    _record_stage(ctx, "up", len(hdr), "accepted")
                    if not ctx.fixed and G.bucket_up is not None:
                        G.bucket_up.sync((getattr(ctx, "prof_override", None) or G.profile).get("up_kbps", 0))
                        await G.bucket_up.consume(len(hdr))
                    await write_block(s_writer, hdr, ctx, "up")
                    # 请求头也是真实穿过代理的上行字节，必须记账：漏掉这一行，
                    # 走 CONNECT 隧道时字节数正常、走明文 HTTP 时 bytes_up 就
                    # 整体偏小（实测 101 B 请求头的 GET，bytes_up 停在 0）。
                    # 记在 write/drain 成功之后：写失败的重试不该算成流量；
                    # 真正重连重发时字节确实又走了一遍，记两次是对的。
                    if expect_continue and not continue_sent:
                        # 由代理承担「应答 100-continue」的责任（RFC 9110 §10.1.1：
                        # 收到 100-continue MUST 回 100 或最终状态）。旧实现把它
                        # 原样转给上游，自己却立刻阻塞在读正文上 —— 客户端要等
                        # 自己的超时（curl 默认 1s）才肯发体，每个大 POST 白亏 1s。
                        continue_sent = True
                        c_writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                        await c_writer.drain()
                    if req_has_body:
                        body_sent = True
                        await _forward_req_body(c_reader, s_writer, headers, ctx)
                except (ConnectionError, OSError):
                    if attempt == 0 and retryable:
                        # 连接已死：必须真正重连再重试。旧实现直接 continue，
                        # 用的是同一个已死的 s_writer，重试必然再次抛错后 return，
                        # 注释承诺的「重连」从未发生。
                        if not await _reconnect(cur_target[0], cur_target[1]):
                            return
                        continue
                    await _client_502(c_writer)
                    return
                head = await _read_msg_head(s_reader, 60)
                if head:
                    break
                # 服务端可能刚关掉这条空闲 keep-alive：幂等且没发过正文时，
                # 重连后重试一次是安全的（这也正是复用上游必须处理的竞态）
                if attempt == 0 and retryable and not body_sent:
                    if not await _reconnect(cur_target[0], cur_target[1]):
                        return
                    continue
                await _client_502(c_writer)
                return
            log_event("connect", f"HTTP 代理 {cur_target[0]}:{cur_target[1]}"
                      + _redact_url(path)[:80])

            # ---------- 响应头（含 1xx 临时响应） ----------
            final = await _keepalive_final_head(head, s_reader, _send_down, method)
            if final is None:
                return
            head, resp_headers, mode, length, upgrade = final
            upstream_keep, client_keep = _keepalive_resp_flags(
                head, resp_headers, mode, headers, req_version, framing_ambiguous)

            # ---------- 转发响应 ----------
            # 头必须**无条件**发出去：老实现只在「有正文」的分支里写头，
            # HEAD / 204 / 304 的客户端连状态行都收不到，只能挂到超时。
            await _send_down(_down_head(
                head, force_close=not client_keep,
                drop_content_length=bool(_hdr_tokens(resp_headers,
                                                     b"transfer-encoding"))))
            if not ctx.fixed:
                # dl.submit 只是入队：等队列真正排空（最终响应头及前面排队的 1xx 已
                # 经 MeteredWriter.drain 写给客户端）再记 RTT，才含下行注入延迟。
                while dl.pending > 0 and not dl.dead:
                    await asyncio.sleep(0.005)
                _rtt_now = time.monotonic()
                G.rtt_samples.append((_rtt_now, max(0.0, (_rtt_now - req_started) * 1000.0)))
            if upgrade:
                # 101 Switching Protocols：此后这条连接是裸流（WebSocket 等），
                # 不能再按 HTTP 报文解析。先把已排队的响应头发完，再交给隧道。
                await dl.aclose(timeout=30.0)
                await run_tunnel(ctx, c_reader, s_writer, s_reader, c_writer, prof)
                return
            if not await _relay_response_body(mode, length, s_reader, _send_down):
                return

            # ---------- 决定连接去向 ----------
            if not upstream_keep:
                try:
                    s_writer.close()
                except Exception:
                    pass
            if not client_keep:
                return
    except Abort:
        dl.abort()
        raise
    except (ConnectionError, OSError):
        return
    finally:
        # 排空延迟队列再收尾，否则响应尾部的最后几块会被丢（与 pipe() 同规则）
        rate_kbps = 0 if ctx.fixed else (
            getattr(ctx, "prof_override", None) or G.profile).get("down_kbps", 0)
        if rate_kbps and dl.pending:
            need = dl.pending * 8.0 / (rate_kbps * BITS_PER_KBPS) + 30.0
        else:
            need = 30.0
        await dl.aclose(timeout=max(30.0, min(need, 600.0)))
        try:
            s_writer.close()
        except Exception:
            pass
