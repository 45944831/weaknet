# -*- coding: utf-8 -*-
"""按目标差异化参数与连接级故障注入门禁：默认空规则、整批校验、优先级与故障执行。"""
import time

import pytest

import wn_data as D
import wn_rules as R
from support import run_async

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clear_rules():
    R.set_rules([])
    try:
        yield
    finally:
        R.set_rules([])


class _Transport:
    def __init__(self):
        self.aborted = False

    def abort(self):
        self.aborted = True


class _Writer:
    def __init__(self):
        self.transport = _Transport()
        self.chunks = []
        self.drains = 0
        self.closed = False

    def write(self, data):
        self.chunks.append(bytes(data))

    async def drain(self):
        self.drains += 1

    def close(self):
        self.closed = True


def _rule(**kw):
    rule, err = R.normalize_rule(kw)
    assert err is None, err
    return rule


def test_default_rules_are_empty_and_no_override():
    assert R.get_rules() == []
    assert R.match_profile("example.com", 443) is None
    assert R.match_rule("example.com", 443) is None
    assert D.ConnCtx("x").prof_override is None


def test_normalize_accepts_exact_suffix_and_port():
    rule, err = R.normalize_rule({"match": "*.Example.COM", "port": 443,
                                  "profile": {"down_kbps": 100}})
    assert err is None and rule["match"] == "*.example.com"
    assert rule["profile"]["down_kbps"] == 100
    # 未写的参数以全零默认值为基底，不会在数据面 KeyError
    assert rule["profile"]["latency_down_ms"] == 0
    assert rule["profile"]["disconnect_pct"] == 0
    bad, err = R.normalize_rule({"match": "", "profile": {}})
    assert bad is None and "match" in err
    bad, err = R.normalize_rule({"match": "x", "profile": {}})
    assert bad is None and "profile" in err
    bad, err = R.normalize_rule({"match": "x", "profile": {"nope": 1}})
    assert bad is None and "未知参数" in err
    bad, err = R.normalize_rule({"match": "x", "port": "443",
                                 "profile": {"down_kbps": 1}})
    assert bad is None and "port" in err
    bad, err = R.normalize_rule({"match": "x", "profile": {"down_kbps": 1},
                                 "faults": "bad"})
    assert bad is None and "faults" in err
    bad, err = R.normalize_rule({"match": "x", "profile": {"down_kbps": 1},
                                 "faults": {"bogus": 1}})
    assert bad is None and "未知故障别名" in err


def test_fault_normalization_rejects_bad_values():
    prof = {"down_kbps": 1}
    for faults, word in [
        ({"status": 99}, "状态码"),
        ({"status": 600}, "状态码"),
        ({"status": "503"}, "状态码"),
        ({"status": {"code": 503, "pct": 101}}, "0-100"),
        ({"rst": -1}, "0-100"),
        ({"rst": "x"}, "整数"),
        ({"half_open": {"pct": 10, "hang_ms": -1}}, "毫秒"),
        ({"slow_body": "slow"}, "毫秒"),
        ({"slow_body": {"ms": 10, "pct": 200}}, "0-100"),
    ]:
        bad, err = R.normalize_rule({"match": "a", "profile": prof, "faults": faults})
        assert bad is None and word in err, (faults, err)


def test_fault_normalization_accepts_shapes():
    rule = _rule(match="a.test", profile={"down_kbps": 1}, faults={
        "status": {"code": 503, "pct": 30}, "rst": 20,
        "half_open": {"pct": 10, "hang_ms": 5000}, "slow_body": {"ms": 800, "pct": 50}})
    assert rule["faults"] == {
        "status": {"code": 503, "pct": 30}, "rst": {"pct": 20},
        "half_open": {"pct": 10, "hang_ms": 5000},
        "slow_body": {"ms": 800, "pct": 50}}
    plain = _rule(match="b.test", profile={"down_kbps": 1}, faults={
        "status": 404, "half_open": 5, "slow_body": 300})
    assert plain["faults"]["status"] == {"code": 404, "pct": 100}
    assert plain["faults"]["half_open"] == {"pct": 5, "hang_ms": 60000}
    assert plain["faults"]["slow_body"] == {"ms": 300, "pct": 100}


def test_set_rules_is_atomic_on_bad_entry():
    good = {"match": "example.com", "profile": {"down_kbps": 100}}
    assert len(R.set_rules([good])) == 1
    with pytest.raises(ValueError, match="第 2 条"):
        R.set_rules([good, {"match": "bad.com", "faults": {"bogus": 1}}])
    assert [r["match"] for r in R.get_rules()] == ["example.com"]
    with pytest.raises(ValueError, match="数组"):
        R.set_rules({"match": "x"})


