# -*- coding: utf-8 -*-
"""L2 Windows 整机接管（TUN）：WinDivert 抓包 + 包级弱网损伤。

与代理模式的关系
----------------
代理模式（`wn_proxy`）只接管走 HTTP/HTTPS 代理的 TCP；本模块用 WinDivert
在 Windows 网络层（WINDIVERT_LAYER_NETWORK）捕获 IPv4 的 TCP/UDP/ICMP 包，
按当前场景对**每个 IP 包**施加延迟/抖动/丢包/限速/乱序与连接级故障
（拒连/黑洞/断连/DNS 失败），再原样发回网络栈。UDP/QUIC/ICMP 因此首次
进入 Windows 侧弱网范围；IPv6 仍不在范围内（过滤器只匹配 IPv4）。

开启整机接管后，代理层不再重复注入弱网（`wn_proxy` 见 `is_active()` 即
走直通），否则同一份流量会被代理层与 TUN 层各削弱一次。代理端口自身的
TCP 流量不进 TUN（过滤器排除），局域网手机经代理的流量因此仍只受一层
影响。按主机/端口规则（`/api/rules`）在 TUN 层通过侦听 DNS 响应建立
IP→域名缓存后对匹配流应用规则 profile；规则里的 HTTP 级故障（状态码 /
慢响应体 / 半开）仍只在代理模式生效，包层只表达延迟/抖动/丢包/限速/
乱序与拒连/黑洞/断连/DNS 故障。

依赖与边界
----------
* 需要管理员权限与 WinDivert 2.2 的 `WinDivert.dll` + `WinDivert64.sys`
  （官方签名驱动，LGPLv3；用 `tools/fetch_windivert.py` 获取到
  `drivers/windivert/`，或设 `WEAKNET_WINDIVERT_DIR`）。
* 非管理员 / 缺驱动时 `probe()` 返回原因，`enable()` 明确失败并保持代理
  模式可用 —— 不引入任何鉴权或额外使用门槛。
* 本模块只依赖标准库与已下沉底座；不 import `weaknet`。
"""
import atexit
import ctypes
import heapq
import os
import random
import struct
import sys
import threading
import time
from pathlib import Path

import wn_rules
import wn_state as S
from wn_conf import BITS_PER_KBPS, SCOPE_WIN
from wn_data import _latency_delay
from wn_scope import log_event
from wn_spec import LossState, has_limits, loss_rate, reorder_extra_delay

G = S.G

TUN_SCOPE_NOTE = (
    "Windows 整机接管（TUN）已开启：IPv4 的 TCP/UDP/ICMP 按包损伤（含 QUIC）；"
    "IPv6 与回环流量不经过隧道，不受弱网影响；按域名规则依据 DNS 解析结果生效。")

# WinDivert 2.2 常量（include/windivert.h）
WIN_DIVERT_LAYER_NETWORK = 0
WIN_DIVERT_FLAG_SEND_ONLY = 0x0008
WIN_DIVERT_SHUTDOWN_BOTH = 3
WIN_DIVERT_ADDRESS_SIZE = 80
WIN_DIVERT_MTU_MAX = 65575
_OUTBOUND_BIT = 1 << 17          # WINDIVERT_ADDRESS 位域里的 Outbound 位

# 包级引擎上限：限制内存与流表规模，超出按尾丢弃并计数（与真实路由器同向）
MAX_FLOWS = 4096
FLOW_IDLE_SEC = 120.0
MAX_QUEUE_PACKETS = 4096
MAX_QUEUE_BYTES = 8 * 1024 * 1024
MAX_HELD = 256
HOLD_SEC = 0.04                  # 乱序押住的兜底等待，与 DelayLine.HOLD_SEC 同口径
DNS_CACHE_MAX = 2048             # IP→域名缓存上限（避免长期运行内存无界增长）
DNS_TTL_MIN = 5.0                # DNS A 记录 TTL 下限（秒）
DNS_TTL_MAX = 600.0              # DNS A 记录 TTL 上限（秒）
DNS_NAME_MAX = 255               # 合法域名长度上限

_STAT_KEYS = (
    "packets_up", "packets_down", "bytes_up", "bytes_down", "packets_sent",
    "delayed", "reordered", "held_released", "dropped_gate", "dropped_loss",
    "dropped_fault", "dropped_queue", "malformed", "resets", "flows",
    "dns_learned", "rule_hits",
)


