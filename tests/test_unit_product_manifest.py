# -*- coding: utf-8 -*-
"""构建清单的输入必须真实存在（审计② PR6 必补）。

`packaging/WeakNet.spec` 曾被 `.gitignore` 的 `*.spec` 屏蔽而不入库，
但 `product_manifest.packaged_sources()` 把它列为必需输入 —— 干净签出
时 EXE 根本打不出来，本地却有 spec 所以永远绿。这里把「清单里的每一项
都真实存在」变成单测，任何新增的构建输入忘入库都会立刻红。

真值来源：文件系统本身（平台真值）；「构建输入缺失必须失败」是产品决策。
"""

import pytest

pytestmark = pytest.mark.unit
from pathlib import Path

import product_manifest as PM

ROOT = Path(__file__).resolve().parent.parent


def test_all_packaged_sources_exist():
    """EXE 构建清单每一项都在工作区真实存在（含刚解除忽略的 spec）。"""
    missing = [p for p in PM.packaged_sources(ROOT) if not (ROOT / p).exists()]
    assert missing == [], "EXE 构建输入缺失：%s" % missing


def test_all_android_sources_exist():
    """APK 构建清单每一项都真实存在。"""
    missing = [p for p in PM.android_sources(ROOT) if not (ROOT / p).exists()]
    assert missing == [], "APK 构建输入缺失：%s" % missing


def test_spec_is_tracked_input_not_ignored():
    """packaging/WeakNet.spec 必须在构建清单里，且不能被 .gitignore 屏蔽。

    回归 H11：spec 缺失是「干净签出打不出 EXE」的根因，光靠本地有文件
    掩盖不了。这里同时钉住「在清单里」和「没被忽略」两件事。
    """
    spec = "packaging/WeakNet.spec"
    assert spec in PM.packaged_sources(ROOT)
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    # 允许 `*.spec` 通用规则，但必须有针对正式 spec 的 `!` 例外
    assert "!packaging/WeakNet.spec" in ignore


def test_i18n_glossary_is_packaged_at_runtime_relative_path():
    """术语表必须真的进 EXE：只入库不入包时 WEAKNET_LANG=en 会静默全回退中文。

    运行时按 `i18n_runtime.GLOSSARY`（模块目录下的 i18n/glossary.json）读表，
    所以打包清单与 spec 的 datas 目标目录必须与它逐段一致。
    """
    import i18n_runtime as IX
    rel = "i18n/glossary.json"
    assert rel in PM.packaged_sources(ROOT)
    assert (ROOT / rel).is_file()
    assert IX.GLOSSARY == ROOT / rel
    spec_text = (ROOT / "packaging/WeakNet.spec").read_text(encoding="utf-8")
    assert "i18n/glossary.json" in spec_text and "'i18n'" in spec_text
    assert IX.load_terms() != {}, "仓库内术语表必须可读（空表会让英文界面失效）"
