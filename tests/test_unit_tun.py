# -*- coding: utf-8 -*-
"""Windows 整机接管（P0-1）纯逻辑用例：包解析、损伤引擎、后端与生命周期。

真机的 WinDivert 驱动路径本机不能验证（非管理员且官方包下载失败），这里用
**构造的 IPv4 字节**与假后端把「算法层」钉住：解析器读到的字段、RST 的
校验和、令牌桶/丢包/乱序/流故障的计数与时序、队列上限、线程启停。
真实驱动 I/O 另由 docs/verification.md 明确标为未验证，不算通过。
"""
import ctypes
import struct
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

import weaknet as W
import wn_tun as Tun

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import fetch_windivert as FW  # noqa: E402

pytestmark = pytest.mark.unit

SRC = bytes((192, 168, 1, 10))
DST = bytes((203, 0, 113, 7))


@pytest.fixture(autouse=True)
def _tun_state(monkeypatch):
    """TUN 是模块级单例，进入/退出都关掉，别把激活态泄漏给后面的用例。"""
    Tun.disable()
    prof = dict(W.G.profile)
    fields = ("gate_open", "gen", "bytes_up", "bytes_down")
    saved = {k: getattr(W.G, k) for k in fields}
    W.G.bytes_up = 0
    W.G.bytes_down = 0
    monkeypatch.setenv("WEAKNET_WINDIVERT_DIR", "")
    yield
    Tun.disable()
    W.G.profile.clear()
    W.G.profile.update(prof)
    for k, v in saved.items():
        setattr(W.G, k, v)


def _set_profile(**kw):
    prof = W.G.profile
    prof.clear()
    prof.update(W.default_profile())
    prof.update(kw)
    W.G.gate_open = True
    W.G.gen = 0


def _pkt(proto, payload, src=SRC, dst=DST, ident=0x1234, frag=0):
    total = 20 + len(payload)
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, ident, frag, 64, proto,
                      0, bytes(src), bytes(dst))
    return hdr + bytes(payload)


def _tcp(sport=12345, dport=80, payload=b"", seq=1000, ack=0, flags=0x02):
    return struct.pack("!HHIIBBHHH", sport, dport, seq, ack, 5 << 4, flags,
                       0, 0, 0) + bytes(payload)


def _udp(sport=50000, dport=53, payload=b"query"):
    return struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + bytes(payload)


def _addr(outbound=False, size=80):
    flags = 1 << 17 if outbound else 0
    b = bytearray(size)
    b[8:12] = flags.to_bytes(4, "little")
    return bytes(b)


def _fold(data):
    """RFC 1071：校验和合法时，连校验和一起求反码和应为 0xFFFF。"""
    if len(data) & 1:
        data = bytes(data) + b"\x00"
    total = sum((data[i] << 8) | data[i + 1] for i in range(0, len(data), 2))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return total


class _Rng:
    def __init__(self, value=0.0):
        self.value = value

    def random(self):
        return self.value


class _FakeBackend:
    """只读一次就返回 None；send 记录调用；shutdown 叫醒 recv 线程。"""

    def __init__(self, items=(), fail_recv=None, fail_open=None):
        self.items = list(items)
        self.sent = []
        self.closed = False
        self.shutdowns = 0
        self.opened = 0
        self.fail_recv = fail_recv
        self.fail_open = fail_open
        self._stop = threading.Event()

    def open(self):
        self.opened += 1
        if self.fail_open is not None:
            raise self.fail_open

    def recv(self):
        if self.fail_recv is not None:
            raise self.fail_recv
        if self.items:
            return self.items.pop(0)
        # 不能收到一项就返回 None：那会让 recv 线程先退出并 set stop，
        # 发送线程还没等到 30ms 的到期时间就被叫醒，测不出「按点投递」。
        while not self._stop.is_set():
            self._stop.wait(0.01)
        return None

    def send(self, data, addr):
        self.sent.append((bytes(data), bytes(addr)))

    def shutdown(self):
        self.shutdowns += 1
        self._stop.set()

    def close(self):
        self.closed = True
        self._stop.set()


# ---------------------------------------------------------------- 解析与构造

def test_parse_ipv4_tcp_fields_and_flow_key():
    raw = _pkt(6, _tcp(payload=b"body", flags=0x18, seq=700, ack=900))
    p = Tun.parse_ipv4(raw)
    assert p is not None
    assert p.proto == 6
    assert p.src == SRC and p.dst == DST
    assert (p.sport, p.dport) == (12345, 80)
    assert (p.seq, p.ack, p.flags) == (700, 900, 0x18)
    assert p.payload_len == 4
    assert p.total_len == 44
    assert p.flow_key() == (6, (SRC, 12345), (DST, 80))
    # 反向包归同一条流（故障抽样只判一次，双向都要受影响）
    back = Tun.parse_ipv4(_pkt(6, _tcp(sport=80, dport=12345), src=DST, dst=SRC))
    assert back.flow_key() == p.flow_key()