def parse_ipv4(data):
    """解析一个 IPv4 包；不合法返回 None。

    只解析引擎需要的字段：协议、源/目的地址与端口、TCP 序号/标志/载荷长度。
    非首分片没有传输层头，只做包级损伤（不参与流级故障与端口匹配）。
    """
    if not data or len(data) < 20:
        return None
    if (data[0] >> 4) != 4:
        return None
    ihl = (data[0] & 0x0F) * 4
    if ihl < 20 or len(data) < ihl:
        return None
    total_len = (data[2] << 8) | data[3]
    if total_len < ihl or total_len > len(data):
        return None
    proto = data[9]
    frag = (data[6] << 8) | data[7]
    frag_offset = frag & 0x1FFF
    src = bytes(data[12:16])
    dst = bytes(data[16:20])
    raw = bytes(data[:total_len])
    if frag_offset:
        return Packet(raw, proto, src, dst, payload_len=total_len - ihl,
                      frag_offset=frag_offset, total_len=total_len)
    if proto == 6:
        if total_len < ihl + 20:
            return None
        t = ihl
        doff = (data[t + 12] >> 4) * 4
        if doff < 20 or total_len < ihl + doff:
            return None
        return Packet(
            raw, proto, src, dst,
            sport=(data[t] << 8) | data[t + 1],
            dport=(data[t + 2] << 8) | data[t + 3],
            seq=int.from_bytes(raw[t + 4:t + 8], "big"),
            ack=int.from_bytes(raw[t + 8:t + 12], "big"),
            flags=data[t + 13], payload_len=total_len - ihl - doff,
            total_len=total_len)
    if proto == 17:
        if total_len < ihl + 8:
            return None
        t = ihl
        return Packet(
            raw, proto, src, dst,
            sport=(data[t] << 8) | data[t + 1],
            dport=(data[t + 2] << 8) | data[t + 3],
            payload_len=total_len - ihl - 8, total_len=total_len)
    return Packet(raw, proto, src, dst, payload_len=total_len - ihl,
                  total_len=total_len)


class Packet:
    """解析后的 IPv4 包（不可变视图）。"""

    __slots__ = ("raw", "proto", "src", "dst", "sport", "dport", "seq", "ack",
                 "flags", "payload_len", "frag_offset", "total_len")

    def __init__(self, raw, proto, src, dst, sport=0, dport=0, seq=0, ack=0,
                 flags=0, payload_len=0, frag_offset=0, total_len=0):
        self.raw = raw
        self.proto = proto
        self.src = src
        self.dst = dst
        self.sport = sport
        self.dport = dport
        self.seq = seq
        self.ack = ack
        self.flags = flags
        self.payload_len = payload_len
        self.frag_offset = frag_offset
        self.total_len = total_len

    def flow_key(self):
        """规范化五元组键（双向归为同一连接）；无端口协议返回 None。"""
        if self.proto not in (6, 17) or self.frag_offset:
            return None
        a = (self.src, self.sport)
        b = (self.dst, self.dport)
        return (self.proto, a, b) if a <= b else (self.proto, b, a)

    def is_dns(self):
        return self.proto in (6, 17) and (self.sport == 53 or self.dport == 53)

    def label(self):
        return "%d.%d.%d.%d:%d -> %d.%d.%d.%d:%d" % (
            self.src[0], self.src[1], self.src[2], self.src[3], self.sport,
            self.dst[0], self.dst[1], self.dst[2], self.dst[3], self.dport)


def _checksum(data):
    """RFC 1071 16 位反码和（仅 RST 构造用，不在热路径）。"""
    if len(data) & 1:
        data = bytes(data) + b"\x00"
    total = 0
    for i in range(0, len(data), 2):
        total += (data[i] << 8) | data[i + 1]
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def build_tcp_rst(pkt):
    """对收到的 TCP 包构造反向 RST（发给原发送方），返回 IPv4 包字节。

    有 ACK 的包按 RFC 793 用 seq=ack 发 RST；SYN 等无 ACK 的包回 RST|ACK，
    ack=seq+段长（SYN/FIN 各占 1）。非 TCP 返回 b""。
    """
    if pkt is None or pkt.proto != 6:
        return b""
    if pkt.flags & 0x10:
        seq = pkt.ack & 0xFFFFFFFF
        ack = 0
        flags = 0x04
    else:
        seg_len = pkt.payload_len
        if pkt.flags & 0x02:
            seg_len += 1
        if pkt.flags & 0x01:
            seg_len += 1
        seq = 0
        ack = (pkt.seq + seg_len) & 0xFFFFFFFF
        flags = 0x14
    tcp = struct.pack("!HHIIBBHHH", pkt.dport, pkt.sport, seq, ack,
                      5 << 4, flags, 0, 0, 0)
    pseudo = pkt.dst + pkt.src + struct.pack("!BBH", 0, 6, len(tcp))
    csum = _checksum(pseudo + tcp)
    tcp = tcp[:16] + struct.pack("!H", csum) + tcp[18:]
    total = 20 + len(tcp)
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, 0, 0x4000, 64, 6, 0,
                      pkt.dst, pkt.src)
    hdr = hdr[:10] + struct.pack("!H", _checksum(hdr)) + hdr[12:]
    return hdr + tcp


def build_filter(proxy_port=None):
    """WinDivert 过滤器：IPv4、非回环、TCP/UDP/ICMP，排除代理端口自身。

    代理端口排除是双向的（SrcPort/DstPort）：既避免本机经代理的流量被
    TUN 重复削弱，也避免局域网手机 → 本机代理的 TCP 在 LAN 段被削弱一次。
    """
    port = G.proxy_port if proxy_port is None else int(proxy_port or 0)
    f = "ip and not loopback and (tcp or udp or icmp)"
    if port > 0:
        f += (" and not (tcp and (tcp.SrcPort == %d or tcp.DstPort == %d))"
              % (port, port))
    return f


