# -*- coding: utf-8 -*-
"""按目标主机/端口规则（P1-5）与连接级故障（P2-9）的真实链路用例。

走真实代理 socket 与进程内引擎，验证规则命中/未命中、状态码 / RST / 半开 /
慢响应体在明文 HTTP 与 CONNECT 隧道两条路径上的实际表现。
"""
import socket
import time

import pytest

import wn_rules as R
from support import HttpReader, connect_via_proxy, send_plain

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clear_rules():
    R.set_rules([])
    try:
        yield
    finally:
        R.set_rules([])


def _set_rules(engine, rules):
    r = engine.api.post("/api/rules", {"rules": rules})
    assert r.status == 200, r.body


def _plain_get(engine, origin, path):
    sock = socket.create_connection(engine.proxy, timeout=15)
    try:
        reader = HttpReader(sock)
        send_plain(sock, "GET", origin.url(path),
                   "%s:%d" % (origin.host, origin.port),
                   extra=("Connection: close",))
        return reader.response()
    finally:
        sock.close()


def _raw_get(engine, origin):
    """发一条明文 GET，读到 EOF/错误为止，返回收到的全部字节。"""
    sock = socket.create_connection(engine.proxy, timeout=15)
    sock.settimeout(5)
    try:
        send_plain(sock, "GET", origin.url("/small"),
                   "%s:%d" % (origin.host, origin.port),
                   extra=("Connection: close",))
        buf = b""
        while True:
            try:
                part = sock.recv(4096)
            except (ConnectionResetError, socket.timeout, OSError):
                break
            if not part:
                break
            buf += part
        return buf
    finally:
        sock.close()


def test_rules_api_roundtrip_and_validation(engine):
    _set_rules(engine, [{"match": "*.example.com", "profile": {"down_kbps": 200},
                         "faults": {"status": 503}}])
    got = engine.api.get("/api/rules")
    assert got.status == 200 and len(got.body["rules"]) == 1
    assert got.body["rules"][0]["match"] == "*.example.com"
    bad = engine.api.post("/api/rules", {"rules": [{"match": "x"}]})
    assert bad.status == 400
    assert engine.api.post("/api/rules", {"rules": "x"}).status == 400
    # 任一条非法整批拒绝：原来那条有效规则保留
    bad2 = engine.api.post("/api/rules", {"rules": [
        {"match": "ok.test", "profile": {"down_kbps": 1}},
        {"match": "bad.test", "faults": {"nope": 1}}]})
    assert bad2.status == 400
    assert len(engine.api.get("/api/rules").body["rules"]) == 1
    assert engine.api.post("/api/rules", {"rules": []}).status == 200
    assert engine.api.get("/api/rules").body["rules"] == []


def test_rule_status_code_on_plain_http(engine, http_origin):
    _set_rules(engine, [{"match": "127.0.0.1", "port": http_origin.port,
                         "faults": {"status": 503}}])
    status, _h, body = _plain_get(engine, http_origin, "/small")
    assert status == 503 and body == b""


def test_rule_miss_keeps_normal_forwarding(engine, http_origin):
    _set_rules(engine, [{"match": "other.invalid", "faults": {"status": 503}}])
    status, _h, body = _plain_get(engine, http_origin, "/small")
    assert status == 200 and body == b"weaknet-origin-small"


def test_rule_profile_latency_applies_to_matched_host(engine, http_origin):
    t0 = time.monotonic()
    status, _h, body = _plain_get(engine, http_origin, "/small")
    fast = time.monotonic() - t0
    assert status == 200 and body == b"weaknet-origin-small"

    _set_rules(engine, [{"match": "127.0.0.1", "port": http_origin.port,
                         "profile": {"latency_down_ms": 250}}])
    t0 = time.monotonic()
    status, _h, body = _plain_get(engine, http_origin, "/small")
    slow = time.monotonic() - t0
    assert status == 200 and body == b"weaknet-origin-small"
    assert slow >= 0.2, "规则延迟没生效：%.2fs" % slow
    assert slow > fast + 0.1


def test_rule_slow_body_delays_plain_http_body(engine, http_origin):
    _set_rules(engine, [{"match": "127.0.0.1", "port": http_origin.port,
                         "faults": {"slow_body": {"ms": 80, "pct": 100}}}])
    t0 = time.monotonic()
    status, _h, body = _plain_get(engine, http_origin, "/big?kb=256")
    elapsed = time.monotonic() - t0
    assert status == 200 and len(body) == 256 * 1024
    assert elapsed >= 0.25, "慢响应体没生效：%.2fs" % elapsed


def test_rule_slow_body_delays_connect_tunnel(engine, http_origin):
    _set_rules(engine, [{"match": "127.0.0.1", "port": http_origin.port,
                         "faults": {"slow_body": {"ms": 80, "pct": 100}}}])
    sock, pre = connect_via_proxy(engine.proxy, http_origin.host, http_origin.port)
    try:
        reader = HttpReader(sock, pre)
        t0 = time.monotonic()
        sock.sendall(("GET /big?kb=256 HTTP/1.1\r\nHost: %s:%d\r\n"
                      "Connection: close\r\n\r\n"
                      % (http_origin.host, http_origin.port)).encode("latin1"))
        status, _h, body = reader.response()
        elapsed = time.monotonic() - t0
    finally:
        sock.close()
    assert status == 200 and len(body) == 256 * 1024
    assert elapsed >= 0.25, "隧道慢响应体没生效：%.2fs" % elapsed


def test_rule_rst_closes_connection_without_response(engine, http_origin):
    _set_rules(engine, [{"match": "127.0.0.1", "port": http_origin.port,
                         "faults": {"rst": 100}}])
    t0 = time.monotonic()
    data = _raw_get(engine, http_origin)
    assert data == b""
    assert time.monotonic() - t0 < 2.0


def test_rule_half_open_hangs_then_closes(engine, http_origin):
    _set_rules(engine, [{"match": "127.0.0.1", "port": http_origin.port,
                         "faults": {"half_open": {"pct": 100, "hang_ms": 250}}}])
    t0 = time.monotonic()
    data = _raw_get(engine, http_origin)
    elapsed = time.monotonic() - t0
    assert data == b""
    assert elapsed >= 0.2, "半开没有挂起：%.2fs" % elapsed
