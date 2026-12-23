# -*- coding: utf-8 -*-
"""静默异常预算棘轮：按文件锁定「空 except / except: pass」数量，只许减不许增。

方法来自本地 sitecheck/tests/test_quality_budget.py（其源头是 Perfara 的
empty_catch_budget_test.py）。背景：WeakNet 后台线程、USB 收尾、系统代理回滚
里有大量 `except Exception: pass`，这类写法在「反假绿」视角下是静默吞故障的
高发区——崩溃不报、日志不留、测试照样全绿。

不禁止静默 except（确有「尽力而为、不能让清理失败炸掉主流程」的合理场景），
但把存量锁成棘轮：新增一处必须显式调高本文件预算并过 review，逼出「这里
为什么可以静默」的理由；顺手删掉一处则可把预算收紧。

扫描范围直接取 product_manifest.python_sources()，即 EXE 内嵌的产品源码全集，
新增产品模块会自动纳入，不会被漏扫。
"""
import ast
from pathlib import Path

import pytest

from product_manifest import python_sources

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent

# 2026-12-23 实测基线：35 个产品文件、168 处静默 except。只许减，不许增。
SILENT_EXCEPT_BUDGET = {
    "gui/actionbar.py": 5,
    "gui/chart.py": 3,
    "gui/comboeditor.py": 15,
    "gui/header.py": 2,
    "gui/leftcol.py": 10,
    "gui/notes.py": 7,
    "gui/presets.py": 2,
    "gui/rules.py": 6,
    "gui/scope.py": 4,
    "gui/share.py": 6,
    "gui/theme.py": 6,
    "gui/usb.py": 3,
    "report_gen.py": 1,
    "usb_phone.py": 5,
    "weaknet.py": 4,
    "weaknet_gui.py": 15,
    "wn_base.py": 4,
    "wn_ctrl.py": 7,
    "wn_ctrl_api.py": 2,
    "wn_data.py": 5,
    "wn_http.py": 6,
    "wn_http_codec.py": 1,
    "wn_loops.py": 1,
    "wn_netutil.py": 1,
    "wn_ports.py": 1,
    "wn_preset.py": 6,
    "wn_proc.py": 1,
    "wn_proxy.py": 8,
    "wn_rules.py": 1,
    "wn_scope.py": 1,
    "wn_serve.py": 4,
    "wn_share.py": 6,
    "wn_store.py": 2,
    "wn_sysproxy.py": 8,
    "wn_tun.py": 9,
}


def _silent_except_counts():
    """统计每个产品模块里「空 except 体」的数量（忽略 docstring 字符串）。"""
    counts = {}
    for rel in python_sources(ROOT):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        n = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            body = [s for s in node.body
                    if not (isinstance(s, ast.Expr)
                            and isinstance(s.value, ast.Constant)
                            and isinstance(s.value.value, str))]
            if not body or (len(body) == 1 and isinstance(body[0], ast.Pass)):
                n += 1
        if n:
            counts[rel] = n
    return counts


def test_silent_except_budget_ratchet():
    actual = _silent_except_counts()
    assert sum(actual.values()) <= sum(SILENT_EXCEPT_BUDGET.values()), actual
    for name, count in actual.items():
        assert count <= SILENT_EXCEPT_BUDGET.get(name, 0), (name, count)


def test_budget_keys_are_product_sources():
    """预算表不能指向已不在产品源码里的文件（防止预算项腐烂）。"""
    assert set(SILENT_EXCEPT_BUDGET) <= set(python_sources(ROOT))