def _addr_outbound(addr):
    if not addr or len(addr) < 12:
        return False
    return bool(int.from_bytes(addr[8:12], "little") & _OUTBOUND_BIT)


def flip_outbound(addr):
    """翻转 WINDIVERT_ADDRESS 的 Outbound 位（注入反向 RST 用）。"""
    if not addr:
        return b""
    if len(addr) < 12:
        return bytes(addr)
    b = bytearray(addr)
    flags = int.from_bytes(bytes(b[8:12]), "little") ^ _OUTBOUND_BIT
    b[8:12] = flags.to_bytes(4, "little")
    return bytes(b)


def is_admin():
    """当前进程是否以管理员身份运行（WinDivert 加载驱动的前提）。"""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _windivert_dirs():
    out = []
    env = (os.environ.get("WEAKNET_WINDIVERT_DIR") or "").strip()
    if env:
        out.append(Path(env))
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            out.append(Path(meipass) / "drivers" / "windivert")
            out.append(Path(meipass) / "windivert")
        exe_dir = Path(sys.executable).resolve().parent
        out.append(exe_dir / "drivers" / "windivert")
        out.append(exe_dir / "windivert")
    here = Path(__file__).resolve().parent
    out.append(here / "drivers" / "windivert")
    out.append(here / "windivert")
    return out


def find_windivert():
    """查找 WinDivert.dll 与当前架构对应的 .sys；返回描述字典。"""
    sysname = "WinDivert64.sys" if sys.maxsize > 2 ** 32 else "WinDivert32.sys"
    for d in _windivert_dirs():
        try:
            dll = d / "WinDivert.dll"
            drv = d / sysname
            if dll.is_file() and drv.is_file():
                return {"ok": True, "dir": str(d), "dll": str(dll),
                        "sys": str(drv), "reason": ""}
        except OSError:
            continue
    return {
        "ok": False, "dir": "", "dll": "", "sys": "",
        "reason": ("未找到 WinDivert 驱动文件（WinDivert.dll 与 %s）：请运行 "
                   "python tools/fetch_windivert.py 下载并放到 drivers/windivert/，"
                   "或设置环境变量 WEAKNET_WINDIVERT_DIR 指向驱动目录" % sysname),
    }


def probe():
    """探测整机接管是否可用：平台 + 驱动文件 + 管理员权限。"""
    if os.name != "nt":
        return {"ok": False, "admin": False, "dll": "", "sys": "",
                "reason": "整机接管（TUN）仅支持 Windows"}
    found = find_windivert()
    admin = is_admin()
    reasons = []
    if not found["ok"]:
        reasons.append(found["reason"])
    if not admin:
        reasons.append("需要管理员权限：请以管理员身份运行 WeakNet（右键 → 以管理员身份运行）")
    return {"ok": bool(found["ok"] and admin), "admin": admin,
            "dll": found["dll"], "sys": found["sys"],
            "reason": "；".join(reasons)}


class TunBucket:
    """包级令牌桶（按 IP 包字节数扣减；不足时给出应延迟的秒数）。"""

    BURST_SEC = 0.25

    def __init__(self):
        self.rate = 0.0
        self.tokens = 0.0
        self.last = None
        self.kbps = -1

    def sync(self, kbps):
        try:
            kbps = max(0, int(kbps or 0))
        except (TypeError, ValueError):
            kbps = 0
        if kbps == self.kbps:
            return
        self.kbps = kbps
        self.rate = kbps * BITS_PER_KBPS / 8.0 if kbps else 0.0
        self.tokens = min(self.tokens, self.cap()) if self.rate else 0.0

    def cap(self):
        return self.rate * self.BURST_SEC if self.rate else 0.0

    def debit(self, n, now):
        """扣减 n 字节；返回 0（额度够）或需要等待的秒数（欠账/速率）。"""
        if not self.rate:
            return 0.0
        if self.last is None:
            self.last = now
        dt = now - self.last
        if dt < 0:
            dt = 0.0
        self.last = now
        self.tokens = min(self.tokens + dt * self.rate, self.cap())
        self.tokens -= n
        if self.tokens >= 0:
            return 0.0
        return -self.tokens / self.rate


def _dns_name(data, offset, end, hops=0):
    """读取 DNS 域名（支持压缩指针），返回 (名称, 结束偏移)；非法返回 (None, None)。"""
    if hops > 8 or offset < 0 or offset >= end:
        return None, None
    parts = []
    cur = offset
    jumped = False
    total = 0
    while True:
        if cur >= end or total > DNS_NAME_MAX:
            return None, None
        length = data[cur]
        if length == 0:
            cur += 1
            break
        if length & 0xC0 == 0xC0:
            if cur + 1 >= end or jumped:
                return None, None
            ptr = ((length & 0x3F) << 8) | data[cur + 1]
            if not jumped:
                end = cur + 2
                jumped = True
            if ptr >= end:
                return None, None
            cur = ptr
            hops += 1
            if hops > 8:
                return None, None
            continue
        if length & 0xC0 or cur + 1 + length > end:
            return None, None
        part = data[cur + 1:cur + 1 + length]
        if b"\x00" in part:
            return None, None
        parts.append(part.decode("ascii", "replace"))
        total += length + 1
        cur += 1 + length
    name = ".".join(parts).lower().rstrip(".")
    if not name or len(name) > DNS_NAME_MAX:
        return None, None
    return name, (end if jumped else cur)


