# -*- coding: utf-8 -*-
"""变异门禁 per-target 超时口径：慢夹具目标放宽，普通目标不放松。

真值来自测试自身的已知耗时（cb fixture 约 30s、多进程启动），不是从实现
抄常量。守住「不把慢测试的超时假记成杀死」这一条 —— 假杀会掩盖真实幸存者。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import _t_mutation as M  # noqa: E402

pytestmark = pytest.mark.unit


def test_normal_target_uses_base_timeout():
    assert M.target_timeout(["tests/test_unit_engine.py"], 20) == 20
    assert M.target_timeout(["tests/test_unit_delayline.py"], 30) == 30


def test_gui_cb_target_is_relaxed():
    assert M.target_timeout(["tests/test_gui_cb_startup.py"], 20) == 90
    # 用户给了更高的 base 时不能被下调
    assert M.target_timeout(["tests/test_gui_cb_startup.py"], 120) == 120


def test_multi_instance_target_is_relaxed():
    assert M.target_timeout(["tests/test_integration_multi_instance.py"], 20) == 90


def test_mixed_targets_relax_if_any_is_slow():
    assert M.target_timeout(["tests/test_unit_engine.py",
                             "tests/test_gui_cb_notes_share.py"], 20) == 90
