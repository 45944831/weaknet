#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 WinDivert 2.2.2 官方二进制放到 drivers/windivert/（整机接管的可选依赖）。

Windows 整机接管（``weaknet --tun`` / ``POST /api/tun``）需要 WinDivert 的
``WinDivert.dll`` + ``WinDivert64.sys``（或 32 位对应文件）。它们是官方签名
驱动，按 LGPLv3 分发，**不随本仓库入库**：由使用者自己下载并放在

    <仓库>/drivers/windivert/        （源码直跑）
    <EXE 所在目录>/drivers/windivert/  （发布包）

也可设置 ``WEAKNET_WINDIVERT_DIR`` 指向任意目录。工具不会改代理/控制口，
不引入任何鉴权或令牌，且不需要管理员权限（真正开启 TUN 时才需要）。

用法::

    python tools/fetch_windivert.py                 # 下载并解出当前架构所需文件
    python tools/fetch_windivert.py --arch x86      # 明确取 32 位
    python tools/fetch_windivert.py --sha256 <hex>  # 用户提供官方摘要时强校验
    python tools/fetch_windivert.py --check         # 只检查本地是否齐备

网络说明：本机实测 GitHub Release 下载因 TLS 握手失败（schannel / EOF），
不掩盖失败，也不关闭证书校验。可先把 zip 手动放到 ``drivers/windivert/``
再执行 ``--check``；或设置 ``SSL_CERT_FILE`` 指向可信 CA 后重试。
GitHub Release 页面未公开 zip 的 digest，因此工具只做**大小校验**（405137 B）
并打印实际 sha256 供人工核对；传 ``--sha256`` 后才做强校验。
"""
import argparse
import hashlib
import os
import shutil
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "drivers" / "windivert"
VERSION = "2.2.2"
URL = ("https://github.com/basil00/WinDivert/releases/download/"
       "v%s/WinDivert-%s-A.zip" % (VERSION, VERSION))
EXPECTED_SIZE = 405137          # GitHub Release API 公布的 asset.size
NEED = {"x64": ("WinDivert.dll", "WinDivert64.sys"),
        "x86": ("WinDivert.dll", "WinDivert32.sys")}


def arch_default():
    return "x64" if sys.maxsize > 2 ** 32 else "x86"


def sha256_of(path):
    h = hashlib.sha256()
    with open(str(path), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(dest=DEST, arch=None):
    """返回 (ok, 说明)；不修改任何文件。"""
    arch = arch or arch_default()
    files = [Path(dest) / n for n in NEED[arch]]
    missing = [str(p) for p in files if not p.is_file() or p.stat().st_size == 0]
    if missing:
        return False, "缺少驱动文件：%s" % "、".join(missing)
    return True, "已齐备（%s）：%s" % (arch, "、".join(p.name for p in files))


def fetch(url=URL, dest=DEST, arch=None, sha256=None, timeout=30):
    """下载 → 校验 → 解出当前架构的 dll/sys。返回 (ok, 说明)。"""
    arch = arch or arch_default()
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest / ("WinDivert-%s-A.zip" % VERSION)
    if not zpath.is_file() or zpath.stat().st_size != EXPECTED_SIZE:
        context = ssl.create_default_context()
        cafile = os.environ.get("SSL_CERT_FILE") or ""
        if cafile:
            context = ssl.create_default_context(cafile=cafile)
        req = urllib.request.Request(url, headers={"User-Agent": "WeakNet-fetch/1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
                data = r.read()
        except Exception as exc:
            return False, ("下载失败：%s。请手动从 %s 下载 zip 放到 %s 后重跑 "
                           "--check；不要关闭证书校验。" % (exc, url, zpath))
        if len(data) != EXPECTED_SIZE:
            return False, "下载大小 %d != 官方 %d，拒绝解压" % (len(data), EXPECTED_SIZE)
        zpath.write_bytes(data)
    got = sha256_of(zpath)
    if sha256 and got.lower() != sha256.lower().strip():
        return False, "sha256 不匹配：实际 %s，期望 %s" % (got, sha256)
    try:
        with zipfile.ZipFile(str(zpath)) as z:
            names = z.namelist()
            for target in NEED[arch]:
                candidates = [n for n in names
                              if n.lower().endswith("/" + target.lower())
                              or n.lower() == target.lower()]
                if not candidates:
                    return False, "zip 内找不到 %s（架构 %s）" % (target, arch)
                with z.open(candidates[0]) as src, open(str(dest / target), "wb") as out:
                    shutil.copyfileobj(src, out)
    except (zipfile.BadZipFile, OSError) as exc:
        return False, "解压失败：%s" % exc
    ok, why = check(dest, arch)
    if ok:
        (dest / "SOURCE.txt").write_text(
            "来源：%s\n版本：%s\n大小：%d 字节\nSHA-256：%s\n架构：%s\n"
            "许可：WinDivert 官方二进制，LGPLv3；请遵守其许可条款。\n"
            % (url, VERSION, EXPECTED_SIZE, got, arch), encoding="utf-8")
    return ok, why + "；zip sha256=%s%s" % (
        got, "" if sha256 else "（GitHub 未提供官方 digest，请自行核对）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="下载 WinDivert 官方驱动到 drivers/windivert/")
    ap.add_argument("--arch", choices=("x64", "x86"), default=arch_default())
    ap.add_argument("--sha256", default="", help="已知官方 zip sha256；给出后强校验")
    ap.add_argument("--check", action="store_true", help="只检查本地文件是否齐备")
    ap.add_argument("--dest", default=str(DEST), help="目标目录（默认 drivers/windivert）")
    args = ap.parse_args(argv)
    if args.check:
        ok, why = check(args.dest, args.arch)
        print(("OK " if ok else "FAIL ") + why)
        return 0 if ok else 1
    ok, why = fetch(dest=args.dest, arch=args.arch, sha256=args.sha256 or None)
    print(("OK " if ok else "FAIL ") + why)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