def parse_dns_a_records(payload):
    """从 DNS 响应体解析 (问题域名, [(IPv4 字节, TTL), ...])；非响应/非法返回 ('', [])。"""
    if not payload or len(payload) < 12:
        return "", []
    if not (payload[2] & 0x80) or (payload[3] & 0x0F):
        return "", []            # 只认无错误码的响应
    qd = (payload[4] << 8) | payload[5]
    an = (payload[6] << 8) | payload[7]
    cur = 12
    host = ""
    for _ in range(min(qd, 32)):
        name, cur = _dns_name(payload, cur, len(payload))
        if cur is None or cur + 4 > len(payload):
            return "", []
        if not host:
            host = name or ""
        cur += 4                 # QTYPE + QCLASS
    records = []
    for _ in range(min(an, 128)):
        _name, cur = _dns_name(payload, cur, len(payload))
        if cur is None or cur + 10 > len(payload):
            break
        rtype = (payload[cur] << 8) | payload[cur + 1]
        rclass = (payload[cur + 2] << 8) | payload[cur + 3]
        ttl = int.from_bytes(payload[cur + 4:cur + 8], "big")
        rdlen = (payload[cur + 8] << 8) | payload[cur + 9]
        cur += 10
        if cur + rdlen > len(payload):
            break
        if rtype == 1 and rclass == 1 and rdlen == 4:
            records.append((payload[cur:cur + 4], ttl))
        cur += rdlen
    return (host, records) if host else ("", [])


class DnsHostCache:
    """DNS 响应侦听得到的 IP→域名 TTL 缓存（仅内存、有界、纯逻辑）。"""

    def __init__(self, clock=None, max_entries=DNS_CACHE_MAX):
        self._clock = clock or time.monotonic
        self._max = max_entries
        self._map = {}           # IPv4 字节 -> (域名, 到期时刻)
        self._learned = 0

    def _purge(self, now):
        for ip in [k for k, v in self._map.items() if v[1] <= now]:
            self._map.pop(ip, None)

    def learn(self, ip, host, ttl, now=None):
        now = self._clock() if now is None else now
        host = str(host or "").strip().lower().rstrip(".")
        if not ip or len(ip) != 4 or not host or len(host) > DNS_NAME_MAX or self._max <= 0:
            return False
        self._purge(now)
        if len(self._map) >= self._max and ip not in self._map:
            oldest = min(self._map, key=lambda k: self._map[k][1])
            self._map.pop(oldest, None)
        if len(self._map) >= self._max and ip not in self._map:
            return False
        ttl = max(DNS_TTL_MIN, min(DNS_TTL_MAX, float(ttl)))
        self._map[bytes(ip)] = (host, now + ttl)
        self._learned += 1
        return True

    def lookup(self, ip, now=None):
        now = self._clock() if now is None else now
        entry = self._map.get(bytes(ip))
        if entry is None:
            return ""
        host, expires = entry
        if expires <= now:
            self._map.pop(bytes(ip), None)
            return ""
        return host

    def clear(self):
        self._map.clear()
        self._learned = 0

    def size(self, now=None):
        self._purge(self._clock() if now is None else now)
        return len(self._map)

    @property
    def learned(self):
        return self._learned


_FAULT_EVENT = {"reject": "reject", "timeout": "timeout",
                "disconnect": "disconnect", "dns_drop": "dns"}
_FAULT_MSG = {"reject": "TUN 模拟拒连（RST/丢包）：",
              "timeout": "TUN 模拟黑洞（无响应）：",
              "disconnect": "TUN 模拟断连：",
              "dns_drop": "TUN 模拟 DNS 故障："}


def _zero_stats():
    return dict.fromkeys(_STAT_KEYS, 0)


