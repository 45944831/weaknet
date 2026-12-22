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


def test_android_sheet_dialogs_suspend_float_overlay():
    """每个 Android 二级弹窗都要在打开时收起悬浮窗、关闭时放回。

    限速飘窗是 SYSTEM_ALERT_WINDOW（系统级悬浮窗），会盖在普通 Dialog 上方
    并把点击吃掉。MainActivity 的注释写明「弹窗期间先收起来，关掉再放回去」，
    但「环境共享」弹窗（ShareSheet）曾漏掉这对调用，弱网测试中打开它时上半
    部分点不动。这里按源码检查每个 Sheet 的打开入口都配了 suspendFloat，
    且每个 Dialog 的 dismiss 回调都会 restoreFloat（ParamSheet 例外：它只叠
    在参数编辑浮层上，编辑浮层已收起过飘窗，不能再恢复）。

    真值来源：android/src 下各 Sheet 与 MainActivity/MainPanels 的源码；
    「弹窗不得被悬浮窗遮挡」是产品决策。
    """
    src = ROOT / "android" / "src" / "com" / "weaknet" / "app"
    main = (src / "MainActivity.java").read_text(encoding="utf-8")
    panels = (src / "MainPanels.java").read_text(encoding="utf-8")

    def method_body(text, signature):
        """按花括号计数精确截出一个 Java 方法体，避免「整个文件里有这串」的假绿。"""
        i = text.find(signature)
        if i < 0:
            return ""
        b = text.find("{", i + len(signature))
        if b < 0:
            return ""
        depth, j = 0, b
        while j < len(text):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    return text[b:j + 1]
            j += 1
        return ""

    # 每个二级弹窗：打开链（入口 + Sheet.show）必须收悬浮窗，Sheet 关闭链必须放回。
    # 收的位置不统一（有的在入口、有的在 Sheet.show），所以两者合并检查。
    cases = [
        ("SettingsSheet", main, "private void openSettings()", "SettingsSheet.java", "public void show()"),
        ("ScopeSheet", main, "private void openScope()", "ScopeSheet.java", "public void show()"),
        ("NotesSheet", panels, "private void openNotes()", "NotesSheet.java", "public void show()"),
        ("ShareSheet", panels, "void openShare()", "ShareSheet.java", "public void show()"),
        ("ComboSheet", "", "", "ComboSheet.java", "void openEditor(String id)"),
        ("ComboNotesSheet", "", "", "ComboNotesSheet.java", "public void show()"),
    ]
    for label, entry_src, entry_sig, sheet_file, show_sig in cases:
        sheet = (src / sheet_file).read_text(encoding="utf-8")
        show_body = method_body(sheet, show_sig)
        assert show_body, label + " 找不到打开方法体：" + show_sig
        open_chain = method_body(entry_src or sheet, entry_sig) + show_body
        assert "suspendFloat();" in open_chain, label + " 打开链漏收悬浮窗"
        assert "restoreFloat();" in sheet, label + " 关闭时漏放回悬浮窗"
    # 参数编辑浮层自己收/放；ParamSheet 明确不再 restore（编辑浮层已收过，不能嵌套）
    assert ("suspendFloat();" in
            method_body(panels, "void openEditor(String id, Profile seed, String seedName)")), \
        "参数编辑浮层漏收悬浮窗"
    param = (src / "ParamSheet.java").read_text(encoding="utf-8")
    assert "a.restoreFloat()" not in param, "ParamSheet 不得自己放回悬浮窗（会盖住编辑浮层）"
