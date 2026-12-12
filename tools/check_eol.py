# -*- coding: utf-8 -*-
"""检查已跟踪文本文件是否遵守 `.gitattributes` 的 LF 约定。

为什么单独做
------------
`spec/spec.json` 的 SHA-256 是双端生成物的唯一真源。Windows 上 `core.autocrlf=true`
会把 LF 检出成 CRLF，同一份规格算出两个 hash，CI 的「生成物过期」校验误判。
`.gitattributes` 已钉死 `eol=lf`，但历史文件里仍可能残留混合行尾；本脚本让这件事
在本地和 CI 都能被明确拦住，而不是等到 hash 漂移后再排查。

用法：`python tools/check_eol.py`。退出码 0 表示干净，1 表示发现 CRLF / 裸 CR。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 这些后缀即使没有 NUL 字节也按二进制处理（.gitattributes 的 binary 清单同源）。
BINARY_SUFFIXES = {
    ".exe", ".apk", ".png", ".ico", ".jpg", ".jpeg", ".gif", ".zip",
    ".jar", ".dex", ".keystore", ".jks", ".idsig", ".docx", ".pdf",
}


def tracked_files():
    """返回仓库已跟踪文件路径（相对仓库根，POSIX 风格）。"""
    out = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-files", "-z"])
    return [n.decode("utf-8") for n in out.split(b"\0") if n]


def scan():
    """返回 [(相对路径, CRLF 数, 裸 LF 数, 裸 CR 数), ...]。"""
    bad = []
    for rel in tracked_files():
        p = ROOT / rel
        if not p.is_file() or p.suffix.lower() in BINARY_SUFFIXES:
            continue
        data = p.read_bytes()
        if b"\0" in data[:8192]:
            continue
        crlf = data.count(b"\r\n")
        lf = data.count(b"\n") - crlf
        cr = data.count(b"\r") - crlf
        if crlf or cr:
            bad.append((rel, crlf, lf, cr))
    return bad


def main():
    bad = scan()
    if not bad:
        print("行尾检查通过：%d 个已跟踪文本文件均为 LF" % len(tracked_files()))
        return 0
    print("发现 %d 个文件含 CRLF / 裸 CR，与 .gitattributes 的 eol=lf 不一致：" % len(bad))
    for rel, crlf, lf, cr in bad:
        print("  %s (CRLF=%d, LF=%d, bare CR=%d)" % (rel, crlf, lf, cr))
    print("修复：将 CRLF / 裸 CR 统一替换为 LF 后重新运行；不要只改 .gitattributes。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
