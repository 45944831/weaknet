# -*- coding: utf-8 -*-
"""轨迹曲线门禁：增量差分口径、SVG 结构与坏输入。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_plot as PL  # noqa: E402

pytestmark = pytest.mark.unit


def _trace():
    return {"samples": [
        {"at_ms": 0, "down": 0, "up": 0, "faults": {}},
        {"at_ms": 1000, "down": 1000, "up": 500, "faults": {"reject": 1}},
        {"at_ms": 2000, "down": 2500, "up": 700, "faults": {"reject": 2}},
    ]}


def test_rate_series_uses_increment_not_cumulative():
    pts = PL.rate_series(_trace()["samples"], "down")
    assert pts[0] == (0.0, 0.0)
    assert pts[1] == (1.0, 8.0)     # 1000 B/s = 8 kbps
    assert pts[2][1] == pytest.approx(12.0)  # (2500-1000)*8/1000/1


def test_fault_series_and_svg_structure():
    tr = _trace()
    assert PL.fault_series(tr["samples"])[-1] == (2.0, 2)
    text = PL.svg(tr, "测试图")
    assert text.startswith('<svg xmlns=') and text.rstrip().endswith('</svg>')
    assert text.count("<path") == 3 and "#2563eb" in text
    assert "测试图" in text
    # 背景矩形必须输出合法的 100%（回归：字面量未走 % 格式化时曾输出 100%%）
    assert 'width="100%"' in text and "%%" not in text
    # 标题里的 XML 元字符必须转义，否则产出非法 SVG
    assert "A&amp;B &lt;x&gt;" in PL.svg(tr, "A&B <x>")


def test_malformed_trace_reports_plot_error_not_traceback(tmp_path, capsys):
    """随机坏输入必须走 PlotError → rc=2，不能在 main 外面抛 AttributeError。"""
    base = _trace()
    for bad in (True, "oops", {"reject": "x"}):
        tr = {"samples": [dict(base["samples"][0], faults=bad)]}
        with pytest.raises(PL.PlotError):
            PL.svg(tr)
    # 空列表与 None 次数按 0 处理，不算坏输入
    assert PL.fault_series([dict(base["samples"][0], faults={"reject": None})])[0][1] == 0
    assert PL.fault_series([dict(base["samples"][0], faults=[])])[0][1] == 0
    p = str(tmp_path / "bad.json")
    Path(p).write_text(json.dumps({"samples": [{"at_ms": 0, "down": 0,
                                                "up": 0, "faults": True}]}), encoding="utf-8")
    assert PL.main(["--trace", p, "--out", str(tmp_path / "o.svg")]) == 2
    assert "绘图错误" in capsys.readouterr().err


def test_main_writes_file_and_rejects_empty_trace(tmp_path, capsys):
    p = str(tmp_path / "trace.json")
    Path(p).write_text(json.dumps(_trace()), encoding="utf-8")
    out = str(tmp_path / "plot.svg")
    assert PL.main(["--trace", p, "--out", out]) == 0
    assert "<svg" in Path(out).read_text(encoding="utf-8")
    bad = str(tmp_path / "bad.json")
    Path(bad).write_text('{"samples": []}', encoding="utf-8")
    assert PL.main(["--trace", bad, "--out", out]) == 2
    assert "绘图错误" in capsys.readouterr().err
