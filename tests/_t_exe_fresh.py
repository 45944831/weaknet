# -*- coding: utf-8 -*-
"""校验 WeakNet.exe 的全部产品模块、GUI 入口及内嵌构建清单。

背景：EXE 是 PyInstaller 单文件产物，源码改了但忘了重新打包时，功能测试仍可能
大部分通过（改动往往是边角逻辑），发布物却已经和仓库对不上。这里直接解包
CArchive -> PYZ -> marshal，把每个 code object 的语义逐属性比对。

为什么不用字节级 marshal 比对：marshal 会复用内部引用（ref flag），同样的
code object 在不同序列化顺序下字节不同，字节比对会大量假阳性。必须递归比
co_code / co_names / co_varnames / co_consts / co_lnotab 等语义属性。
"""
import os
import sys

# 仓库根：本文件在 <repo>/tests/ 下，向上两级即仓库根。
# 用相对定位而不是写死绝对路径，换机器/换目录也能直接跑。
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

import marshal
import hashlib
import json
from pathlib import Path
import struct
import sys
import types
import zlib




# 正式产物按 docs/build.md 直接落在仓库根（--distpath .）；
# 旧的 dist/ 是 PyInstaller 默认输出目录，留着兼容老流程。
_CANDIDATES = [sys.argv[1]] if len(sys.argv) > 1 else [
    os.path.join(ROOT, "WeakNet.exe"),
    os.path.join(ROOT, "dist", "WeakNet.exe"),
]
EXE = next((p for p in _CANDIDATES if os.path.isfile(p)), _CANDIDATES[0])
MAGIC = b"MEI\014\013\012\013\016"

# product_manifest 覆盖产品代码与资源，并确认包含 _engine_modules 的引擎清单。
# 不只扫描 PYZ：GUI 入口在 CArchive scripts 中，也必须参与比对。
sys.path.insert(0, os.path.join(HERE))
sys.path.insert(0, ROOT)
import _engine_modules as _EM  # inventory must also cover all registered engine modules
from product_manifest import python_sources, packaged_sources  # noqa: E402


def load_archive(path):
    data = open(path, "rb").read()
    idx = data.rfind(MAGIC)
    if idx < 0:
        raise SystemExit("找不到 CArchive cookie（不是 PyInstaller 产物？）")
    cookie = data[idx:idx + 24 + 64]
    # 注意是大端：实测 lengthofPackage 字段读作 0x009f108e（大端 10424462 ≈ 10MB）才合理，
    # 小端会得到 23 亿这种不可能的值。start = filesize - lengthofPackage 时
    # toc 终点正好落在 magic 上，可作为校验。
    _magic, pkg_len, toc_off, toc_len, pyver = struct.unpack(">8sIIII", cookie[:24])
    start = len(data) - pkg_len
    toc = data[start + toc_off:start + toc_off + toc_len]
    entries, p = {}, 0
    while p < len(toc):
        (elen,) = struct.unpack(">I", toc[p:p + 4])
        if elen <= 18 or p + elen > len(toc):
            break
        (off, clen, ulen) = struct.unpack(">III", toc[p + 4:p + 16])
        flag = toc[p + 16]
        typ = toc[p + 17: p + 18].decode("latin1")
        name = toc[p + 18: p + elen].rstrip(b"\0").decode("latin1")
        entries[name] = (start + off, clen, ulen, flag, typ)
        p += elen
    return data, entries, pyver


def read_entry(data, e):
    off, clen, ulen, flag, _typ = e
    raw = data[off:off + clen]
    return zlib.decompress(raw) if flag else raw


def pyz_modules(data, entries):
    """PYZ 结构：'PYZ\\0' + pymagic(4) + toc_offset(4) + ... + marshal(dict)。
    dict 值 = (typecode, pos, length)，pos 相对 PYZ 起点，数据是 zlib 压缩的 marshal。
    """
    for name, e in entries.items():
        if e[4] == "z":
            blob = read_entry(data, e)
            if blob[:4] != b"PYZ\0":
                continue
            toc_off = struct.unpack("!I", blob[8:12])[0]
            toc = marshal.loads(blob[toc_off:])
            out = {}
            # PyInstaller 6.x 的 TOC 是 list[(name, (typecode, pos, length))]，
            # 不是 dict —— 老版本才是 dict，按 dict 写会拿到 list 直接崩。
            for name, val in toc:
                _typ, pos, length = val[0], val[1], val[2]
                out[name] = zlib.decompress(blob[pos:pos + length])
            return out
    return {}


