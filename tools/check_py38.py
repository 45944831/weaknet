# -*- coding: utf-8 -*-
"""Python 3.8 语法兼容门禁（从 CI 的 py38-syntax job 抽出，可本地独立跑）。

为什么需要它
------------
README 声明支持 Python 3.8+，但 CI 的所有 job 都跑 3.10。`feature_version=(3, 8)`
能拦住 3.10+ 才合法的语法（match、括号化上下文管理器等）被悄悄写进来。
注意它**不管**「3.9 才有的 API」（如 `dict | dict`、`str.removeprefix`），
那类要靠真跑 3.8 才能发现，成本高、暂不做。

排除的目录与 CI 一致：构建中间产物、归档、本地 SDK、系统临时目录不是仓库源码。

用法：`py -3 tools/check_py38.py`。退出码 0 = 全部兼容，1 = 有不兼容语法。
"""
import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# 被 check_all.py 当管道捕获时 Python 默认按 locale（GBK）输出，中文会乱码。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SKIP = ("_build", "_archive", "_tmp", "_joblog_extract",
        "android/sdk", "__pycache__", ".git/", "site-packages")


def scan():
    """返回不兼容文件列表（相对路径: 原因）。"""
    bad = []
    for p in ROOT.rglob("*.py"):
        s = p.relative_to(ROOT).as_posix()
        if any(k in s for k in SKIP):
            continue
        try:
            ast.parse(p.read_text(encoding="utf-8"), filename=s,
                      feature_version=(3, 8))
        except (SyntaxError, UnicodeDecodeError) as exc:
            bad.append("%s: %s" % (s, exc))
    return bad


def main():
    bad = scan()
    if bad:
        print("Python 3.8 语法不兼容（README 声明 3.8+）：")
        print("\n".join(bad))
        return 1
    print("Python 3.8 语法校验通过：全仓 *.py，跳过构建/归档/SDK 目录")
    return 0


if __name__ == "__main__":
    sys.exit(main())
