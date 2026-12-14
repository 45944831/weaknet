# -*- coding: utf-8 -*-
"""测试资产登记门禁：杜绝「写了测试但永不在执行链」的死测试。

背景
----
审计发现 86 个 `tests/_t_*.py` 中约一半从不被任何门禁引用。`pytest.ini` 的
`python_files = test_*.py` 收集不到它们，只有被 `tools/check_all.py` 显式编排、
或被其它脚本 import 复用时才会真正执行。结果是这些脚本写完后就再没跑过 ——
「测试没测出来」的根因之一（用户级记忆的八类失效模式第 2 类）。

本脚本把「每个 _t_*.py 都必须有归宿」变成可检查的门禁：

  I1 每个 `_t_*.py` 必须满足以下之一：
       a. 被 `tools/check_all.py` 的 LAYERS / CONDITIONAL / DEVICE_MANUAL 编排；
       b. 被其它 Python 文件 import 复用（helper 模块）；
       c. 文件头含 `# @probe: <原因>` 显式声明为一次性探针。
  I2 `@probe` 必须带原因（空原因视为未登记）；
  I3 登记为「一次性探针」的脚本若后来被编排/import，必须删掉标注（防白名单腐烂）；
  I4 一次性探针总数不得超过 REGISTRY 上限，且必须逐条登记理由（防批量豁免）。

一次性探针是合法资产：它们记录了某次事故的复现步骤，但不适合进日常门禁
（需真机、需外网、耗时长、或验证的是已清理的历史状态）。要求写清原因，
是为了让「为什么这个测试不跑」这句话有据可查，而不是沉默地烂在那里。

用法：
    python tests/_t_inventory.py
    python tests/_t_inventory.py --list
"""
import argparse
import ast
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# I4：一次性探针登记上限。首轮登记实测 61 个（审计确认的历史死测试），
# 上限取 65 留少量余量；它只用于阻止未来无理由继续堆积，每新增一个都必须
# 在脚本头写清 @probe 原因。若某天真逼近上限，应把高价值脚本纳入执行链、
# 或删除已彻底过期的探针，而不是简单调大这个数字。
MAX_PROBES = 65

PROBE_RE = re.compile(r"^\s*#\s*@probe\s*:\s*(.+?)\s*$", re.M | re.I)


def _referenced_by_check_all():
    """从 check_all.py 的源码里抽被编排的脚本名（不 import，避免副作用）。"""
    src = io.open(str(ROOT / "tools" / "check_all.py"), encoding="utf-8").read()
    return set(re.findall(r"tests/(_t_[a-zA-Z0-9_]+)\.py", src))


def _imported_helpers():
    """抽被其它 .py import 的 _t_* 模块名（helper）。"""
    names = set()
    for p in list(TESTS.rglob("*.py")) + list((ROOT / "tools").rglob("*.py")):
        if "__pycache__" in str(p):
            continue
        try:
            tree = ast.parse(io.open(str(p), encoding="utf-8").read())
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.startswith("_t_"):
                        names.add(a.name)
            elif isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("_t_"):
                names.add(n.module)
    return names


def _probe_reason(path):
    """读文件头（前 30 行）找 @probe 标注，返回原因或 None。"""
    with io.open(str(path), encoding="utf-8", errors="replace") as f:
        head = "".join([next(f, "") for _ in range(30)])
    m = PROBE_RE.search(head)
    return m.group(1).strip() if m else None


def check(list_only=False):
    scripts = sorted(p for p in TESTS.rglob("_t_*.py") if "__pycache__" not in str(p))
    scheduled = _referenced_by_check_all()
    helpers = _imported_helpers()
    problems = []
    probes = {}

    for p in scripts:
        name = p.stem
        reason = _probe_reason(p)
        if name in scheduled or name in helpers:
            # I3：已被执行却还标着「一次性探针」，标注已过期
            if reason:
                problems.append("I3 %s 已被门禁编排/import，@probe 标注应删除：%s" % (name, reason))
            continue
        if not reason:
            problems.append("I1 %s 无归宿：未被 check_all.py 编排、未被 import、无 @probe 标注" % name)
        elif not reason or len(reason) < 4:
            problems.append("I2 %s 的 @probe 原因过短：%r" % (name, reason))
        else:
            probes[name] = reason

    if len(probes) > MAX_PROBES:
        problems.append("I4 一次性探针 %d 个超过上限 %d，必须收敛" % (len(probes), MAX_PROBES))

    if list_only:
        print("测试资产清单（共 %d 个 _t_*.py）\n" % len(scripts))
        print("[已编排] %d 个" % len(scheduled & {p.stem for p in scripts}))
        for n in sorted(scheduled & {p.stem for p in scripts}):
            print("  - %s" % n)
        print("\n[被 import 复用] %d 个" % len(helpers & {p.stem for p in scripts}))
        for n in sorted(helpers & {p.stem for p in scripts}):
            print("  - %s" % n)
        print("\n[一次性探针] %d 个" % len(probes))
        for n, r in sorted(probes.items()):
            print("  - %-32s %s" % (n, r))
        return 0

    if problems:
        print("测试资产登记发现 %d 个问题：" % len(problems))
        for x in problems:
            print("  " + x)
        print("\n修复方式：在脚本前 30 行加 `# @probe: <原因>`，或把它加入 check_all.py，"
              "或让别的脚本 import 复用它。")
        return 1
    print("测试资产登记通过：%d 个脚本（编排 %d / 复用 %d / 一次性探针 %d）"
          % (len(scripts), len(scheduled & {p.stem for p in scripts}),
             len(helpers & {p.stem for p in scripts}), len(probes)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="测试资产（_t_*.py）登记门禁")
    ap.add_argument("--list", action="store_true", help="打印清单")
    args = ap.parse_args(argv)
    return check(list_only=args.list)


if __name__ == "__main__":
    sys.exit(main())
