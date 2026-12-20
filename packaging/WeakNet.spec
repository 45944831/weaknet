# -*- mode: python ; coding: utf-8 -*-
"""Reproducible project inputs; generate version_info and source_manifest first."""
from pathlib import Path

root = Path(SPEC).resolve().parent.parent
a = Analysis(
    [str(root / 'weaknet_gui.py')], pathex=[str(root)], binaries=[],
    datas=[(str(root / 'spec/spec.json'), 'spec'),
           (str(root / 'i18n/glossary.json'), 'i18n'),
           (str(root / '_build_gui/source_manifest.json'), '.')],
    # wn_client 是给 CI/脚本用的 SDK，GUI 不 import 它，但根目录 *.py 按约定
    # 都是产品运行时代码（product_manifest.python_sources 会登记），
    # 必须显式收进包，否则 _t_version 会报「EXE 内没有 wn_client 模块」。
    hiddenimports=['wn_client'], hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=[],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name='WeakNet', debug=False,
    bootloader_ignore_signals=False, strip=False, upx=True, upx_exclude=[],
    runtime_tmpdir=None, console=False, disable_windowed_traceback=False,
    argv_emulation=False, target_arch=None, codesign_identity=None, entitlements_file=None,
    icon=str(root / 'assets/weaknet.ico'), version=str(root / '_build_gui/version_info.txt'),
)
