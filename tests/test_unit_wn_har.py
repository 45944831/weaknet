# -*- coding: utf-8 -*-
"""HAR 导入门禁：请求侧指标口径、IP 脱敏与瀑布报告可读性。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_har as HR  # noqa: E402

pytestmark = pytest.mark.unit


def _har(path, url="https://10.0.0.1:443/api"):
    data = {"log": {"entries": [
        {"startedDateTime": "2026-01-01T00:00:00.000Z", "time": 120,
         "request": {"method": "GET", "url": url},
         "response": {"status": 200},
         "timings": {"dns": 1, "connect": 2, "send": 1, "wait": 50, "receive": 60}},
        {"startedDateTime": "2026-01-01T00:00:00.200Z", "time": 900,
         "request": {"method": "POST", "url": "https://example.com/upload"},
         "response": {"status": 503},
         "timings": {"dns": 0, "connect": 0, "send": 5, "wait": 800, "receive": 95}},
    ]}}
    Path(path).write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_parse_har_redacts_ip_by_default(tmp_path):
    p = _har(tmp_path / "a.har")
    entries = HR.parse_har(p)
    assert "10.0.0.1" not in entries[0]["url"] and "10.0.x.x" in entries[0]["url"]
    assert "10.0.0.1" in HR.parse_har(p, redact=False)[0]["url"]
    assert entries[1]["status"] == 503 and entries[1]["wait_ms"] == 800


def test_metrics_are_request_side_and_p95_explicit(tmp_path):
    m = HR.metrics(HR.parse_har(_har(tmp_path / "a.har")))
    assert m["har_requests"] == 2
    assert m["har_first_byte_ms"] == 425.0  # waits 50/800 的中位数取上分位
    assert m["har_total_p95_ms"] == 900.0
    assert m["har_error_rate"] == 0.5 and m["har_error_rate_pct"] == 50.0


def test_report_contains_waterfall_and_caveat(tmp_path):
    text = HR.report(HR.parse_har(_har(tmp_path / "a.har")))
    assert "逐请求瀑布" in text and "503" in text
    assert "不是同一口径" in text and "10.0.0.1" not in text


def test_main_metrics_json_and_bad_har(tmp_path, capsys):
    assert HR.main(["metrics", "--har", _har(tmp_path / "a.har")]) == 0
    assert json.loads(capsys.readouterr().out)["har_requests"] == 2
    bad = tmp_path / "bad.har"
    bad.write_text("{}", encoding="utf-8")
    assert HR.main(["report", "--har", str(bad)]) == 2
    assert "HAR 错误" in capsys.readouterr().err


def test_parse_har_tolerates_malformed_entry_shapes(tmp_path):
    """外部 HAR 的 request/response/timings 可能是字符串或数组，不能 AttributeError"""
    data = {"log": {"entries": [
        {"startedDateTime": "2026-01-01T00:00:00Z", "time": "nan",
         "request": "not-a-dict", "response": [1], "timings": "bad"},
        {"startedDateTime": "2026-01-01T00:00:01Z", "time": 50,
         "request": {"url": "https://example.com/ok", "method": "GET"},
         "response": {"status": 200}, "timings": {"wait": True, "receive": "nan"}},
    ]}}
    p = tmp_path / "malformed.har"
    p.write_text(json.dumps(data), encoding="utf-8")
    entries = HR.parse_har(str(p))
    assert len(entries) == 2
    assert entries[0]["url"] == "" and entries[0]["total_ms"] == 0.0
    assert entries[0]["status"] == 0 and entries[0]["wait_ms"] == 0.0
    assert entries[1]["url"] == "https://example.com/ok"
    assert entries[1]["wait_ms"] == 0.0 and entries[1]["receive_ms"] == 0.0


def test_parse_har_rejects_non_object_log(tmp_path):
    p = tmp_path / "bad_log.har"
    p.write_text('{"log": "oops"}', encoding="utf-8")
    with pytest.raises(HR.HarError, match="没有 entries"):
        HR.parse_har(str(p))
