# -*- coding: utf-8 -*-
"""多语言运行时门禁：默认中文恒等、英文查表、缺词回退、核心界面译文覆盖。

真值：i18n/glossary.json（由 test_unit_wn_i18n 钉住 spec 文案全覆盖）。
这里守的是「翻译器的行为」：不给用户加门槛、不抛异常、不丢未译文案。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import i18n_runtime as IX  # noqa: E402

pytestmark = pytest.mark.unit


def test_language_default_and_env():
    assert IX.language({}) == "zh-CN"
    assert IX.language({"WEAKNET_LANG": "en"}) == "en"
    assert IX.language({"WEAKNET_LANG": "  en  "}) == "en"
    # 未知语言回退中文，不报错——不给用户加配置门槛
    assert IX.language({"WEAKNET_LANG": "fr"}) == "zh-CN"
    assert IX.language({"WEAKNET_LANG": ""}) == "zh-CN"


def test_translator_zh_is_identity():
    tr = IX.Translator("zh-CN", {"当前场景": "Current"})
    assert tr.t("当前场景") == "当前场景"
    assert tr.t("没登记的中文") == "没登记的中文"


def test_translator_en_lookup_and_fallback():
    tr = IX.Translator("en", {"当前场景": "Current scenario"})
    assert tr.t("当前场景") == "Current scenario"
    assert tr.t("未翻译文案") == "未翻译文案"  # 缺词回退中文


def test_make_zh_does_not_need_glossary():
    # 中文恒等时故意给不存在的表路径，也不能抛异常（打包环境兜底）
    tr = IX.make({"WEAKNET_LANG": "zh-CN"}, path="/nonexistent/glossary.json")
    assert tr.lang == "zh-CN" and tr.t("开启限速") == "开启限速"


def test_load_terms_corrupt_file_is_empty(tmp_path):
    bad = tmp_path / "g.json"
    bad.write_text("not json", encoding="utf-8")
    assert IX.load_terms(bad) == {}
    assert IX.load_terms(tmp_path / "missing.json") == {}


def test_real_glossary_covers_all_core_labels():
    tr = IX.make({"WEAKNET_LANG": "en"})
    view = IX.core_view(tr)
    untranslated = [zh for zh, en in view.items() if zh == en]
    assert untranslated == [], "核心界面缺译文：" + ", ".join(untranslated)
    assert len(view) == len(IX.CORE_LABELS) >= 20
    assert view["当前场景"] == "Current scenario"
    assert view["▶ 开启限速"].startswith("▶")


def test_core_view_zh_is_identity():
    view = IX.core_view(IX.make({}))
    assert all(zh == en for zh, en in view.items())
