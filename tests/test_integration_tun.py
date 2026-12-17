# -*- coding: utf-8 -*-
"""整机接管（P0-1）的控制面 / 状态 / 报告链路用例。

用真实进程内引擎与真实控制口 socket 验证 `/api/tun`、状态快照、代理旁路，
但开启路径用**假后端**注入（本机非管理员、WinDivert 驱动不可用）：
验证的是「开关与联动语义」，不冒充真实驱动 I/O 已经跑过。
"""
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import report_gen as RG
import weaknet as W
import wn_tun as Tun
from _report_gen_support import base_payload
from support import HttpReader, send_plain

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _tun_off(monkeypatch):
    """TUN 单例跨用例必须关掉，否则「代理层是否重复注入」会随顺序变。"""
    Tun.disable()
    monkeypatch.setenv("WEAKNET_WINDIVERT_DIR", "")
    yield
    Tun.disable()


class _IdleBackend:
    def __init__(self):
        self.closed = False

    def recv(self):
        threading.Event().wait(0.02)
        return None

    def send(self, data, addr):
        pass

    def shutdown(self):
        pass

    def close(self):
        self.closed = True


def _plain_get(engine, origin, path="/small"):
    sock = socket.create_connection(engine.proxy, timeout=10)
    try:
        send_plain(sock, "GET", origin.url(path),
                   "%s:%d" % (origin.host, origin.port),
                   extra=("Connection: close",))
        return HttpReader(sock).response()
    finally:
        sock.close()


def test_tun_api_get_returns_status_shape(engine):
    r = engine.api.get("/api/tun")
    assert r.status == 200
    for key in ("ok", "active", "available", "reason", "backend", "filter",
                "stats", "scope_note"):
        assert key in r.body, key
    assert r.body["active"] is False
    assert isinstance(r.body["stats"], dict)


def test_tun_api_post_rejects_non_bool_and_disable_is_idempotent(engine):
    bad = engine.api.post("/api/tun", {"enable": "yes"})
    assert bad.status == 400
    assert engine.api.post("/api/tun", {"enable": False}).status == 200
    off = engine.api.post("/api/tun", {"enable": False})
    assert off.status == 200 and off.body["active"] is False
    assert engine.api.post("/api/tun", []).status == 400


def test_tun_api_enable_reports_reason_without_raising(engine, monkeypatch):
    monkeypatch.setattr(Tun, "is_admin", lambda: False)
    res = engine.api.post("/api/tun", {"enable": True})
    assert res.status == 200
    assert res.body["ok"] is False and res.body["active"] is False
    assert res.body["reason"]
    assert engine.api.get("/api/tun").body["active"] is False


def test_status_payload_exposes_tun_and_dynamic_scope(engine):
    st = engine.status()
    assert isinstance(st.get("tun"), dict)
    assert st["tun"]["active"] is False
    assert W.SCOPE_WIN in st["scope_note"]
    backend = _IdleBackend()
    Tun.enable(backend=backend)
    try:
        st2 = engine.status()
        assert st2["tun"]["active"] is True
        assert st2["tun"]["backend"] == "windivert"
        assert "整机接管（TUN）" in st2["scope_note"]
    finally:
        Tun.disable()
    assert backend.closed is True


def test_tun_active_makes_proxy_pass_through(engine, http_origin):
    """TUN 开启后代理层必须直通：否则同一连接被两层各削弱一次。"""
    engine.apply(reject_pct=100)                 # 没有旁路时这条连接必被拒
    backend = _IdleBackend()
    Tun.enable(backend=backend)
    try:
        status, _headers, body = _plain_get(engine, http_origin)
        assert status == 200
        assert b"weaknet-origin-small" in body
        st = engine.status()
        assert st["tun"]["active"] is True
    finally:
        Tun.disable()


def test_tun_toggle_via_api_uses_fake_backend_only_when_injected(engine):
    """GET 不会启动驱动；POST disable 也不该产生任何后端动作。"""
    before = engine.api.get("/api/tun").body
    assert before["active"] is False
    off = engine.api.post("/api/tun", {"enable": False})
    assert off.body["ok"] is True and off.body["active"] is False


def test_report_reflects_tun_scope_and_stats():
    tun = {"active": True, "backend": "windivert", "available": True,
           "reason": "", "filter": "ip and not loopback",
           "stats": {"packets_up": 12, "packets_down": 34, "packets_sent": 40,
                     "dropped_loss": 2, "dropped_queue": 1, "dropped_fault": 3,
                     "resets": 1, "dropped_gate": 0}}
    payload = base_payload(tun=tun, scope_note="整机接管（TUN）已开启")
    text = RG.build(payload, param_specs=[], param_notes={})
    assert "| 覆盖协议 | IPv4 TCP/UDP/ICMP 整机接管" in text
    assert "| 整机接管（TUN） | 已开启" in text
    assert "TUN 发包（上/下） | 12 / 34 包" in text
    assert "TUN 丢包 / 队列丢弃 / 流故障 / RST | 2 / 1 / 3 / 1" in text
    assert "丢包是**真实丢包**" in text

    off = RG.build(base_payload(tun={"active": False, "stats": {}}),
                   param_specs=[], param_notes={})
    assert "| 整机接管（TUN） | 未开启（代理模式） |" in off
    assert "TUN 发包（上/下）" not in off


def test_cli_help_exposes_tun_without_auth_prompt():
    """CLI 是产品入口之一：--tun 必须可见，且不得附加任何凭据参数。"""
    proc = subprocess.run([sys.executable, "weaknet.py", "--help"],
                          cwd=str(Path(W.__file__).resolve().parent),
                          capture_output=True, timeout=30)
    out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 0
    assert "--tun" in out
    assert "token" not in out.lower()
