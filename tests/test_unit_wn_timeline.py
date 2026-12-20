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


def test_render_gantt_has_lanes_markers_and_escaping():
    ev = TL.parse_log(LOG)
    svg = TL.render_gantt(ev)
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "config" in svg and "connect" in svg and "reject" in svg
    # 背景矩形必须输出合法的 100%（回归：字面量未走 % 格式化时曾输出 100%%）
    assert 'width="100%"' in svg and "%%" not in svg
    assert svg.count("<circle") == 4, "每条事件都应是时间轴上的一个标记"
    assert "10:00:00" in svg and "10:01:05" in svg
    # 消息里的尖括号必须转义，否则会破坏 SVG 结构
    bad = [{"time": "10:00:00", "type": "x", "msg": "<script>x</script>", "session": 1}]
    assert "<script>" not in TL.render_gantt(bad)
    assert "&lt;script&gt;" in TL.render_gantt(bad)


def test_render_gantt_empty_and_invalid_time():
    assert "无事件" in TL.render_gantt([])
    bad = [{"time": "bad", "type": "x", "msg": "x", "session": None}]
    assert "无事件" in TL.render_gantt(bad)


def test_main_gantt_to_file(tmp_path, capsys):
    p = tmp_path / "weaknet.log"
    p.write_text("".join(LOG), encoding="utf-8")
    out = tmp_path / "timeline.svg"
    assert TL.main(["--log", str(p), "--gantt", "--out", str(out)]) == 0
    assert "时间线已写入" in capsys.readouterr().out
    assert out.read_text(encoding="utf-8").lstrip().startswith("<svg")
