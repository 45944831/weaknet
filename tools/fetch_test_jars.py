# -*- coding: utf-8 -*-
"""下载并校验纯 JDK 测试专用 jar（不进 APK）。

两个用途：
1. `android/_jw/lib/json-20240303.jar`（官方 org.json）：
   桌面 JVM 测试时放在 android.jar 之前，让 JSON/Profile 桥接类不再落到
   android.jar 的 Stub（org.json 在 android.jar 里只有 "Stub!" 实现）。
2. `android/_jw/lib/jacocoagent.jar` + `jacococli.jar`（JaCoCo 0.8.12）：
   给纯 JDK Java 单测挂 `-javaagent` 统计行/分支覆盖率，补上 Java 端
   没有覆盖率度量的盲区。

来源固定为 Maven Central / JaCoCo 官方 GitHub Release，下载后校验
SHA-256，不匹配直接报错且不覆盖已有文件。已存在且哈希正确则跳过（幂等）。

用法：`D:/python/python.exe tools/fetch_test_jars.py`
"""
import hashlib
import io
import os
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "android", "_jw", "lib")

JSON_URL = "https://repo1.maven.org/maven2/org/json/json/20240303/json-20240303.jar"
JSON_SHA256 = "3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed"
JACOCO_ZIP_URL = "https://github.com/jacoco/jacoco/releases/download/v0.8.12/jacoco-0.8.12.zip"
JACOCO_ZIP_SHA256 = "35cf2a2b8937659ecbc8d0d3902dfa7f55b7ed2250e82424036a3e1d12462cd7"
# 解压后要落盘的成员：(zip 内路径, 本地文件名, 期望 SHA-256)
JACOCO_MEMBERS = [
    ("lib/jacocoagent.jar", "jacocoagent.jar",
     "115e8e6e6593ca3a9892dfef695df4d487c706e59e71e64dc0ab95716ee02622"),
    ("lib/jacococli.jar", "jacococli.jar",
     "594c01125b84864a7fc5a9efab19b71b7de36b27346863f6d7cd0cd45400ceb0"),
]


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _download(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": "weaknet-test-jars/1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
        return resp.read()


def _write_verified(path, data, expected):
    got = sha256_bytes(data)
    if got != expected:
        raise SystemExit("校验失败 %s：期望 %s，实际 %s" % (path, expected, got))
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    print("OK  %s  (%d B, sha256=%s)" % (os.path.relpath(path, ROOT), len(data), got[:12]))


def _already_ok(path, expected):
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        return sha256_bytes(f.read()) == expected


def main():
    os.makedirs(LIB, exist_ok=True)
    json_path = os.path.join(LIB, "json-20240303.jar")
    if _already_ok(json_path, JSON_SHA256):
        print("SKIP 已有 org.json：%s" % os.path.relpath(json_path, ROOT))
    else:
        _write_verified(json_path, _download(JSON_URL), JSON_SHA256)

    need_jacoco = [
        (member, name, expected)
        for member, name, expected in JACOCO_MEMBERS
        if not _already_ok(os.path.join(LIB, name), expected)
    ]
    if not need_jacoco:
        print("SKIP 已有 JaCoCo agent/cli")
        return 0
    data = _download(JACOCO_ZIP_URL)
    got = sha256_bytes(data)
    if got != JACOCO_ZIP_SHA256:
        raise SystemExit("JaCoCo 归档校验失败：期望 %s，实际 %s" % (JACOCO_ZIP_SHA256, got))
    zf = zipfile.ZipFile(io.BytesIO(data))
    for member, name, expected in need_jacoco:
        _write_verified(os.path.join(LIB, name), zf.read(member), expected)
    return 0


if __name__ == "__main__":
    sys.exit(main())