class TunEngine:
    """包级损伤状态机（纯逻辑，无驱动依赖，可用假时钟/假随机单测）。

    所有入口都在同一把可重入锁内：抓包线程调 `feed` + `pop_due`，发送线程
    调 `pop_due` + `next_due`，两者并发安全。
    """

    def __init__(self, clock=None, rng=None):
        self._clock = clock or time.monotonic
        self._rng = rng or random
        self._lock = threading.RLock()
        self._heap = []                 # (due, seq, data, addr, payload_len, dir)
        self._seq = 0
        self._queued_bytes = 0
        self._held = {}                 # flow_key -> (due, seq, data, addr, plen, dir, deadline)
        self._flows = {}                # flow_key -> {"action": str|None, "rst": bool, "last": float}
        # 命中规则的流绑定 profile（flow_key -> [last, profile]）：避免改规则或 DNS
        # 缓存刷新导致在途连接中途变参（与代理模式首包选定 prof_override 同口径）。
        self._rule_flows = {}
        self._loss = {"up": LossState(), "down": LossState()}
        self._bucket_up = TunBucket()
        self._bucket_down = TunBucket()
        self._dns = DnsHostCache(clock=self._clock)
        self._rule_enabled = None       # 注入点：默认看 wn_rules.RULES
        self._rule_match = None         # 注入点：默认 wn_rules.match_profile
        self._stats = _zero_stats()

    # ---- 按域名/端口规则（DNS 侦听） ---------------------------------
    def _rules_active(self):
        if self._rule_enabled is not None:
            return bool(self._rule_enabled())
        return bool(wn_rules.RULES)

    def _snoop_dns(self, pkt, direction, now):
        """从下行 UDP 53 的 DNS 响应侦听 A 记录，建立 IP→域名映射。"""
        if direction != "down" or pkt.proto != 17 or pkt.sport != 53:
            return
        ihl = (pkt.raw[0] & 0x0F) * 4
        payload = pkt.raw[ihl + 8:pkt.total_len]
        host, answers = parse_dns_a_records(payload)
        if not host:
            return
        for ip, ttl in answers:
            if self._dns.learn(ip, host, ttl, now):
                self._stats["dns_learned"] += 1

    def _rule_profile(self, pkt, direction, now):
        """按侦听得到的域名 + 端口查规则 profile；未命中返回 None。"""
        if not self._rules_active():
            return None
        ip, port = ((pkt.dst, pkt.dport) if direction == "up"
                    else (pkt.src, pkt.sport))
        host = self._dns.lookup(ip, now)
        if not host:
            return None
        match = self._rule_match or wn_rules.match_profile
        return match(host, port)

    # ---- 入站 ----------------------------------------------------------
    def feed(self, data, outbound, addr=b"", now=None):
        """处理一个捕获到的 IPv4 包（结果进入内部到期队列，由 pop_due 取出）。"""
        with self._lock:
            now = self._clock() if now is None else now
            direction = "up" if outbound else "down"
            self._stats["packets_" + direction] += 1
            pkt = parse_ipv4(data)
            if pkt is None:
                self._stats["malformed"] += 1
                self._push(now, data, addr, 0, direction)
                return
            if not G.gate_open:
                self._stats["dropped_gate"] += 1
                return
            if self._rules_active():
                self._snoop_dns(pkt, direction, now)
            key = pkt.flow_key()
            rule_prof = None
            if key is not None:
                bound = self._rule_flows.get(key)
                if bound is not None and now - bound[0] <= FLOW_IDLE_SEC:
                    bound[0] = now
                    rule_prof = bound[1]
                elif self._rules_active():
                    rp = self._rule_profile(pkt, direction, now)
                    if rp is not None:
                        rule_prof = dict(rp)
                        self._rule_flows[key] = [now, rule_prof]
                        self._expire_rule_flows(now)
            elif self._rules_active():
                rule_prof = self._rule_profile(pkt, direction, now)
            prof = rule_prof if rule_prof is not None else G.profile
            if rule_prof is not None:
                self._stats["rule_hits"] += 1
            if not has_limits(prof):
                self._push(now, data, addr, pkt.payload_len, direction)
                return
            action = None
            if key is not None:
                action = self._flow_action(key, pkt, prof, now)
            if action in ("reject", "disconnect"):
                entry = self._flows.get(key)
                if entry is not None and not entry["rst"] and pkt.proto == 6:
                    rst = build_tcp_rst(pkt)
                    if rst:
                        entry["rst"] = True
                        self._stats["resets"] += 1
                        self._push(now, rst, flip_outbound(addr), 0, direction)
                self._stats["dropped_fault"] += 1
                return
            if action in ("timeout", "dns_drop"):
                self._stats["dropped_fault"] += 1
                return
            # 丢包：TUN 层是真丢包（TCP 会重传），与代理层的「停顿」语义不同
            if self._loss[direction].hit(
                    loss_rate(prof, direction),
                    prof.get("loss_burst_len", 1), G.gen,
                    prof.get("loss_gap_len", 0)):
                G.loss_hits.append(time.monotonic())
                self._stats["dropped_loss"] += 1
                return
            # 闭环 RTT：TCP 上行载荷进入损伤管道时打点（每流一个在途计时），
            # 对应下行响应在 pop_due 真正交付客户端时结算，含上下行注入延迟。
            if direction == "up" and pkt.proto == 6 and pkt.payload_len and key is not None:
                entry = self._flows.get(key)
                if entry is not None and entry.get("rtt_start") is None:
                    entry["rtt_start"] = now
            rate_key = "up_kbps" if direction == "up" else "down_kbps"
            bucket = self._bucket_up if direction == "up" else self._bucket_down
            bucket.sync(prof.get(rate_key, 0))
            bw_delay = bucket.debit(len(data), now)
            lat = _latency_delay(prof, direction)
            due = now + lat + bw_delay
            if lat > 0 or bw_delay > 0:
                self._stats["delayed"] += 1
            rp = prof.get("reorder_pct", 0) or 0
            do_reorder = bool(rp and key is not None
                              and self._rng.random() * 100 < rp and key not in self._held)
            if do_reorder:
                due += reorder_extra_delay(prof)
            if do_reorder:
                if len(self._held) >= MAX_HELD:
                    self._release_oldest_held()
                self._stats["reordered"] += 1
                self._held[key] = (due, self._next_seq(), data, addr,
                                   pkt.payload_len, direction, now + HOLD_SEC)
                return
            self._push(due, data, addr, pkt.payload_len, direction)
            if key is not None and key in self._held:
                hdue, _hseq, hdata, haddr, hplen, hdir, _deadline = self._held.pop(key)
                self._push(max(hdue, due + 0.001), hdata, haddr, hplen, hdir)

    def _next_seq(self):
        self._seq += 1
        return self._seq

    def _flow_action(self, key, pkt, prof, now):
        entry = self._flows.get(key)
        if entry is None:
            if len(self._flows) >= MAX_FLOWS:
                self._expire_flows(now)
            entry = {"action": None, "rst": False, "last": now, "rtt_start": None}
            self._flows[key] = entry
            self._stats["flows"] += 1
            entry["action"] = self._sample_fault(pkt, prof)
            if entry["action"]:
                log_event(_FAULT_EVENT[entry["action"]],
                          _FAULT_MSG[entry["action"]] + pkt.label())
        else:
            entry["last"] = now
        return entry["action"]

    def _sample_fault(self, pkt, prof):
        def hit(name):
            pct = prof.get(name, 0) or 0
            return pct > 0 and self._rng.random() * 100 < pct
        if hit("reject_pct"):
            return "reject"
        if hit("timeout_pct"):
            return "timeout"
        if hit("disconnect_pct"):
            return "disconnect"
        if pkt.is_dns() and hit("dns_fail_pct"):
            return "dns_drop"
        return None

    def _expire_rule_flows(self, now):
        old = [k for k, v in self._rule_flows.items()
               if now - v[0] > FLOW_IDLE_SEC]
        for k in old:
            self._rule_flows.pop(k, None)
        while len(self._rule_flows) >= MAX_FLOWS:
            oldest = min(self._rule_flows, key=lambda k: self._rule_flows[k][0])
            self._rule_flows.pop(oldest, None)

    def _expire_flows(self, now):
        old = [k for k, v in self._flows.items()
               if now - v["last"] > FLOW_IDLE_SEC]
        for k in old:
            self._flows.pop(k, None)
        while len(self._flows) >= MAX_FLOWS:
            k = min(self._flows, key=lambda x: self._flows[x]["last"])
            self._flows.pop(k, None)
        self._expire_rule_flows(now)

    # ---- 到期队列 ------------------------------------------------------
    def _push(self, due, data, addr, payload_len, direction):
        if (len(self._heap) >= MAX_QUEUE_PACKETS
                or self._queued_bytes + len(data) > MAX_QUEUE_BYTES):
            self._stats["dropped_queue"] += 1
            return
        heapq.heappush(self._heap, (due, self._next_seq(), data, addr,
                                    payload_len, direction))
        self._queued_bytes += len(data)

    def _release_oldest_held(self):
        if not self._held:
            return
        key = min(self._held, key=lambda k: self._held[k][6])
        due, _seq, data, addr, plen, direction, deadline = self._held.pop(key)
        self._push(max(due, deadline), data, addr, plen, direction)

    def _release_expired_held(self, now):
        for key in list(self._held):
            entry = self._held.get(key)
            if entry is None:
                continue
            due, _seq, data, addr, plen, direction, deadline = entry
            if max(due, deadline) <= now:
                self._held.pop(key, None)
                self._stats["held_released"] += 1
                self._push(max(due, deadline), data, addr, plen, direction)

    def pop_due(self, now=None):
        """取出所有已到期（due <= now）的包，返回 [(data, addr), ...]。"""
        with self._lock:
            now = self._clock() if now is None else now
            self._release_expired_held(now)
            out = []
            while self._heap and self._heap[0][0] <= now:
                _due, _seq, data, addr, plen, direction = heapq.heappop(self._heap)
                self._queued_bytes -= len(data)
                self._stats["packets_sent"] += 1
                if plen:
                    self._stats["bytes_" + direction] += plen
                    if direction == "up":
                        G.bytes_up += plen
                    else:
                        G.bytes_down += plen
                        S.sample_down_bytes()
                        if self._flows:
                            dpkt = parse_ipv4(data)
                            dkey = dpkt.flow_key() if dpkt is not None else None
                            entry = self._flows.get(dkey) if dkey is not None else None
                            if entry is not None and entry.get("rtt_start") is not None:
                                start = entry["rtt_start"]
                                entry["rtt_start"] = None
                                G.rtt_samples.append(
                                    (time.monotonic(), max(0.0, (now - start) * 1000.0)))
                out.append((data, addr))
            return out

    def next_due(self):
        """最近一个包的到期时刻（无包返回 None），供发送线程定时等待。"""
        with self._lock:
            cand = self._heap[0][0] if self._heap else None
            for due, _seq, _data, _addr, _plen, _dir, deadline in self._held.values():
                t = due if due > deadline else deadline
                if cand is None or t < cand:
                    cand = t
            return cand

    def stats(self):
        with self._lock:
            d = dict(self._stats)
            d["queue_bytes"] = self._queued_bytes
            d["queue_packets"] = len(self._heap) + len(self._held)
            d["flows_tracked"] = len(self._flows)
            return d