def test_parse_ipv4_udp_icmp_and_fragment():
    udp = Tun.parse_ipv4(_pkt(17, _udp()))
    assert (udp.proto, udp.sport, udp.dport, udp.payload_len) == (17, 50000, 53, 5)
    assert udp.is_dns() is True
    icmp = Tun.parse_ipv4(_pkt(1, b"\x08\x00\x00\x00ping"))
    assert (icmp.proto, icmp.payload_len, icmp.flow_key()) == (1, 8, None)
    assert icmp.is_dns() is False
    frag = Tun.parse_ipv4(_pkt(6, b"\x00" * 8, frag=0x2001))
    assert frag.frag_offset == 1 and frag.flow_key() is None
    assert frag.payload_len == 8


def test_parse_ipv4_rejects_malformed():
    assert Tun.parse_ipv4(b"") is None
    assert Tun.parse_ipv4(b"\x00" * 19) is None
    assert Tun.parse_ipv4(b"\x60" + b"\x00" * 19) is None        # IPv6
    assert Tun.parse_ipv4(b"\x44" + b"\x00" * 19) is None        # IHL=16 < 20
    truncated = bytearray(_pkt(6, _tcp()))
    truncated[3] = 200                                            # total_len > 实收
    assert Tun.parse_ipv4(bytes(truncated)) is None
    assert Tun.parse_ipv4(_pkt(6, b"\x00" * 10)) is None          # TCP 头不完整
    assert Tun.parse_ipv4(_pkt(17, b"\x00" * 5)) is None          # UDP 头不完整


def test_build_tcp_rst_with_ack_uses_ack_as_seq():
    pkt = Tun.parse_ipv4(_pkt(6, _tcp(payload=b"hi", flags=0x10, ack=4242)))
    rst = Tun.build_tcp_rst(pkt)
    p = Tun.parse_ipv4(rst)
    assert p is not None
    assert p.src == DST and p.dst == SRC and p.proto == 6
    assert p.flags == 0x04 and p.seq == 4242
    tcp = rst[20:]
    pseudo = p.src + p.dst + struct.pack("!BBH", 0, 6, len(tcp))
    assert _fold(pseudo + tcp) == 0xFFFF          # RFC 1071：校验和自洽
    hdr = _fold(rst[:20])
    assert hdr == 0xFFFF


def test_build_tcp_rst_syn_without_ack_and_non_tcp():
    pkt = Tun.parse_ipv4(_pkt(6, _tcp(flags=0x02, seq=99, payload=b"abc")))
    p = Tun.parse_ipv4(Tun.build_tcp_rst(pkt))
    assert p.flags == 0x14 and p.seq == 0 and p.ack == 103
    assert Tun.build_tcp_rst(Tun.parse_ipv4(_pkt(17, _udp()))) == b""
    assert Tun.build_tcp_rst(None) == b""


def test_build_filter_excludes_proxy_port_both_directions():
    f = Tun.build_filter(8888)
    assert f == ("ip and not loopback and (tcp or udp or icmp) "
                 "and not (tcp and (tcp.SrcPort == 8888 or tcp.DstPort == 8888))")
    assert Tun.build_filter(0) == "ip and not loopback and (tcp or udp or icmp)"


def test_address_outbound_bit_and_flip():
    a = _addr(outbound=True)
    assert Tun._addr_outbound(a) is True
    flipped = Tun.flip_outbound(a)
    assert Tun._addr_outbound(flipped) is False
    assert flipped[8:12] == b"\x00\x00\x00\x00"
    assert (Tun._addr_outbound(b""), Tun.flip_outbound(b"")) == (False, b"")


# ---------------------------------------------------------------- 包级令牌桶

def test_bucket_rate_bytes_and_debt():
    b = Tun.TunBucket()
    b.sync(8)                     # 8 kbps = 1024 B/s，突发 0.25s = 256 B
    assert b.rate == 1024.0
    assert b.cap() == 256.0
    # 与代理侧 Bucket 同源口径：新桶 tokens=0，第一包按欠账等待
    assert b.debit(100, 0.0) == pytest.approx(100 / 1024)
    assert b.debit(100, 0.2) == 0.0       # 空闲 0.2s 补回 204.8 B
    assert b.debit(100, 0.2) == pytest.approx(95.2 / 1024)
    assert b.debit(10, 5.0) == 0.0        # 长时间空闲后重新充满
    b.sync(0)
    assert b.rate == 0.0 and b.debit(9999, 6.0) == 0.0


# ---------------------------------------------------------------- 损伤引擎

