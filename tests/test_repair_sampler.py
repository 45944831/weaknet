"""Fail closed on incomplete rounds, unready devices and corrupt bodies."""
import pytest

pytestmark = pytest.mark.unit
import _t_20261116_param as param
import _t_param_infra as infra


def test_rate_readiness_failure_never_collects(monkeypatch):
    monkeypatch.setattr(param, "ensure_vpn", lambda _: False)
    monkeypatch.setattr(param, "measure", lambda *a, **k: pytest.fail("must not sample"))
    rows = []
    assert param.phase_rate(rows) == {}
    assert rows and not rows[0]["ok"]


@pytest.mark.parametrize("problem", ["two_missing", "hash", "http", "echo", None])
def test_rate_requires_every_round_and_integrity(monkeypatch, problem):
    monkeypatch.setattr(param, "ensure_vpn", lambda _: True)
    monkeypatch.setattr(param, "wait_ready", lambda: (True, 0))
    monkeypatch.setattr(param, "RATES", [500])
    monkeypatch.setattr(param.time, "sleep", lambda _: None)
    monkeypatch.setattr(param, "set_profile", lambda **kw: {
        "profile": {"down_kbps": 1000 if problem == "echo" else kw["down_kbps"]},
        "limit_on": True, "mtu_ready": True})
    def sample(n, tag):
        m = dict(complete=True, bytes=n, sha256="a" * 64, steady_ms=3000,
                 steady_points=30, steady_kbps=500, avg_kbps=500, burst_200ms_kbps=500)
        if not tag.startswith("reference"):
            if problem == "two_missing" and not tag.endswith("_0"):
                m["complete"] = False
            if problem == "hash":
                m["sha256"] = "b" * 64
            if problem == "http":
                m["complete"] = False
        return m
    monkeypatch.setattr(param, "measure", sample)
    rows = []
    param.phase_rate(rows)
    assert rows[-1]["ok"] is (problem is None)


@pytest.mark.parametrize("status,rc,length,digest,complete", [
    (206, 0, 100, "a" * 64, True), (500, 0, 100, "a" * 64, False),
    (206, 28, 100, "a" * 64, False), (206, 0, 99, "a" * 64, False),
    (206, 0, 100, "missing", False)])
def test_probe_metadata_is_required(monkeypatch, status, rc, length, digest, complete):
    raw = f"TL 1000 0\nTL 5000 {length}\nBYTES {length} 1000 5000 2000\nMETA {status} {rc} {digest}"
    monkeypatch.setattr(infra.T, "sh", lambda *a, **k: raw)
    assert infra.measure(100)["complete"] is complete
