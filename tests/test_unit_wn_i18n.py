# -*- coding: utf-8 -*-
"""多语言基础门禁：spec 文案全覆盖、缺译可判红、CSV 交付格式。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_i18n as IX  # noqa: E402

pytestmark = pytest.mark.unit


def test_real_glossary_covers_all_spec_text():
    result = IX.check(IX._load(IX.GLOSSARY), IX._load(IX.SPEC))
    assert result["required"] >= 48
    assert result["missing"] == [] and result["empty"] == []


def test_check_detects_missing_and_empty():
    spec = {"presets": [{"name": "新场景", "short": "新"}], "params": [{"label": "新参数"}]}
    glossary = {"terms": {"新场景": "New", "新": "", "新参数": None}}
    r = IX.check(glossary, spec)
    assert r["missing"] == ["新", "新参数"] and r["empty"] == ["新", "新参数"]
    assert r["covered"] == 1 and r["required"] == 3


def test_main_check_and_csv(tmp_path, capsys):
    assert IX.main(["check"]) == 0
    assert "术语覆盖" in capsys.readouterr().out
    out = str(tmp_path / "terms.csv")
    assert IX.main(["csv", "--out", out]) == 0
    lines = Path(out).read_text(encoding="utf-8").splitlines()
    assert lines[0] == "zh-CN,en" and len(lines) > 50
    bad = tmp_path / "bad.json"
    bad.write_text('{}', encoding="utf-8")
    assert IX.main(["check", "--glossary", str(bad)]) == 2
    assert "术语表错误" in capsys.readouterr().err
    bad2 = tmp_path / "bad2.json"
    bad2.write_text('{"terms": []}', encoding="utf-8")
    assert IX.main(["csv", "--glossary", str(bad2),
                    "--out", str(tmp_path / "x.csv")]) == 2
    assert "术语表错误" in capsys.readouterr().err
