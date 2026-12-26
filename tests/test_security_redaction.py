# -*- coding: utf-8 -*-
"""全仓敏感信息扫描门禁（审计② H12 / PR7 必补）。

此前只有 `test_unit_engine.py::test_dev_cross_script_has_no_hardcoded_lan_ips`
检查单个脚本，仓库里却长期留着真机序列号 45EU65AQIR49PFD6（文档 6 处 +
live 脚本默认值）。单文件检查挡不住别的路径重新引入，这里升级成全仓扫描。

两条规则：
  S1 真机序列号零容忍：`docs/` + `tests/` + 仓库根 *.py 里不许出现已知设备
     的真实序列号（脱敏后统一用 `<SERIAL>` / `<PHONE_IP>` 占位）。
  S2 真机标识只从环境变量取：`tests/live/` 下直接读 ANDROID_SERIAL / PC IP
     的脚本，不许把具体值写成默认值。

真值来源：产品决策（隐私红线，不随实现变化）。
"""

import pytest

pytestmark = pytest.mark.unit
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 已知真机序列号（脱敏前从历史文档中提取；保留在测试里作为「禁止再次引入」的
# 黑名单，而不是产品数据）。新增设备序列号也要按这个格式加进来。
KNOWN_DEVICE_SERIALS = [
    "45EU65AQIR49PFD6",
    "FEC0220115009360",
]

# 扫描范围：文档、测试源码、仓库根 py。不扫 _tmp / __pycache__ / 二进制。
SCAN_GLOBS = ("docs/**/*.md", "tests/**/*.py", "*.py")


# 本文件自身为了「禁止再次引入」而保存了黑名单字面量，扫描时必须排除，
# 否则门禁会永远红。这是唯一例外，且必须在注释里写明理由。
SELF = Path(__file__).resolve()


def _scan_files():
    seen = set()
    for pattern in SCAN_GLOBS:
        for p in ROOT.glob(pattern):
            if "__pycache__" in str(p) or not p.is_file():
                continue
            if p.resolve() == SELF or p.resolve() in seen:
                continue
            seen.add(p.resolve())
            yield p


def test_no_known_device_serial_in_repo():
    """S1：已知真机序列号不得出现在任何文档或测试源码里。"""
    hits = []
    for p in _scan_files():
        try:
            text = io.open(str(p), encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        for serial in KNOWN_DEVICE_SERIALS:
            if serial in text:
                hits.append("%s 含 %s" % (p.relative_to(ROOT).as_posix(), serial))
    assert hits == [], "真机序列号泄漏：\n  " + "\n  ".join(hits)


def test_live_scripts_do_not_hardcode_device_identity():
    """S2：live 真机脚本的设备标识必须来自环境变量，不许有具体默认值。"""
    # 已知曾硬编码的具体值（内网 IP / 序列号）；这些是「禁止再次引入」的黑名单。
    banned = set(KNOWN_DEVICE_SERIALS) | {"192.168.1.49", "172.16.3.82"}
    hits = []
    for p in (ROOT / "tests" / "live").glob("*.py"):
        if "__pycache__" in str(p):
            continue
        try:
            text = io.open(str(p), encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        for v in banned:
            if v in text:
                hits.append("%s 含硬编码 %s" % (p.relative_to(ROOT).as_posix(), v))
    assert hits == [], "真机标识硬编码：\n  " + "\n  ".join(hits)


def test_live_package_validation_requires_env_for_device_phase():
    """回归：package_validation 去掉 SERIAL/PC 默认值后，入口必须校验环境变量。"""
    src = (ROOT / "tests" / "live" / "package_validation.py").read_text(encoding="utf-8")
    assert "os.environ.get('ANDROID_SERIAL', '')" in src
    assert "os.environ.get('WEAKNET_PC_IP', '')" in src
    assert "parser.error(" in src, "缺环境变量时必须显式报错，不能静默连一台不存在的手机"