def cmp_code(a, b, path, diffs, depth=0):
    for attr in ("co_code", "co_names", "co_varnames", "co_freevars",
                 "co_cellvars", "co_argcount", "co_flags", "co_lnotab",
                 "co_name", "co_stacksize", "co_kwonlyargcount", "co_posonlyargcount",
                 "co_exceptiontable"):
        va, vb = getattr(a, attr, None), getattr(b, attr, None)
        if va != vb:
            diffs.append("%s.%s 不同" % (path, attr))
    ca, cb = a.co_consts, b.co_consts
    if len(ca) != len(cb):
        diffs.append("%s.co_consts 长度 %d vs %d" % (path, len(ca), len(cb)))
        return
    for i, (x, y) in enumerate(zip(ca, cb)):
        if isinstance(x, types.CodeType) and isinstance(y, types.CodeType):
            cmp_code(x, y, "%s.<const%d:%s>" % (path, i, getattr(x, "co_name", "?")), diffs, depth + 1)
        elif isinstance(x, types.CodeType) != isinstance(y, types.CodeType):
            diffs.append("%s.const[%d] 类型不同" % (path, i))
        elif x != y:
            diffs.append("%s.const[%d] 值不同: %r vs %r" % (path, i, str(x)[:40], str(y)[:40]))


def main():
    data, entries, pyver = load_archive(EXE)
    print("CArchive: %d 条目, pyver=%d" % (len(entries), pyver))
    mods = pyz_modules(data, entries)
    print("PYZ 模块数: %d" % len(mods))

    bad = 0
    assert set(_EM.ENGINE_MODULES).issubset(python_sources(ROOT))
    for rel in python_sources(ROOT):
        name = rel[:-3].replace("/", ".")
        if name.endswith(".__init__"):
            name = name[:-9]
        raw = mods.get(name)
        if raw is None and name in entries and entries[name][4] == "s":
            raw = read_entry(data, entries[name])
        if raw is None:
            print("FAIL  EXE 内没有 %s 模块" % name)
            bad += 1
            continue
        path = os.path.join(ROOT, rel)
        exe_code = marshal.loads(raw)
        src_code = compile(open(path, "rb").read(), path, "exec")
        diffs = []
        cmp_code(exe_code, src_code, name, diffs)
        n_func = sum(1 for c in exe_code.co_consts if isinstance(c, types.CodeType))
        if diffs:
            print("FAIL  %s 与源码不一致（%d 处）：" % (rel, len(diffs)))
            for d in diffs[:15]:
                print("   -", d)
            bad += 1
        else:
            print("PASS  %s 语义一致（顶层子对象 %d 个）" % (rel, n_func))
    try:
        manifest = json.loads(read_entry(data, entries["source_manifest.json"]))
        hashes = {p: hashlib.sha256((Path(ROOT) / p).read_bytes()).hexdigest()
                  for p in packaged_sources(ROOT)}
        digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        if manifest.get("files") != hashes or manifest.get("source_sha256") != digest:
            print("FAIL  EXE 源码/资源构建清单与当前内容不一致")
            bad += 1
        else:
            print("PASS  EXE 内嵌构建清单（%d 项）与源码/GUI/资源一致" % len(hashes))
    except (KeyError, ValueError) as exc:
        print("FAIL  EXE 缺少有效构建清单: %s" % exc)
        bad += 1
    # 术语表是数据文件，不进 PYZ：必须确认它真的在 CArchive 里且内容与仓库一致，
    # 否则 WEAKNET_LANG=en 在 EXE 中会静默读不到表、全部回退中文。
    gloss_entry = next((e for name, e in entries.items()
                        if name.replace("\\", "/") == "i18n/glossary.json"), None)
    if gloss_entry is None:
        print("FAIL  EXE 内没有 i18n/glossary.json（WEAKNET_LANG=en 会静默失效）")
        bad += 1
    elif read_entry(data, gloss_entry) != (Path(ROOT) / "i18n" / "glossary.json").read_bytes():
        print("FAIL  EXE 内 i18n/glossary.json 与仓库内容不一致")
        bad += 1
    else:
        print("PASS  EXE 内含 i18n/glossary.json（多语言术语表已打包且内容一致）")
    if bad:
        return 1
    print("PASS  EXE 内嵌产品代码（%d 个模块）与当前源码语义完全一致"
          % len(python_sources(ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
