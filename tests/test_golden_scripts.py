# -*- coding: utf-8 -*-
"""存量回归脚本的 pytest 入口。

`_t_*.py` 是历史验证资产：它们带着更细的源码解析比对（Java 端逐字对文案、
spec 与生成物逐项对），重写成 pytest 反而容易把断言写松。这里不重写，
只用子进程登记它们的退出码，让它们进入统一的 ``pytest -q``，
而不是靠人记「发版前要跑哪几个脚本」。

新增用例请写在 ``test_*.py``；这里只收「无交互、无真机依赖、稳定」的脚本。
"""
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
pytestmark = pytest.mark.unit

SCRIPTS = [
    ("param_notes", "_t_param_notes.py"),
    ("combo_notes", "_t_combo_notes.py"),
    ("spec_parity", "_t_spec_parity.py"),
    ("version", "_t_version.py"),
    # 拆分门禁：块映射 / 打桩归属 / 运行时打桩一致性 / 导入顺序。
    # 都是纯静态或起子进程，毫秒级，必须在默认 pytest 里跑 ——
    # 它们守的是「拆分没把测试变成假绿」这件事，靠人记等于没守。
    ("split_ready", "_t_split_ready.py"),
    ("patch_runtime", "_t_patch_runtime.py"),
    ("import_order", "_t_import_order.py"),
    # Windows 侧 API 契约脚本：无外部依赖、毫秒级，默认 pytest 必须跑到；
    # Android-only 项需真机 --android 本地验证，CI 不覆盖
    ("api_parity", "_t_api_parity.py"),
]


@pytest.mark.parametrize("script", [s[1] for s in SCRIPTS],
                         ids=[s[0] for s in SCRIPTS])
def test_golden_script(script):
    proc = subprocess.run(
        [sys.executable, str(HERE / script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180)
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "退出码 %d\n%s" % (proc.returncode, output[-4000:])