def test_match_profile_exact_suffix_port_and_priority():
    R.set_rules([
        {"match": "*.example.com", "profile": {"down_kbps": 200}},
        {"match": "api.example.com", "port": 8443, "profile": {"down_kbps": 50}},
    ])
    assert R.match_profile("www.example.com", 443)["down_kbps"] == 200
    assert R.match_profile("example.com", 443)["down_kbps"] == 200
    assert R.match_profile("api.example.com", 8443)["down_kbps"] == 50
    assert R.match_profile("api.example.com", 443)["down_kbps"] == 200
    assert R.match_profile("EXAMPLE.COM.", 443)["down_kbps"] == 200
    assert R.match_profile("example.org", 443) is None
    # 带端口写在 match 里同样生效
    R.set_rules([{"match": "*.example.com:8443", "profile": {"down_kbps": 70}}])
    assert R.match_profile("a.example.com", 8443)["down_kbps"] == 70
    assert R.match_profile("a.example.com", 443) is None
    # 非法端口按 0 处理：只匹配带端口规则的 443 不命中，不抛异常
    R.set_rules([{"match": "a.test", "port": 443, "profile": {"down_kbps": 1}}])
    assert R.match_profile("a.test", "not-a-port") is None
    assert R.match_profile("a.test", 443)["down_kbps"] == 1


def test_apply_faults_status_returns_requested_code():
    w = _Writer()
    ctx = D.ConnCtx("status")
    rule = _rule(match="a.test", profile={"down_kbps": 1}, faults={"status": 503})
    assert run_async(R.apply_faults(w, ctx, rule, "http://a.test/x?secret=1")) is False
    out = b"".join(w.chunks)
    assert out.startswith(b"HTTP/1.1 503 Service Unavailable\r\n")
    assert b"Content-Length: 0" in out and w.drains == 1
    # 概率 0 不触发
    w2 = _Writer()
    rule0 = _rule(match="a.test", profile={"down_kbps": 1},
                  faults={"status": {"code": 503, "pct": 0}})
    assert run_async(R.apply_faults(w2, ctx, rule0, "http://a.test/")) is True
    assert w2.chunks == []


def test_apply_faults_rst_aborts_connection():
    w = _Writer()
    ctx = D.ConnCtx("rst")
    rule = _rule(match="a.test", profile={"down_kbps": 1}, faults={"rst": 100})
    assert run_async(R.apply_faults(w, ctx, rule, "a.test:443")) is False
    assert w.transport.aborted is True and w.closed is True
    assert w.chunks == []


def test_apply_faults_half_open_hangs_then_closes():
    w = _Writer()
    ctx = D.ConnCtx("half")
    rule = _rule(match="a.test", profile={"down_kbps": 1},
                 faults={"half_open": {"pct": 100, "hang_ms": 15}})
    t0 = time.monotonic()
    assert run_async(R.apply_faults(w, ctx, rule, "a.test:443")) is False
    assert time.monotonic() - t0 >= 0.01
    assert w.chunks == []


def test_apply_faults_slow_body_sets_profile_and_continues():
    ctx = D.ConnCtx("slow")
    rule = _rule(match="a.test", profile={"down_kbps": 1},
                 faults={"slow_body": {"ms": 800, "pct": 100}})
    assert run_async(R.apply_faults(_Writer(), ctx, rule, "a.test:443")) is True
    assert ctx.prof_override["slow_body_ms"] == 800
    assert ctx.prof_override["down_kbps"] == 1
    # 概率 0 不设置
    ctx2 = D.ConnCtx("slow0")
    rule0 = _rule(match="a.test", profile={"down_kbps": 1},
                  faults={"slow_body": {"ms": 800, "pct": 0}})
    assert run_async(R.apply_faults(_Writer(), ctx2, rule0, "a.test:443")) is True
    assert "slow_body_ms" not in (ctx2.prof_override or {})


def test_apply_faults_no_faults_is_noop():
    ctx = D.ConnCtx("plain")
    rule = _rule(match="a.test", profile={"down_kbps": 1})
    assert run_async(R.apply_faults(_Writer(), ctx, rule, "a.test:443")) is True
    assert ctx.prof_override is None


def test_normalize_rejects_bad_port_and_profile_values():
    """规则进入数据面前必须校验端口/参数范围与类型：port=0 会被当「任意端口」误匹配"""
    base = {"match": "a.test"}
    cases = [
        (dict(base, port=0, profile={"down_kbps": 1}), "port"),
        (dict(base, port=65536, profile={"down_kbps": 1}), "port"),
        (dict(base, port=True, profile={"down_kbps": 1}), "port"),
        ({"match": "a.test:99999", "profile": {"down_kbps": 1}}, "端口"),
        ({"match": ":443", "profile": {"down_kbps": 1}}, "match"),
        ({"match": "a.test:443", "port": 8443, "profile": {"down_kbps": 1}}, "冲突"),
        (dict(base, profile={"down_kbps": "fast"}), "数字"),
        (dict(base, profile={"down_kbps": True}), "数字"),
        (dict(base, profile={"down_kbps": float("nan")}), "有限"),
        (dict(base, profile={"down_kbps": -1}), "范围"),
        (dict(base, profile={"down_kbps": 10 ** 9}), "范围"),
        (dict(base, profile={"down_kbps": 1}, faults={"rst": True}), "整数"),
        (dict(base, profile={"down_kbps": 1}, faults={"rst": 10.5}), "整数"),
    ]
    for raw, word in cases:
        bad, err = R.normalize_rule(raw)
        assert bad is None and word in err, (raw, err)
    ok, err = R.normalize_rule(dict(base, port=65535,
                                    profile={"down_kbps": 1.5}))
    assert err is None and ok["port"] == 65535 and ok["profile"]["down_kbps"] == 1.5