class TunRunner:
    """抓包线程 + 定时发送线程；后端只要实现 recv/send/shutdown/close。"""

    def __init__(self, backend, engine=None):
        self.backend = backend
        self.engine = engine or TunEngine()
        self._stop = threading.Event()
        self._cond = threading.Condition()
        self._send_lock = threading.Lock()
        self._threads = []
        self.error = None
        self.active = False

    def start(self):
        self.active = True
        t_recv = threading.Thread(target=self._recv_loop, name="wn-tun-recv",
                                  daemon=True)
        t_send = threading.Thread(target=self._send_loop, name="wn-tun-send",
                                  daemon=True)
        self._threads = [t_recv, t_send]
        t_recv.start()
        t_send.start()
        return self

    def _send_many(self, items):
        for data, addr in items:
            with self._send_lock:
                try:
                    self.backend.send(data, addr)
                except Exception as exc:
                    self._fail(exc)
                    return

    def _recv_loop(self):
        try:
            while not self._stop.is_set():
                item = self.backend.recv()
                if item is None:
                    break
                data, addr, outbound = item
                now = time.monotonic()
                self.engine.feed(data, outbound, addr, now)
                self._send_many(self.engine.pop_due(now))
                with self._cond:
                    self._cond.notify()
        except Exception as exc:
            if not self._stop.is_set():
                self._fail(exc)
        finally:
            self._stop.set()
            with self._cond:
                self._cond.notify_all()

    def _send_loop(self):
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                self._send_many(self.engine.pop_due(now))
                nxt = self.engine.next_due()
                with self._cond:
                    if self._stop.is_set():
                        break
                    if nxt is None:
                        self._cond.wait(0.1)
                    else:
                        wait = max(0.0, min(nxt - time.monotonic(), 0.1))
                        if wait > 0:
                            self._cond.wait(wait)
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc):
        if self.error is None:
            self.error = exc
        self.active = False
        self._stop.set()
        try:
            self.backend.shutdown()
        except Exception:
            pass
        with self._cond:
            self._cond.notify_all()

    def stop(self, timeout=2.0):
        self._stop.set()
        try:
            self.backend.shutdown()
        except Exception:
            pass
        with self._cond:
            self._cond.notify_all()
        for t in self._threads:
            t.join(timeout)
        self.active = False
        try:
            self.backend.close()
        except Exception:
            pass


