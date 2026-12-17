# -*- coding: utf-8 -*-
"""长测回溯门禁：日志解析、会话归属、过滤与摘要口径。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_timeline as TL  # noqa: E402

pytestmark = pytest.mark.unit

LOG = [
    "10:00:00 [config] 测试会话 #1 开始（报告只统计本次增量）\n",
    "10:00:01 [connect] 建立隧道 example.com:443\n",
    "10:01:00 [config] 测试会话 #2 开始（报告只统计本次增量）\n",
    "10:01:05 [reject] 模拟拒连：http://example.com/\n",
    "这不是日志行\n",
]


def test_parse_log_groups_by_session_and_ignores_noise():
    ev = TL.parse_log(LOG)
    assert len(ev) == 4
    assert [e["session"] for e in ev] == [1, 1, 2, 2]
    assert ev[3]["type"] == "reject" and ev[3]["time"] == "10:01:05"


def test_filter_and_summary():
    ev = TL.parse_log(LOG)
    reject = TL.filter_events(ev, types={"reject"})
    assert len(reject) == 1 and reject[0]["session"] == 2
    assert len(TL.filter_events(ev, session=1)) == 2
    assert len(TL.filter_events(ev, since="10:01:00")) == 2
    assert len(TL.filter_events(ev, grep="会话")) == 2
    assert len(TL.filter_events(ev, limit=2)) == 2
    s = TL.summary(ev)
    assert s["events"] == 4 and s["sessions"] == [1, 2]
    assert s["types"]["reject"] == 1 and s["last"] == "10:01:05"


def test_main_text_json_and_summary(tmp_path, capsys):
    p = tmp_path / "weaknet.log"
    p.write_text("".join(LOG), encoding="utf-8")
    assert TL.main(["--log", str(p), "--session", "2"]) == 0
    assert "[#2] [reject]" in capsys.readouterr().out
    assert TL.main(["--log", str(p), "--type", "reject", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["type"] == "reject"
    assert TL.main(["--log", str(p), "--summary"]) == 0
    assert json.loads(capsys.readouterr().out)["events"] == 4
    assert TL.main(["--log", str(tmp_path / "missing.log")]) == 2
    assert "时间线错误" in capsys.readouterr().err