def test_engine_passthrough_without_limits():
    _set_profile()
    eng = Tun.TunEngine()
    raw = _pkt(6, _tcp(payload=b"x" * 10))
    eng.feed(raw, True, _addr(), now=1.0)
    assert eng.pop_due(1.0) == [(raw, _addr())]
    st = eng.stats()
    assert (st["packets_up"], st["packets_sent"], st["malformed"]) == (1, 1, 0)
    assert W.G.bytes_up == 10


def test_engine_malformed_packet_passes_unchanged():
    _set_profile(latency_down_ms=10)
    eng = Tun.TunEngine()
    eng.feed(b"\x00\x01\x02", False, b"", now=0.0)
    assert eng.pop_due(0.0) == [(b"\x00\x01\x02", b"")]
    assert eng.stats()["malformed"] == 1


def test_engine_gate_closed_drops_all():
    _set_profile(latency_down_ms=100)
    W.G.gate_open = False
    eng = Tun.TunEngine()
    eng.feed(_pkt(6, _tcp()), True, b"", now=0.0)
    assert eng.pop_due(10.0) == []
    assert eng.stats()["dropped_gate"] == 1


def test_engine_loss_is_a_real_drop_with_tcp_retransmit_semantics():
    _set_profile(loss_pct=100, loss_burst_len=1)
    eng = Tun.TunEngine()
    eng.feed(_pkt(6, _tcp()), True, b"", now=0.0)
    assert eng.pop_due(10.0) == []
    assert eng.stats()["dropped_loss"] == 1
    # 方向级丢包覆盖总丢包：上行 100% 时下行仍应通过
    _set_profile(loss_pct=0, loss_up_pct=100, loss_down_pct=0)
    eng = Tun.TunEngine()
    eng.feed(_pkt(6, _tcp()), True, b"", now=0.0)
    eng.feed(_pkt(6, _tcp()), False, b"", now=0.0)
    got = eng.pop_due(0.0)
    assert len(got) == 1 and eng.stats()["dropped_loss"] == 1


def test_engine_latency_holds_until_due():
    _set_profile(latency_down_ms=200, jitter_ms=0)
    eng = Tun.TunEngine()
    eng.feed(_pkt(6, _tcp()), False, b"", now=1.0)
    assert eng.pop_due(1.199) == []
    assert eng.next_due() == pytest.approx(1.2)
    assert len(eng.pop_due(1.2)) == 1
    assert eng.stats()["delayed"] == 1


def test_engine_rate_limit_queues_by_deficit():
    _set_profile(down_kbps=8)      # 1024 B/s，突发额度 256 B
    eng = Tun.TunEngine()
    pkt = _pkt(6, _tcp(payload=b"x" * 80))   # 100 B
    for _ in range(2):
        eng.feed(pkt, False, b"", now=0.0)
    assert eng.pop_due(0.11) == []
    assert len(eng.pop_due(0.12)) == 1      # 欠 120 B / 1024 B/s
    assert len(eng.pop_due(0.24)) == 1      # 第二包再欠 120 B
    assert eng.stats()["delayed"] == 2


