# -*- coding: utf-8 -*-
# @probe: 历史一次性探针，验证的临时状态已清理；保留供事故复盘
"""模块导入顺序门禁：每个引擎模块都必须能独立导入，且兄弟模块不许反向 import 门面。

为什么要单独一道门禁
--------------------
循环依赖的典型症状是「谁先被 import 决定成败」：先 `import weaknet` 能跑，
先 `import wn_proc` 就 `ImportError: cannot import name ... from partially
initialized module`。**这在测试里看不出来**——所有测试、EXE 入口、控制脚本
都是先 `import weaknet`，那条死锁路径永远走不到，于是缺陷可以潜伏很久。

2026-12-10 实测过：解环前 `import wn_spec` / `import wn_proc` 两个都炸，
而 1373 条测试全绿。

两条规则
--------
* **I1 独立导入**：每个 `ENGINE_MODULES` 里的模块，在**独立子进程**里
  `import <module>` 必须成功。用子进程而不是同进程循环，是因为同进程第二次
  import 会命中 `sys.modules` 缓存，掩盖「先导入谁」的差异。
* **I2 无反向边**：`wn_*.py` 的模块级不许出现 `import weaknet` / `from weaknet
  import`。依赖只能单向：`wn_conf → wn_base → wn_spec → wn_state → wn_proc →
  weaknet`。门面可以 re-export 兄弟模块的符号，反过来不行。

函数体内的延迟 import 也不允许：那只是把死锁从 import 期推到调用期，而且
`_t_patch_runtime` 管不到它。

用法
----
    python tests/_t_import_order.py
"""
import ast
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import _engine_modules as E  # noqa: E402


def try_import(mod):
    """在独立子进程里 import 一个模块，返回 (returncode, 最后一行错误)。"""
    p = subprocess.run([sys.executable, "-c", "import %s" % mod],
                       cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    if p.returncode == 0:
        return 0, ""
    lines = [ln for ln in (p.stderr or "").strip().splitlines() if ln.strip()]
    return p.returncode, (lines[-1] if lines else "(无错误输出)")


def reverse_imports(path):
    """该模块里对门面的 import 行号（模块级与函数体内都算）。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "weaknet" or a.name.startswith("weaknet."):
                    hits.append(n.lineno)
        elif isinstance(n, ast.ImportFrom) and n.module:
            if n.module == "weaknet" or n.module.startswith("weaknet."):
                hits.append(n.lineno)
    return hits


def main():
    bad = 0
    print("I1 每个引擎模块都能独立导入（独立子进程）")
    for rel in E.ENGINE_MODULES:
        mod = rel[:-3]
        rc, err = try_import(mod)
        if rc == 0:
            print("  PASS  import %-12s" % mod)
        else:
            bad += 1
            print("  FAIL  import %-12s %s" % (mod, err))

    print("I2 兄弟模块不反向 import 门面（%s）" % E.FACADE)
    for rel in E.ENGINE_MODULES:
        if rel == E.FACADE:
            continue
        lines = reverse_imports(ROOT / rel)
        if lines:
            bad += 1
            print("  FAIL  %s 第 %s 行 import 了 weaknet —— 依赖只能单向"
                  % (rel, "、".join(str(n) for n in lines)))
        else:
            print("  PASS  %-12s 无反向边" % rel)

    if bad:
        print("\n%d 处失败：循环依赖会让「先 import 谁」决定成败，"
              "而测试永远先 import 门面，掩盖问题。" % bad)
        return 1
    print("\nPASS  %d 个引擎模块可独立导入，且依赖单向无环" % len(E.ENGINE_MODULES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
