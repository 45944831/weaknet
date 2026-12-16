# -*- coding: utf-8 -*-
"""Python 3.8 兼容门禁（语法 + 最常用 3.9+ API，可本地独立跑）。

为什么需要它
------------
README 声明支持 Python 3.8+，但 CI 的所有 job 都跑 3.10。`feature_version=(3, 8)`
能拦住 3.10+ 才合法的语法（match、括号化上下文管理器等）被悄悄写进来。

语法能过 3.8 不代表能跑：`asyncio.to_thread`、`str.removeprefix`、
`functools.cache` 这类 3.9+ 才有的 API 在 3.8 上会运行时 AttributeError。
这里额外做一层**常用 3.9+ API 的 AST 扫描**（只列误报低的一小撮，不是穷举）；
完整的版本差异仍以真跑 3.8 为准，成本高、暂不做。

排除的目录与 CI 一致：构建中间产物、归档、本地 SDK、系统临时目录不是仓库源码。

用法：`py -3 tools/check_py38.py`。退出码 0 = 全部兼容，1 = 有不兼容项。
"""
import ast
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# 被 check_all.py 当管道捕获时 Python 默认按 locale（GBK）输出，中文会乱码。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SKIP_DIR_NAMES = {
    "_archive", "_tmp", "_joblog_extract", "__pycache__",
    ".git", ".ruff_cache", ".hypothesis", "site-packages",
}
SKIP_PATH_MARKERS = ("android/sdk", "_build")

# 3.9+ 才有的常用 API（属性访问形式：module.attr）
API_ATTRS = {
    "asyncio": {"to_thread": "3.9"},
    "functools": {"cache": "3.9"},
    "math": {"lcm": "3.9", "nextafter": "3.9", "ulp": "3.9"},
}
# 3.9+ 才有的字符串方法（x.removeprefix / x.removesuffix）
API_METHODS = {"removeprefix": "3.9", "removesuffix": "3.9"}
# 3.9+ 才有的标准库模块
API_MODULES = {"zoneinfo": "3.9", "graphlib": "3.9"}


def _skip_path(rel):
    parts = rel.split("/")
    if any(p in SKIP_DIR_NAMES or p.startswith("_build") for p in parts):
        return True
    return any(m in rel for m in SKIP_PATH_MARKERS)


def api_findings(tree):
    """返回 [(行号, 说明)]：源码里用到的 3.9+ 常用 API。"""
    mods = {}     # 本地名 → 模块名（import asyncio as aio）
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                top = a.name.split(".")[0]
                if top in API_MODULES:
                    out.append((n.lineno, "import %s（Python %s+）"
                                % (a.name, API_MODULES[top])))
                mods[a.asname or top] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names:
                if n.module in API_MODULES:
                    out.append((n.lineno, "from %s import %s（Python %s+）"
                                % (n.module, a.name, API_MODULES[n.module])))
                elif a.name in API_ATTRS.get(n.module, {}):
                    out.append((n.lineno, "%s.%s（Python %s+）"
                                % (n.module, a.name,
                                   API_ATTRS[n.module][a.name])))
        elif isinstance(n, ast.Attribute):
            if n.attr in API_METHODS:
                out.append((n.lineno, ".%s（Python %s+）"
                            % (n.attr, API_METHODS[n.attr])))
            elif isinstance(n.value, ast.Name):
                mod = mods.get(n.value.id)
                if mod and n.attr in API_ATTRS.get(mod, {}):
                    out.append((n.lineno, "%s.%s（Python %s+）"
                                % (mod, n.attr, API_ATTRS[mod][n.attr])))
    return out


def scan():
    """返回不兼容项列表（相对路径:行号: 原因）。"""
    bad = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel_dir = pathlib.Path(dirpath).relative_to(ROOT).as_posix()
        if rel_dir == ".":
            rel_dir = ""
        dirnames[:] = [d for d in dirnames
                       if not _skip_path((rel_dir + "/" + d).lstrip("/"))]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            s = (rel_dir + "/" + name).lstrip("/")
            if _skip_path(s):
                continue
            p = pathlib.Path(dirpath) / name
            try:
                src = p.read_text(encoding="utf-8")
                tree = ast.parse(src, filename=s, feature_version=(3, 8))
            except (SyntaxError, UnicodeDecodeError) as exc:
                bad.append("%s: %s" % (s, exc))
                continue
            seen = set()
            for lineno, msg in sorted(api_findings(tree)):
                if (lineno, msg) in seen:
                    continue
                seen.add((lineno, msg))
                bad.append("%s:%d: %s" % (s, lineno, msg))
    return bad


def main():
    bad = scan()
    if bad:
        print("Python 3.8 兼容检查不通过（语法或 3.9+ API，README 声明 3.8+）：")
        print("\n".join(bad))
        return 1
    print("Python 3.8 兼容校验通过：全仓 *.py 语法 + 常用 3.9+ API，"
          "跳过构建/归档/SDK 目录")
    return 0


if __name__ == "__main__":
    sys.exit(main())