def test_engine_reorder_holds_then_releases_by_next_packet():
    _set_profile(reorder_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    a = _pkt(6, _tcp(seq=1))
    b = _pkt(6, _tcp(seq=2))
    eng.feed(a, True, b"", now=0.0)
    assert eng.pop_due(0.0) == []
    eng.feed(b, True, b"", now=0.0)
    assert eng.pop_due(0.0) == [(b, b"")]
    assert eng.pop_due(0.001) == [(a, b"")]
    st = eng.stats()
    assert (st["reordered"], st["packets_sent"]) == (1, 2)


def test_engine_reorder_falls_back_to_hold_deadline():
    _set_profile(reorder_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    eng.feed(_pkt(6, _tcp()), True, b"", now=2.0)
    assert eng.pop_due(2.039) == []
    assert len(eng.pop_due(2.04)) == 1
    assert eng.stats()["held_released"] == 1


def test_engine_reject_sends_tcp_rst_once_per_flow():
    _set_profile(reject_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    addr = _addr(outbound=True)
    eng.feed(_pkt(6, _tcp(flags=0x10, ack=555)), True, addr, now=0.0)
    out = eng.pop_due(0.0)
    assert len(out) == 1
    rst, rst_addr = out[0]
    assert Tun._addr_outbound(rst_addr) is False
    assert Tun.parse_ipv4(rst).flags == 0x04
    eng.feed(_pkt(6, _tcp(seq=200)), True, addr, now=0.0)
    assert eng.pop_due(0.0) == []
    st = eng.stats()
    assert (st["resets"], st["dropped_fault"], st["flows"]) == (1, 2, 1)


def test_engine_timeout_and_dns_fault_drop_without_rst():
    _set_profile(timeout_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    eng.feed(_pkt(6, _tcp()), True, _addr(), now=0.0)
    assert eng.pop_due(0.0) == [] and eng.stats()["resets"] == 0
    _set_profile(dns_fail_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    eng.feed(_pkt(17, _udp()), True, _addr(), now=0.0)
    assert eng.pop_due(0.0) == []
    assert eng.stats()["dropped_fault"] == 1
    assert any(e.get("type") == "dns" for e in W.G.events)


def test_engine_disconnect_sends_rst_and_flow_limit_evicts(monkeypatch):
    monkeypatch.setattr(Tun, "MAX_FLOWS", 2)
    _set_profile(disconnect_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    for i in range(3):
        eng.feed(_pkt(6, _tcp(sport=1000 + i)), True, _addr(), now=float(i))
    assert eng.stats()["flows"] == 3
    assert len(eng._flows) == 2
    assert eng.stats()["resets"] == 3


def test_engine_queue_packets_and_bytes_cap(monkeypatch):
    monkeypatch.setattr(Tun, "MAX_QUEUE_PACKETS", 1)
    monkeypatch.setattr(Tun, "MAX_QUEUE_BYTES", 100000)
    _set_profile(latency_down_ms=500, jitter_ms=0)
    eng = Tun.TunEngine()
    eng.feed(_pkt(6, _tcp()), True, b"", now=0.0)
    eng.feed(_pkt(6, _tcp()), True, b"", now=0.0)
    assert eng.stats()["dropped_queue"] == 1
    assert eng.stats()["queue_packets"] == 1
    monkeypatch.setattr(Tun, "MAX_QUEUE_PACKETS", 4096)
    monkeypatch.setattr(Tun, "MAX_QUEUE_BYTES", 30)
    eng2 = Tun.TunEngine()
    eng2.feed(_pkt(6, _tcp()), True, b"", now=0.0)
    assert eng2.stats()["dropped_queue"] == 1


def test_engine_held_cap_releases_oldest(monkeypatch):
    monkeypatch.setattr(Tun, "MAX_HELD", 1)
    _set_profile(reorder_pct=100)
    eng = Tun.TunEngine(rng=_Rng(0.0))
    eng.feed(_pkt(6, _tcp(sport=1001)), True, b"", now=0.0)
    eng.feed(_pkt(6, _tcp(sport=1002)), True, b"", now=0.0)
    assert len(eng._held) == 1
    assert eng.stats()["reordered"] == 2
    assert len(eng.pop_due(1.0)) == 2


# ---------------------------------------------------------------- 线程与后端

def test_runner_feeds_engine_and_sends_on_time():
    _set_profile(latency_down_ms=30, jitter_ms=0)
    raw = _pkt(6, _tcp())
    backend = _FakeBackend([(raw, _addr(), False)])
    runner = Tun.TunRunner(backend).start()
    try:
        end = time.monotonic() + 3.0
        while not backend.sent and time.monotonic() < end:
            time.sleep(0.01)
        assert backend.sent and backend.sent[0][0] == raw
    finally:
        runner.stop()
    assert backend.closed is True and runner.active is False


def test_runner_records_backend_error_and_shuts_down():
    backend = _FakeBackend(fail_recv=RuntimeError("recv broken"))
    runner = Tun.TunRunner(backend).start()
    try:
        end = time.monotonic() + 3.0
        while runner.error is None and time.monotonic() < end:
            time.sleep(0.01)
        assert isinstance(runner.error, RuntimeError)
        assert runner.active is False and backend.shutdowns >= 1
    finally:
        runner.stop()


class _FakeFn:
    """可写 argtypes 的可调用替身：真 DLL 的函数指针允许挂属性，绑定方法不行。"""

    def __init__(self, fn):
        self.fn = fn

    def __call__(self, *args):
        return self.fn(*args)


class _FakeDll:
    def __init__(self, recv_data=b"payload"):
        self.recv_data = recv_data
        self.filters = []
        self.sent = []
        self.shutdowns = []
        self.closed = []
        self.handle = 10
        for name in ("WinDivertOpen", "WinDivertRecv", "WinDivertSend",
                     "WinDivertShutdown", "WinDivertClose"):
            setattr(self, name, _FakeFn(getattr(self, name)))

    def WinDivertOpen(self, filt, layer, priority, flags):
        self.filters.append(bytes(filt))
        self.handle += 1
        return self.handle

    def WinDivertRecv(self, h, buf, size, recv_len, addr):
        recv_len._obj.value = len(self.recv_data)
        buf[:len(self.recv_data)] = self.recv_data
        addr[8:12] = (1 << 17).to_bytes(4, "little")
        return 1

    def WinDivertSend(self, h, buf, size, sent, addr):
        self.sent.append((bytes(buf[:size]), bytes(addr[:80])))
        sent._obj.value = size
        return 1

    def WinDivertShutdown(self, h, how):
        self.shutdowns.append((h, how))
        return 1

    def WinDivertClose(self, h):
        self.closed.append(h)
        return 1


def test_windivert_backend_io_with_fake_dll(monkeypatch):
    dll = _FakeDll()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    backend = Tun.WinDivertBackend("nowhere.dll", "ip and tcp")
    backend.open()
    assert dll.filters == [b"ip and tcp", b"false"]
    data, addr, outbound = backend.recv()
    assert (data, outbound) == (b"payload", True)
    backend.send(b"out", addr[:12])
    sent_data, sent_addr = dll.sent[0]
    assert sent_data == b"out" and len(sent_addr) == 80
    backend.shutdown()
    assert dll.shutdowns == [(backend._recv_h, 3), (backend._send_h, 3)]
    backend.close()
    assert len(dll.closed) == 2


def test_windivert_backend_open_failure_closes_first_handle(monkeypatch):
    class _BadDll(_FakeDll):
        def WinDivertOpen(self, filt, layer, priority, flags):
            self.filters.append(bytes(filt))
            return 11 if flags == 0 else 0   # 收包句柄成功、发包句柄失败

    dll = _BadDll()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    backend = Tun.WinDivertBackend("nowhere.dll", "filter")
    with pytest.raises(OSError):
        backend.open()
    assert dll.closed == [11]


# ---------------------------------------------------------------- 探测与生命周期

def test_find_windivert_uses_env_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WEAKNET_WINDIVERT_DIR", str(tmp_path))
    (tmp_path / "WinDivert.dll").write_bytes(b"dll")
    (tmp_path / "WinDivert64.sys").write_bytes(b"sys")
    (tmp_path / "WinDivert32.sys").write_bytes(b"sys")
    info = Tun.find_windivert()
    assert info["ok"] is True and info["dll"].endswith("WinDivert.dll")
    assert info["sys"].endswith(".sys")
    (tmp_path / "WinDivert.dll").unlink()
    assert Tun.find_windivert()["ok"] is False


def test_probe_reports_reason_without_admin(tmp_path, monkeypatch):
    monkeypatch.setenv("WEAKNET_WINDIVERT_DIR", str(tmp_path))
    (tmp_path / "WinDivert.dll").write_bytes(b"dll")
    (tmp_path / "WinDivert64.sys").write_bytes(b"sys")
    (tmp_path / "WinDivert32.sys").write_bytes(b"sys")
    monkeypatch.setattr(Tun, "is_admin", lambda: False)
    info = Tun.probe()
    assert info["ok"] is False and info["admin"] is False
    assert "管理员" in info["reason"] or "仅支持 Windows" in info["reason"]


def test_probe_non_windows_branch(monkeypatch):
    monkeypatch.setattr(Tun.os, "name", "posix")
    info = Tun.probe()
    assert info["ok"] is False and info["reason"] == "整机接管（TUN）仅支持 Windows"


def test_enable_with_injected_backend_and_disable():
    backend = _FakeBackend()
    res = Tun.enable(backend=backend)
    assert res["ok"] is True and Tun.is_active() is True
    assert res["backend"] == "windivert"
    assert "WinDivertOpen" not in res["filter"]
    assert "整机接管（TUN）已开启" in Tun.scope_note()
    assert Tun.enable(backend=backend)["active"] is True
    assert backend.opened == 1                     # 重复开启不再开第二个后端
    st = Tun.disable()
    assert st["ok"] is True and Tun.is_active() is False
    assert backend.closed is True and backend.shutdowns >= 1
    assert "stats" in st and "queue_packets" in st["stats"]


def test_enable_fails_cleanly_when_probe_or_backend_fails():
    _set_profile()
    res = Tun.enable()
    assert res["ok"] is False and res["active"] is False
    assert res["reason"] and Tun.is_active() is False
    bad = _FakeBackend(fail_open=RuntimeError("dll missing"))
    res2 = Tun.enable(backend=bad)
    assert res2["ok"] is False and "TUN 后端初始化失败" in res2["reason"]


def test_status_is_json_ready_when_inactive():
    st = Tun.status()
    assert st["active"] is False and st["backend"] == ""
    assert st["filter"] == ""
    assert isinstance(st["stats"], dict) and "packets_up" in st["stats"]
    assert isinstance(st["available"], bool)
    assert W.SCOPE_WIN in st["scope_note"]


def test_frozen_driver_dirs_include_meipass_and_exe_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(Tun.sys, "frozen", True, raising=False)
    monkeypatch.setattr(Tun.sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(Tun.sys, "executable", str(tmp_path / "app" / "WeakNet.exe"),
                        raising=False)
    dirs = [str(p) for p in Tun._windivert_dirs()]
    assert str(tmp_path / "drivers" / "windivert") in dirs
    assert str(tmp_path / "app" / "windivert") in dirs


# ---------------------------------------------------------------- 驱动获取工具

def test_fetch_tool_uses_official_release_and_no_credentials():
    assert FW.VERSION == "2.2.2"
    assert FW.URL.endswith("WinDivert-2.2.2-A.zip")
    assert FW.URL.startswith("https://github.com/basil00/WinDivert/releases/download/")
    assert "token" not in FW.URL.lower()
    assert FW.arch_default() in ("x64", "x86")


def test_fetch_check_reports_missing_driver(tmp_path):
    ok, why = FW.check(tmp_path, "x64")
    assert ok is False and "WinDivert.dll" in why
    (tmp_path / "WinDivert.dll").write_bytes(b"dll")
    (tmp_path / "WinDivert64.sys").write_bytes(b"sys")
    assert FW.check(tmp_path, "x64")[0] is True


def test_fetch_unpacks_only_selected_arch_and_writes_source(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    zpath = out / "WinDivert-2.2.2-A.zip"
    with zipfile.ZipFile(str(zpath), "w") as z:
        z.writestr("WinDivert-2.2.2-A/x64/WinDivert.dll", b"dll64")
        z.writestr("WinDivert-2.2.2-A/x64/WinDivert64.sys", b"sys64")
        z.writestr("WinDivert-2.2.2-A/x86/WinDivert.dll", b"dll32")
        z.writestr("WinDivert-2.2.2-A/x86/WinDivert32.sys", b"sys32")
    monkeypatch.setattr(FW, "EXPECTED_SIZE", zpath.stat().st_size)
    ok, why = FW.fetch(dest=out, arch="x64")
    assert ok is True, why
    assert (out / "WinDivert.dll").read_bytes() == b"dll64"
    assert (out / "WinDivert64.sys").read_bytes() == b"sys64"
    assert not (out / "WinDivert32.sys").exists()
    src = (out / "SOURCE.txt").read_text(encoding="utf-8")
    assert FW.URL in src and "LGPLv3" in src
    # 给了错误摘要时必须拒绝，且不覆盖已解出的驱动
    bad, why = FW.fetch(dest=out, arch="x64", sha256="0" * 64)
    assert bad is False and "sha256 不匹配" in why
    assert (out / "WinDivert.dll").read_bytes() == b"dll64"


# ---------------------------------------------------------------- DNS 侦听与按域名规则

def _qname(host):
    out = bytearray()
    for label in host.split("."):
        out.append(len(label))
        out.extend(label.encode("ascii"))
    out.append(0)
    return bytes(out)


def _dns_response(host, ips, ttl=60, flags=0x8180):
    """构造一个 DNS A 响应体（问题 + 若干 A 记录，答案名用压缩指针）。"""
    body = bytearray(struct.pack("!HHHHHH", 0x1234, flags, 1, len(ips), 0, 0))
    body += _qname(host) + struct.pack("!HH", 1, 1)
    for ip in ips:
        body += struct.pack("!HHHIH", 0xC00C, 1, 1, ttl, 4) + bytes(ip)
    return bytes(body)


def test_dns_parser_reads_a_records_and_compressed_names():
    host, recs = Tun.parse_dns_a_records(_dns_response("api.example.com", [DST], ttl=120))
    assert host == "api.example.com"
    assert recs == [(DST, 120)]
    # 非响应 / 带错误码 / 截断 均安全返回空
    assert Tun.parse_dns_a_records(_dns_response("a.com", [DST], flags=0x0100)) == ("", [])
    assert Tun.parse_dns_a_records(_dns_response("a.com", [DST], flags=0x8183)) == ("", [])
    assert Tun.parse_dns_a_records(b"\x81\x80\x00") == ("", [])


def test_dns_cache_ttl_and_bounds():
    cache = Tun.DnsHostCache(clock=lambda: 10.0, max_entries=2)
    assert cache.learn(DST, "API.Example.COM.", 1, now=10.0) is True
    assert cache.lookup(DST, now=10.0) == "api.example.com"   # TTL 下限 5s
    assert cache.lookup(DST, now=14.9) == "api.example.com"
    assert cache.lookup(DST, now=15.0) == ""
    assert cache.learn(DST, "a.com", 60, now=10.0) is True
    assert cache.learn(bytes((1, 2, 3, 4)), "b.com", 60, now=10.0) is True
    assert cache.learn(bytes((5, 6, 7, 8)), "c.com", 60, now=10.0) is True
    assert cache.size(now=10.0) == 2
    assert cache.learn(bytes((1, 2, 3, 4)), "x.com", 60, now=10.0) is True
    assert cache.lookup(bytes((1, 2, 3, 4)), now=10.0) == "x.com"
    assert cache.learn(b"short", "d.com", 60, now=10.0) is False
    cache.clear()
    assert cache.size(now=10.0) == 0 and cache.learned == 0


def test_engine_snoops_dns_and_applies_rule_profile(monkeypatch):
    import wn_rules
    monkeypatch.setattr(wn_rules, "RULES", [
        {"match": "*.example.com", "port": None,
         "profile": dict(wn_rules.PARAM_DEFAULTS, latency_up_ms=250), "faults": {}},
    ])
    _set_profile(latency_up_ms=5)        # 全局 5ms，规则 250ms
    eng = Tun.TunEngine()
    dns = _pkt(17, _udp(sport=53, dport=54321,
                        payload=_dns_response("api.example.com", [DST], ttl=60)),
               src=bytes((8, 8, 8, 8)), dst=SRC)
    eng.feed(dns, False, _addr(), now=0.0)
    assert eng.pop_due(0.0) == [(dns, _addr())]     # DNS 响应下行无延迟
    assert eng.stats()["dns_learned"] == 1

    # 命中规则的出站包：按规则 250ms 延迟，而非全局 5ms
    out_pkt = _pkt(6, _tcp(sport=54321, dport=443, payload=b"hello"), src=SRC, dst=DST)
    eng.feed(out_pkt, True, _addr(True), now=1.0)
    assert eng.pop_due(1.0) == []
    assert len(eng.pop_due(1.251)) == 1
    assert eng.stats()["rule_hits"] == 1

    # 未命中的目标 IP 仍走全局 5ms
    other = bytes((198, 51, 100, 7))
    p2 = _pkt(6, _tcp(sport=54322, dport=443, payload=b"hi"), src=SRC, dst=other)
    eng.feed(p2, True, _addr(True), now=2.0)
    assert eng.pop_due(2.0) == []
    assert len(eng.pop_due(2.006)) == 1


def test_engine_rule_applies_to_udp_quic_and_faults(monkeypatch):
    import wn_rules
    monkeypatch.setattr(wn_rules, "RULES", [
        {"match": "quic.example.com", "port": 443,
         "profile": dict(wn_rules.PARAM_DEFAULTS, reject_pct=100), "faults": {}},
    ])
    _set_profile()
    eng = Tun.TunEngine(rng=_Rng(0.0))
    dns = _pkt(17, _udp(sport=53, dport=54000,
                        payload=_dns_response("quic.example.com", [DST], ttl=60)),
               src=bytes((8, 8, 8, 8)), dst=SRC)
    eng.feed(dns, False, _addr(), now=0.0)
    assert eng.pop_due(0.0) == [(dns, _addr())]
    # UDP/QUIC 443 命中规则的拒连故障（包层无 TCP RST，直接丢包并计数）
    quic = _pkt(17, _udp(sport=54000, dport=443, payload=b"quic"), src=SRC, dst=DST)
    eng.feed(quic, True, _addr(True), now=1.0)
    assert eng.pop_due(1.0) == [] and eng.stats()["dropped_fault"] == 1


def test_engine_without_rules_keeps_global_behavior(monkeypatch):
    import wn_rules
    monkeypatch.setattr(wn_rules, "RULES", [])
    _set_profile(latency_down_ms=50)
    eng = Tun.TunEngine()
    dns = _pkt(17, _udp(sport=53, dport=54321,
                        payload=_dns_response("api.example.com", [DST], ttl=60)),
               src=bytes((8, 8, 8, 8)), dst=SRC)
    eng.feed(dns, False, _addr(), now=0.0)
    assert eng.stats()["dns_learned"] == 0 and eng.stats()["rule_hits"] == 0
    assert len(eng.pop_due(0.05)) == 1


def test_dns_parser_defensive_branches():
    """畸形 DNS 报文（越界指针 / 环路 / 空标签 / 截断）一律安全返回。"""
    assert Tun._dns_name(b"\x00", 1, 1) == (None, None)
    assert Tun._dns_name(b"\xc0\x00", 0, 2) == (None, None)       # 指向自身成环
    assert Tun._dns_name(b"\xc0\x0c", 0, 2) == (None, None)       # 指针越界
    assert Tun._dns_name(b"\x03a\x00b", 0, 5) == (None, None)     # 标签内含 NUL
    assert Tun._dns_name(b"\x40", 0, 1) == (None, None)           # 非法标签类型
    assert Tun._dns_name(b"\x00", 0, 1) == (None, None)           # 空域名拒绝
    # 问题段截断 / 答案段截断 / 非 A 记录均可安全解析
    assert Tun.parse_dns_a_records(b"\x81\x80\x00\x01\x00\x01" + b"\x00" * 10) == ("", [])
    cname = (struct.pack("!HHHHHH", 1, 0x8180, 1, 1, 0, 0)
             + _qname("a.com") + struct.pack("!HH", 1, 1)
             + struct.pack("!HHHIH", 0xC00C, 5, 1, 60, 2) + b"\x00\x00")
    assert Tun.parse_dns_a_records(cname) == ("a.com", [])
    assert Tun.DnsHostCache(max_entries=0).learn(DST, "a.com", 60, now=0.0) is False


def test_engine_rule_matches_inbound_and_injected_toggle(monkeypatch):
    import wn_rules
    monkeypatch.setattr(wn_rules, "RULES", [])
    _set_profile()
    eng = Tun.TunEngine()
    eng._rule_enabled = lambda: True
    eng._rule_match = lambda host, port: (
        dict(wn_rules.PARAM_DEFAULTS, latency_down_ms=100)
        if host == "in.example.com" and port == 443 else None)
    eng._dns.learn(bytes((8, 8, 8, 8)), "in.example.com", 60, now=0.0)
    # 下行入站包按 pkt.src 匹配规则域名
    p = _pkt(6, _tcp(sport=443, dport=50000, payload=b"resp"),
             src=bytes((8, 8, 8, 8)), dst=SRC)
    eng.feed(p, False, _addr(), now=1.0)
    assert eng.pop_due(1.0) == []
    assert len(eng.pop_due(1.101)) == 1
    assert eng.stats()["rule_hits"] == 1
    # 未命中的域名不套用规则
    q = _pkt(6, _tcp(sport=443, dport=50001, payload=b"other"),
             src=DST, dst=SRC)
    eng.feed(q, False, _addr(), now=2.0)
    assert eng.pop_due(2.0) == [(q, _addr())]


def test_engine_rule_profile_bound_per_flow_not_recomputed_mid_flow(monkeypatch):
    """命中规则后在途流绑定首包 profile：中途改规则/删规则不影响该流，新流才用新规则。"""
    import wn_rules
    monkeypatch.setattr(wn_rules, "RULES", [])
    _set_profile()                      # 全局 0 延迟
    eng = Tun.TunEngine()
    eng._rule_enabled = lambda: True
    state = {"lat": 250, "on": True}

    def match(host, port):
        if state["on"] and host == "bind.example.com" and port == 443:
            return dict(wn_rules.PARAM_DEFAULTS,
                        latency_up_ms=state["lat"], latency_down_ms=state["lat"])
        return None

    eng._rule_match = match
    eng._dns.learn(DST, "bind.example.com", 60, now=0.0)

    # 首包命中规则 250ms → 绑定整条五元组（双向）
    p1 = _pkt(6, _tcp(sport=50000, dport=443, payload=b"1"), src=SRC, dst=DST)
    eng.feed(p1, True, _addr(True), now=1.0)
    assert eng.pop_due(1.20) == []
    assert len(eng.pop_due(1.26)) == 1

    # 中途规则改成 0 且随后整条删除；同一条流后续包仍按 250ms（含反向包）
    state["lat"] = 0
    p2 = _pkt(6, _tcp(sport=50000, dport=443, payload=b"2"), src=SRC, dst=DST)
    eng.feed(p2, True, _addr(True), now=2.0)
    assert eng.pop_due(2.10) == []
    assert len(eng.pop_due(2.251)) == 1

    state["on"] = False
    down_pkt = _pkt(6, _tcp(sport=443, dport=50000, payload=b"3"), src=DST, dst=SRC)
    eng.feed(down_pkt, False, _addr(), now=3.0)
    assert eng.pop_due(3.10) == []          # 反向包同样吃绑定的 250ms
    assert len(eng.pop_due(3.251)) == 1

    # 新流（新 sport）在规则删除后立即走全局直连
    p_new = _pkt(6, _tcp(sport=50001, dport=443, payload=b"4"), src=SRC, dst=DST)
    eng.feed(p_new, True, _addr(True), now=4.0)
    assert eng.pop_due(4.0) == [(p_new, _addr(True))]

    # 规则恢复新延迟 80ms：已绑定流不动、空闲过期后的流按新值
    state["on"], state["lat"] = True, 80
    p5 = _pkt(6, _tcp(sport=50000, dport=443, payload=b"5"), src=SRC, dst=DST)
    eng.feed(p5, True, _addr(True), now=5.0)
    assert eng.pop_due(5.05) == [] and len(eng.pop_due(5.251)) == 1
    p6 = _pkt(6, _tcp(sport=50000, dport=443, payload=b"6"), src=SRC, dst=DST)
    later = 10.0 + Tun.FLOW_IDLE_SEC
    eng.feed(p6, True, _addr(True), now=later)
    assert eng.pop_due(later + 0.08) != [] or eng.next_due() <= later + 0.081
