# -*- coding: utf-8 -*-
"""静态守卫：测试代码不得偷偷直写真实系统代理，污染用户机器。

方法来自本地 sitecheck/tests/test_quality_budget.py 的
`test_tests_never_write_system_hosts`（强制用 tmp_path 替身，不许碰真实 hosts）。
WeakNet 对应的是 HKCU\\...\\Internet Settings：此前 `_t_exit_residue_win.py`、
`_t_gui_takeover_closed_loop_win.py` 会临时接管系统代理，但全靠约定与各自
try/finally；本守卫把「谁能碰真实注册表」变成可执行白名单。

放行条件（二选一）：
  1. 在 tools/check_all.py 的 artifact 层登记（允许临时接管，且必须带还原逻辑）；
  2. 显式环境变量闸门（如 WN_E2E_SYSPROXY=1）+ 自带还原函数，默认不执行。

其余任何测试文件只要同时出现 `Internet Settings` 与真实写 API
（winreg.SetValueEx / DeleteValue / CreateKey / KEY_SET_VALUE / reg.exe add|delete）
即判违规——包括用假 winreg 时也不该把真实注册表路径写进 local 层测试，避免
照抄时误伤用户环境。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
CHECK_ALL = ROOT / "tools" / "check_all.py"

REG_PATH = re.compile(r"Internet Settings")
WRITE_API = re.compile(
    r"(winreg\s*\.\s*(?:SetValueEx|DeleteValue|CreateKey)\s*\(|"
    r"KEY_SET_VALUE|"
    r"reg\.exe\s+(?:add|delete))"
)
GATE = re.compile(r"WN_E2E_SYSPROXY")
RESTORE = re.compile(r"set_sysproxy\(False\)|_reg_restore|restore_sysproxy|restore_reg")


def _artifact_scripts():
    """从 check_all.py 的 artifact 层动态取被编排的脚本名，避免维护第二份白名单。"""
    src = CHECK_ALL.read_text(encoding="utf-8")
    m = re.search(r'"artifact"\s*:\s*\[(.*?)\n\s*\],', src, re.S)
    if not m:
        return set()
    return set(re.findall(r"tests/(_t_[a-zA-Z0-9_]+)\.py", m.group(1)))


def _offenders():
    allowed = _artifact_scripts()
    bad = []
    for path in sorted(TESTS.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if not (REG_PATH.search(text) and WRITE_API.search(text)):
            continue
        if path.stem in allowed:
            # artifact 层允许临时接管，但必须自带还原；只接管不还原是更高危的违规
            if not RESTORE.search(text):
                bad.append((path.name, "artifact 层脚本缺少还原逻辑"))
            continue
        if GATE.search(text) and RESTORE.search(text):
            continue
        bad.append((path.name, "local 层直写真实系统代理，且无显式闸门与还原"))
    return bad


def test_no_direct_sysproxy_write_in_tests():
    offenders = _offenders()
    assert not offenders, "违规测试文件：%r" % (offenders,)


def test_artifact_allowlist_is_nonempty():
    """白名单不能因 check_all.py 结构变化而静默变空（否则守卫会误拦全部）。"""
    assert len(_artifact_scripts()) >= 2
