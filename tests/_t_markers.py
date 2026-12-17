# -*- coding: utf-8 -*-
"""测试 marker 完整性门禁：每个 test_*.py 必须有明确归属档位。

背景
----
pytest.ini 定义了四种 marker（unit / integration / perf / device），`addopts`
默认排除 perf 与 device。二次从零复查发现曾有 358 条测试（29 个文件）没有
marker：它们既不属于 `-m unit` 也不属于 `-m integration`，CI 的 3.12 单元
对拍名义上「全量 unit」，实际漏掉一半。本门禁把「每个测试文件必须有档位」
变成可执行检查，防止新增文件再次漏标。

规则
----
M1 每个 `tests/**/test_*.py` 顶层必须有 `pytestmark = pytest.mark.<档位>`；
   允许单个用例用 `@pytest.mark.*` 精确标注，但文件级至少有一个 pytestmark。
M2 档位只能是 pytest.ini 声明的四种之一。
M3 四种档位都必须至少有一个文件使用（防止某档位定义后从未生效）。

用法：
    python tests/_t_markers.py
"""
import argparse
import ast
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
VALID = {"unit", "integration", "perf", "device"}


def _marker_of(path):
    """返回文件级 pytestmark 的档位集合；没有则空集合。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    marks = set()
    for node in tree.body:
        # pytestmark = pytest.mark.unit
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "pytestmark":
                    v = node.value
                    # pytest.mark.unit 或多标记 [pytest.mark.x, ...]
                    if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Attribute) \
                            and v.value.attr == "mark":
                        marks.add(v.attr)
                    elif isinstance(v, (ast.List, ast.Tuple)):
                        for elt in v.elts:
                            if isinstance(elt, ast.Attribute) and isinstance(elt.value, ast.Attribute) \
                                    and elt.value.attr == "mark":
                                marks.add(elt.attr)
                    elif isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute):
                        marks.add(v.func.attr)
        # pytestmark: pytest.mark = pytest.mark.unit（变量注解形式少见，兼容）
    return marks


def check(tests_dir=TESTS):
    errors = []
    usage = defaultdict(list)
    files = sorted(tests_dir.rglob("test_*.py"))
    for p in files:
        if "__pycache__" in str(p):
            continue
        try:
            marks = _marker_of(p)
        except (SyntaxError, UnicodeDecodeError) as e:
            errors.append("无法解析 %s：%s" % (p.relative_to(ROOT), e))
            continue
        if not marks:
            errors.append("M1 %s 没有文件级 pytestmark" % p.relative_to(ROOT))
            continue
        bad = marks - VALID
        if bad:
            errors.append("M2 %s 使用未声明的档位：%s" % (p.relative_to(ROOT), sorted(bad)))
        for m in marks & VALID:
            usage[m].append(str(p.relative_to(ROOT)))
    missing = VALID - set(usage)
    if missing:
        errors.append("M3 下列档位没有任何文件使用：%s" % sorted(missing))
    return errors, usage, len(files)


def main(argv=None):
    ap = argparse.ArgumentParser(description="检查所有 test_*.py 的 marker 归属")
    ap.add_argument("--list", action="store_true", help="打印每个档位的文件数")
    args = ap.parse_args(argv)
    errors, usage, total = check()
    if args.list:
        for m in sorted(VALID):
            print("%s: %d 个文件" % (m, len(usage.get(m, []))))
    if errors:
        for e in errors:
            print(e)
        print("marker 门禁失败：%d 个问题（共检查 %d 个测试文件）" % (len(errors), total))
        return 1
    print("marker 门禁通过：%d 个测试文件全部归属四档，无遗漏" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