class WinDivertBackend:
    """WinDivert 2.2 的 ctypes 后端（只做最小 I/O，损伤全在 TunEngine）。"""

    def __init__(self, dll_path, filter_str):
        self.dll_path = str(dll_path)
        self.filter_str = filter_str
        self._dll = None
        self._recv_h = None
        self._send_h = None
        self._buf = None
        self._addr = None

    def open(self):
        dll = ctypes.WinDLL(self.dll_path, use_last_error=True)
        dll.WinDivertOpen.argtypes = [ctypes.c_char_p, ctypes.c_int,
                                      ctypes.c_int16, ctypes.c_uint64]
        dll.WinDivertOpen.restype = ctypes.c_void_p
        dll.WinDivertRecv.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_uint, ctypes.POINTER(ctypes.c_uint),
                                      ctypes.c_void_p]
        dll.WinDivertRecv.restype = ctypes.c_int
        dll.WinDivertSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_uint, ctypes.POINTER(ctypes.c_uint),
                                      ctypes.c_void_p]
        dll.WinDivertSend.restype = ctypes.c_int
        dll.WinDivertShutdown.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.WinDivertShutdown.restype = ctypes.c_int
        dll.WinDivertClose.argtypes = [ctypes.c_void_p]
        dll.WinDivertClose.restype = ctypes.c_int
        self._dll = dll
        invalid = ctypes.c_void_p(-1).value
        h = dll.WinDivertOpen(self.filter_str.encode("utf-8"),
                              WIN_DIVERT_LAYER_NETWORK, 0, 0)
        if h is None or h == 0 or h == invalid:
            raise OSError(self._open_error("WinDivertOpen"))
        self._recv_h = h
        sh = dll.WinDivertOpen(b"false", WIN_DIVERT_LAYER_NETWORK, 0,
                               WIN_DIVERT_FLAG_SEND_ONLY)
        if sh is None or sh == 0 or sh == invalid:
            err = self._open_error("WinDivertOpen(send)")
            self.close()
            raise OSError(err)
        self._send_h = sh
        self._buf = ctypes.create_string_buffer(WIN_DIVERT_MTU_MAX)
        self._addr = ctypes.create_string_buffer(WIN_DIVERT_ADDRESS_SIZE)
        return self

    def _open_error(self, what):
        code = 0
        try:
            code = ctypes.get_last_error()
        except Exception:
            pass
        hint = {
            5: "需要管理员权限",
            2: "找不到驱动文件",
            577: "驱动签名校验失败或被安全软件拦截",
        }.get(code, "驱动加载失败")
        return "%s 失败：%s（错误码 %d）" % (what, hint, code)

    def recv(self):
        recv_len = ctypes.c_uint(0)
        ok = self._dll.WinDivertRecv(
            self._recv_h, self._buf, WIN_DIVERT_MTU_MAX,
            ctypes.byref(recv_len), self._addr)
        if not ok:
            raise OSError("WinDivertRecv 失败（错误码 %d）" % ctypes.get_last_error())
        data = self._buf.raw[:recv_len.value]
        addr = self._addr.raw[:WIN_DIVERT_ADDRESS_SIZE]
        return data, addr, _addr_outbound(addr)

    def send(self, data, addr):
        if len(addr) < WIN_DIVERT_ADDRESS_SIZE:
            addr = bytes(addr) + b"\x00" * (WIN_DIVERT_ADDRESS_SIZE - len(addr))
        buf = ctypes.create_string_buffer(data, len(data))
        abuf = ctypes.create_string_buffer(addr, WIN_DIVERT_ADDRESS_SIZE)
        sent = ctypes.c_uint(0)
        ok = self._dll.WinDivertSend(
            self._send_h, buf, len(data), ctypes.byref(sent), abuf)
        if not ok:
            raise OSError("WinDivertSend 失败（错误码 %d）" % ctypes.get_last_error())

    def shutdown(self):
        if self._dll is None:
            return
        for h in (self._recv_h, self._send_h):
            if h:
                try:
                    self._dll.WinDivertShutdown(h, WIN_DIVERT_SHUTDOWN_BOTH)
                except Exception:
                    pass

    def close(self):
        dll = self._dll
        if dll is not None:
            for attr in ("_recv_h", "_send_h"):
                h = getattr(self, attr)
                if h:
                    try:
                        dll.WinDivertClose(h)
                    except Exception:
                        pass
                    setattr(self, attr, None)
        self._dll = None


