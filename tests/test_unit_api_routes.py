# -*- coding: utf-8 -*-
"""双端控制口路由与文档的一致性门禁（轻量静态检查，不启服务）。

真源：Windows 为 `wn_ctrl_api._CTRL_ROUTES`，Android 为 `CtrlServer.java`
里参与 `.equals(path)` 比较的 `"/api/..."` 字面量；文档为 `docs/api.md`。
新增/下线路由时若漏改一端或漏写文档，这里直接报红，避免再次出现
「文档写旧别名、设备端却已下线」的漂移。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
WIN_ONLY = {"/api/rules", "/api/tun"}
ANDROID_ONLY = {"/api/share/name", "/api/config/template"}
OLD_ALIASES = {"/api/share", "/api/share/push", "/api/share/inbox"}


def _win_routes():
    import wn_ctrl_api as A
    return {p for _m, p in A._CTRL_ROUTES if p.startswith("/api/")}


def _android_routes():
    src = (ROOT / "android/src/com/weaknet/app/CtrlServer.java").read_text(encoding="utf-8")
    return set(re.findall(r'"(/api/[a-zA-Z0-9_/]+)"\.equals\(path\)', src))


def test_ctrl_routes_match_between_ends_and_docs():
    win, android = _win_routes(), _android_routes()
    assert win - android == WIN_ONLY
    assert android - win == ANDROID_ONLY
    assert not (OLD_ALIASES & android), "Android 控制口旧别名未清理"
    docs = (ROOT / "docs/api.md").read_text(encoding="utf-8")
    missing = sorted(p for p in (win | android) if ("`%s`" % p) not in docs)
    assert not missing, "docs/api.md 漏登记路由：%s" % missing
    tables = docs.split("## 端点", 1)[1].split("### 平台差异", 1)[0]
    for alias in OLD_ALIASES:
        assert ("`%s`" % alias) not in tables, "docs/api.md 端点表仍列旧别名：%s" % alias
