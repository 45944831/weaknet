# -*- coding: utf-8 -*-
"""轨迹录制/回放门禁：段落合并、调度生成与离线/在线输入契约。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_trace as TR  # noqa: E402

pytestmark = pytest.mark.unit


def _snap(key="4g", prof=None, on=True, t=1):
    return {"captured_at": 1700000000 + t, "preset_key": key,
            "profile": prof or {"down_kbps": 20000, "up_kbps": 10000},
            "limit_on": on, "spec_hash": "bd88b72a",
            "session": {"total": t, "up": 10, "down": 20,
                        "faults": {"reject": 1 if t > 1 else 0}}}


def _trace():
    samples = [TR.take_sample(_snap(t=i), i * 100) for i in range(4)]
    samples[2] = TR.take_sample(_snap(key="direct", prof={"down_kbps": 0}, on=False, t=2), 200)
    return {"schema": 1, "samples": samples, "segments": TR.group_segments(samples)}


def test_take_sample_does_not_store_events_or_ip():
    s = TR.take_sample(_snap(), 123)
    assert s["at_ms"] == 123 and s["down"] == 20 and s["faults"] == {}
    assert "events" not in s and "host" not in json.dumps(s, ensure_ascii=False)


def test_group_segments_merges_consecutive_equal_profiles():
    segs = _trace()["segments"]
    assert len(segs) == 3  # 4g → direct → 4g
    assert segs[0]["start_ms"] == 0 and segs[0]["end_ms"] == 100
    assert segs[1]["profile"]["down_kbps"] == 0 and segs[1]["limit_on"] is False


def test_build_schedule_sets_profile_and_run_then_stop():
    actions = TR.build_schedule(_trace())
    assert [a["path"] for a in actions[:3]] == ["/api/profile", "/api/run", "/api/profile"]
    assert actions[0]["payload"]["down_kbps"] == 20000
    assert actions[-1] == {"at_ms": 300, "path": "/api/stop", "payload": {}}
    with pytest.raises(TR.TraceError):
        TR.build_schedule({"segments": []})


def test_record_writes_trace_and_replay_sends_actions(tmp_path):
    calls = []

    def fake_fetch(_url):
        return _snap(t=len(calls) + 1)

    p = str(tmp_path / "trace.json")
    tr = TR.record("http://127.0.0.1:8899/api/status", 0.2, 0.1, p,
                   fetcher=fake_fetch, sleeper=lambda _s: None)
    assert len(tr["samples"]) >= 2 and json.loads(Path(p).read_text(encoding="utf-8"))["schema"] == 1

    sent = []

    def fake_post(path, body):
        sent.append((path, body))

    n = TR.replay(TR.build_schedule(tr), "http://127.0.0.1:8899/api/status",
                  poster=fake_post, sleeper=lambda _s: None)
    assert n == len(sent) and sent[-1][0] == "/api/stop"


def test_main_plan_and_bad_trace(tmp_path, capsys):
    p = str(tmp_path / "trace.json")
    TR.record("u", 0, 0.1, p, fetcher=lambda _u: _snap(), sleeper=lambda _s: None)
    assert TR.main(["plan", "--trace", p]) == 0
    assert "/api/profile" in capsys.readouterr().out
    bad = str(tmp_path / "bad.json")
    Path(bad).write_text('{"segments": []}', encoding="utf-8")
    assert TR.main(["replay", "--trace", bad, "--url", "u"]) == 2
    assert "轨迹错误" in capsys.readouterr().err


def test_build_schedule_rejects_malformed_segments():
    for trace in (
        {"segments": ["not-a-dict"]},
        {"segments": [{"start_ms": "x", "profile": {}}]},
        {"segments": [{"start_ms": 0, "profile": "bad"}]},
        {"segments": [{"start_ms": 0, "end_ms": None, "profile": {}}]},
    ):
        with pytest.raises(TR.TraceError):
            TR.build_schedule(trace)


def test_record_rejects_non_positive_interval_and_negative_duration(tmp_path):
    p = str(tmp_path / "t.json")
    with pytest.raises(TR.TraceError):
        TR.record("u", 1, 0, p, fetcher=lambda _u: _snap(), sleeper=lambda _s: None)
    with pytest.raises(TR.TraceError):
        TR.record("u", -1, 1, p, fetcher=lambda _u: _snap(), sleeper=lambda _s: None)