# --------------------------------------------------------------------------
# 生命周期（模块级单实例）
# --------------------------------------------------------------------------

_state_lock = threading.RLock()
_runner = None
_engine = None
_last_stats = None
_last_reason = ""
_atexit_registered = False


def is_active():
    r = _runner
    return bool(r is not None and r.active)


def scope_note():
    return TUN_SCOPE_NOTE if is_active() else SCOPE_WIN


def enable(backend=None):
    """开启整机接管；返回状态字典（ok=False 时 reason 给出可执行的原因）。"""
    global _runner, _engine, _last_reason, _atexit_registered
    with _state_lock:
        if _runner is not None and _runner.active:
            return status()
        if backend is None:
            info = probe()
            if not info.get("ok"):
                _last_reason = info.get("reason") or "当前环境不支持整机接管"
                log_event("error", "整机接管（TUN）不可用：" + _last_reason)
                return status(ok=False, reason=_last_reason)
            try:
                backend = WinDivertBackend(info["dll"], build_filter(G.proxy_port))
                backend.open()
            except Exception as exc:
                _last_reason = "WinDivert 初始化失败：%s" % (exc,)
                log_event("error", "整机接管（TUN）开启失败：" + _last_reason)
                return status(ok=False, reason=_last_reason)
        else:
            try:
                opener = getattr(backend, "open", None)
                if opener is not None:
                    opener()
            except Exception as exc:
                _last_reason = "TUN 后端初始化失败：%s" % (exc,)
                log_event("error", "整机接管（TUN）开启失败：" + _last_reason)
                return status(ok=False, reason=_last_reason)
        engine = TunEngine()
        runner = TunRunner(backend, engine).start()
        _runner, _engine, _last_reason = runner, engine, ""
        if not _atexit_registered:
            _atexit_registered = True
            atexit.register(_shutdown_at_exit)
        log_event("config", "整机接管（TUN）已开启：IPv4 TCP/UDP/ICMP（IPv6 不在范围内）")
        return status(ok=True)


def disable():
    """关闭整机接管；返回状态字典（保留最近一次统计供界面/报告查看）。"""
    global _runner, _engine, _last_stats
    with _state_lock:
        runner = _runner
        _runner = None
        if runner is None:
            return status(ok=True)
        try:
            _last_stats = runner.engine.stats()
        except Exception:
            pass
        _engine = None
    try:
        runner.stop()
    except Exception:
        pass
    log_event("config", "整机接管（TUN）已关闭")
    return status(ok=True)


def _shutdown_at_exit():
    try:
        if is_active():
            disable()
    except Exception:
        pass


def status(ok=None, reason=None):
    """整机接管状态快照（/api/tun、/api/status 与 GUI 共用）。"""
    with _state_lock:
        runner = _runner
        active = bool(runner is not None and runner.active)
        engine = _engine
    if active and engine is not None:
        stats = engine.stats()
    elif _last_stats is not None:
        stats = dict(_last_stats)
    else:
        stats = _zero_stats()
    if active:
        info_ok, info_reason = True, ""
    else:
        info = probe()
        info_ok = bool(info.get("ok"))
        info_reason = info.get("reason") or ""
    why = ""
    if not active:
        why = _last_reason or info_reason if reason is None else reason
    return {
        "ok": active if ok is None else bool(ok),
        "available": info_ok,
        "active": active,
        "reason": why,
        "backend": "windivert" if active else "",
        "filter": build_filter(G.proxy_port) if active else "",
        "stats": stats,
        "scope_note": TUN_SCOPE_NOTE if active else SCOPE_WIN,
    }
