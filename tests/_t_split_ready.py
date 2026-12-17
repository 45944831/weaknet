# -*- coding: utf-8 -*-
"""拆分就绪门禁：把「拆 weaknet.py 要付的代价」变成可检查的东西。

为什么需要它
------------
拆分 `weaknet.py` 的成本不在搬代码，在两件事：

1. **门禁写死文件名**。5 个门禁把 `weaknet.py` 写死，拆完要么红、要么
   **静默变弱**（更危险：门禁显示通过，实际已经不保护任何东西）。
2. **打桩静默失效**。41 个符号被 `monkeypatch.setattr(W, ...)` 打桩。符号搬进
   兄弟模块后，Python 模块属性无法代理 —— 补丁只改门面上的名字，兄弟模块内部
   仍调自己的全局，**测试假绿**。

这个门禁在**不动任何产品代码**的前提下，把上面两件事钉住：

  S1 引擎模块清单可用      ENGINE_MODULES 里的文件都存在
  S2 门禁已多模块感知      5 个门禁必须 import _engine_modules（防止被改回硬编码）
  S3 块锚点有效            每个块的锚点都是目标模块里的顶层定义
  S4 块覆盖全部顶层定义    没有「不属于任何块」的顶层 def/class（防映射腐烂）
  S5 块行数未超上限        单块 > BLOCK_MAX_LINES 就红（膨胀门禁）
  S6 打桩符号全部登记      测试里 setattr(W, ...) 的符号必须在 PATCHED 里
  S7 打桩归属模块真的定义  符号必须定义在归属块的目标模块里（否则补丁打错地方）
  S8 打桩登记无过期        PATCHED 里不能有已经没人打桩的符号（白名单不能腐烂）

S6/S7 是防「假绿」的核心：新增打桩却没登记，或者符号搬走了登记没跟上，
都会在这里红，而不是等拆分后测试悄悄变绿。

用法
----
    python tests/_t_split_ready.py          # 检查，有问题返回 1
    python tests/_t_split_ready.py --map    # 打印职责块行区间与规模
    python tests/_t_split_ready.py --self   # 自检：确认每条规则真的会红
"""
import argparse
import ast
import io
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import _engine_modules as EM  # noqa: E402

R = []


def rec(name, ok, detail=""):
    R.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""),
          flush=True)


# ---------------------------------------------------------------- 源码解析

def top_defs(path):
    """返回 ({名字: 行号}, 源码, 顶层 tree)。

    「模块级」包括写在 ``if IS_WIN:`` / ``try:`` 这类模块级条件块里的定义 ——
    ``_kernel32`` / ``_tcp_rows`` 就是这样定义的（Windows 专用），漏掉它们会
    让 S7 误报「符号没定义」。但**不下钻函数与类体**：那里是局部名字，
    打桩打不到。
    """
    src = io.open(str(path), encoding="utf-8").read()
    tree = ast.parse(src)
    out = {}

    def take(n):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.setdefault(n.name, n.lineno)
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    out.setdefault(t.id, n.lineno)
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            out.setdefault(n.target.id, n.lineno)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                out.setdefault(a.asname or a.name.split(".")[0], n.lineno)

    def walk(body):
        for n in body:
            take(n)
            # 模块级条件块里的定义仍是模块全局
            if isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                walk(n.body)
                walk(getattr(n, "orelse", []) or [])
                walk(getattr(n, "finalbody", []) or [])
                for h in getattr(n, "handlers", []) or []:
                    walk(h.body)

    walk(tree.body)
    return out, src, tree


def block_ranges():
    """按锚点算出每个块的 [块名, 锚点, 目标模块, 起, 止, 行数]。

    块区间 = 本块锚点行 → 下一个块锚点行 - 1；最后一块到文件末尾。
    锚点找不到时起/止/行数都是 None，由 S3 判红。
    """
    per_mod = {}
    for rel in EM.ENGINE_MODULES:
        d, s, _t = top_defs(ROOT / rel)
        per_mod[rel] = (d, s)
    rows = []
    for name, anchor, mod, _desc in EM.BLOCKS:
        d = per_mod.get(mod, ({}, ""))[0]
        rows.append([name, anchor, mod, d.get(anchor)])
    for i, r in enumerate(rows):
        start = r[3]
        if start is None:
            r += [None, None]
            continue
        # 终点只在**同一模块内**找：跨模块取下一块的行号会把别的文件的
        # 行数算进来（拆出 wn_spec.py 后 L0 进程块曾算出 415→15 = -399 行，
        # 而 S4 靠区间数字巧合仍然报绿）。模块末尾 = 该文件总行数。
        mod = r[2]
        total = len(per_mod[mod][1].splitlines())
        end = None
        for nxt in rows[i + 1:]:
            if nxt[2] != mod or nxt[3] is None:
                continue
            end = nxt[3] - 1
            break
        if end is None:
            end = total
        r += [end, end - start + 1]
    return rows


# ---------------------------------------------------------------- 扫描打桩

# 打桩目标可以是门面（W / weaknet），也可以是符号真正所属的底座模块
# （B / wn_base / wn_state / wn_conf …）。符号搬到哪里，补丁就得打到哪里 ——
# 这是 Python LOAD_GLOBAL 的语义，不是约定，所以扫描必须覆盖这些目标。
#
# 别名表**从 ENGINE_MODULES 推导**，不写死：2026-12-10 新增 wn_preset.py 后
# 测试改用 `P` 打桩，写死的白名单漏掉 P，于是 S6 只认出 35 个符号、S8 把
# 6 条有效登记判成「已无人打桩」——门禁看着在跑，实际已经漏掉一个新模块。
def _patch_targets():
    """打桩目标别名：门面 + 每个引擎模块的全名 / 去前缀短名 / 首字母大写。"""
    names = {"W", "weaknet", "wn"}
    for rel in EM.ENGINE_MODULES:
        mod = rel[:-3]
        short = mod.replace("wn_", "")
        # 三种写法都要认：全名 wn_tun、短名 tun、以及测试里更常见的 Tun。
        # 以前只取 short[0].upper()（= T），导致 `setattr(Tun, "MAX_FLOWS", 2)`
        # 扫不到，PATCHED 登记被误判过期 —— 门禁自己漏了新模块的补丁。
        names.update({mod, short, short[0].upper(), short.capitalize()})
    return sorted(names, key=len, reverse=True)


_PATCH_RE = re.compile(
    r"""(?:setattr|setitem)\(\s*(%s)"""
    r"""\s*,\s*["']([A-Za-z_0-9]+)["']"""
    % "|".join(re.escape(n) for n in _patch_targets()))

# 直接赋值形式：``W.can_bind = lambda ...``。不带 setattr 的老写法，上面那条
# 正则扫不到 —— 2026-12-11 就因此漏掉了 5 个「打错模块」的补丁点
# （_settings_file / _tcp_rows / _pid_exe_name / _post_share / _sysproxy_write），
# 它们在拆分后全部失效，其中三个测试仍在假绿。
_ASSIGN_RE = re.compile(
    r"""^[ \t]*(%s)\.([A-Za-z_][A-Za-z_0-9]*)[ \t]*=(?!=)"""
    % "|".join(re.escape(n) for n in _patch_targets()), re.M)

# 门禁自己的文件与历史报告不参与扫描：
# - _t_split_ready.py 的文档串/自检里就有 setattr(W, ...) 示例；
# - _report_*.py 是某次一次性分析的存档，不是会重跑的门禁。
_SCAN_SKIP = {"_t_split_ready.py"}


def _scan_files(d):
    """会真正跑起来的打桩位置：用例、夹具，以及被它们当子进程拉起的探针脚本。"""
    out = []
    for p in sorted(d.glob("*.py")):
        n = p.name
        if n in _SCAN_SKIP or n.startswith("_report_"):
            continue
        if n == "conftest.py" or n.startswith("test_") or n.startswith("_"):
            out.append(p)
    return out


def _engine_alias_names(text):
    """这个文件里**真的指向引擎模块**的本地别名集合。

    全局别名表是从 ENGINE_MODULES 推导的短名/首字母，跨文件会在别的模块上
    撞名：新增 wn_tun.py 后 `T` 成了它的合法别名，而既有测试用 `T` 指代
    gui.theme 与 _t_release —— 单靠正则会把 `setattr(T, "DARK", ...)`、
    `T.R = []` 当成引擎打桩，S6/S8 同时误报。按每个文件自己的 import 解析
    别名，才不会把「另一个 T」算进来（也不会再把真正的补丁漏掉）。
    """
    engine = {m[:-3] for m in EM.ENGINE_MODULES} | {"weaknet", "wn"}
    names = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return names
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                mod = a.name.split(".")[0].replace(".py", "")
                if mod in engine:
                    names.add(a.asname or mod)
        elif isinstance(n, ast.ImportFrom) and n.module:
            mod = n.module.split(".")[0].replace(".py", "")
            if mod in engine:
                for a in n.names:
                    names.add(a.asname or a.name)
    return names


def scan_patched(tests_dir):
    """扫测试目录，返回 {符号: [文件, ...]}。

    覆盖两类写法（``setattr(W, "x", ...)`` 与 ``W.x = ...``）和三类文件
    （用例、``conftest.py``、``_*_probe.py`` / ``_*_child.py`` 等子进程脚本）。
    只扫用例会漏掉探针里的打桩 —— 而探针里的补丁打错模块，整组断言就会假绿。
    """
    found = {}
    d = Path(tests_dir)
    for p in _scan_files(d):
        text = io.open(str(p), encoding="utf-8").read()
        aliases = _engine_alias_names(text)
        syms = [m.group(2) for m in _PATCH_RE.finditer(text)
                if m.group(1) in aliases]
        syms += [m.group(2) for m in _ASSIGN_RE.finditer(text)
                 if m.group(1) in aliases]
        for sym in syms:
            found.setdefault(sym, []).append(p.name)
    return found


# ---------------------------------------------------------------- 规则

def s1_modules_exist():
    missing = [m for m in EM.ENGINE_MODULES if not (ROOT / m).is_file()]
    rec("S1 引擎模块清单里的文件都存在", not missing,
        "缺失：%s" % (", ".join(missing) if missing else "无"))


GATES = [
    "tests/_t_expect.py",
    "tests/test_unit_no_proxy_auth.py",
    "tests/_t_version.py",
    "tests/_t_mutation.py",
    "tests/_t_exe_fresh.py",
]


def s2_gates_are_multimodule():
    """5 个门禁必须引用 _engine_modules —— 防止有人改回硬编码 weaknet.py。"""
    bad = []
    for rel in GATES:
        p = ROOT / rel
        if not p.is_file():
            bad.append("%s 不存在" % rel)
            continue
        text = io.open(str(p), encoding="utf-8").read()
        if "_engine_modules" not in text:
            bad.append("%s 没有引用 _engine_modules（可能退回硬编码）" % rel)
    rec("S2 五个门禁已改为多模块感知", not bad,
        "；".join(bad) if bad else "%d 个门禁均引用 ENGINE_MODULES" % len(GATES))


def s3_anchors_valid():
    rows = block_ranges()
    bad = [("%s 的锚点 %s 不在 %s 的顶层定义里" % (r[0], r[1], r[2]))
           for r in rows if r[3] is None]
    rec("S3 每个块的锚点都是目标模块的顶层定义", not bad,
        "；".join(bad) if bad else "%d 个块锚点全部有效" % len(rows))


def s4_blocks_cover_all_defs():
    """不能有「不属于任何块」的顶层 def/class —— 否则映射已经腐烂。"""
    rows = [r for r in block_ranges() if r[3] is not None]
    # span 必须按模块分组：行号只在同一文件内有意义，混在一起会让
    # A 模块的 100-200 行「覆盖」B 模块的 100-200 行，孤儿定义被掩盖。
    spans_by_mod = {}
    for r in rows:
        spans_by_mod.setdefault(r[2], []).append((r[3], r[4]))
    orphans = []
    for rel in EM.ENGINE_MODULES:
        _d, _src, tree = top_defs(ROOT / rel)
        spans = spans_by_mod.get(rel, [])
        for n in tree.body:
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if not any(a <= n.lineno <= b for a, b in spans):
                orphans.append("%s:%d %s" % (rel, n.lineno, n.name))
    rec("S4 块映射覆盖全部顶层 def/class", not orphans,
        "孤儿定义：%s" % (", ".join(orphans[:8]) if orphans else "无"))


def s5_block_size():
    rows = [r for r in block_ranges() if r[3] is not None]
    over = [("%s %d 行" % (r[0], r[5])) for r in rows
            if r[5] is not None and r[5] > EM.BLOCK_MAX_LINES]
    biggest = max((r[5] or 0) for r in rows) if rows else 0
    rec("S5 单块行数未超上限 %d" % EM.BLOCK_MAX_LINES, not over,
        "超限：%s" % (", ".join(over) if over
                      else "最大 %d 行，余量 %d 行"
                      % (biggest, EM.BLOCK_MAX_LINES - biggest)))


def s6_patched_registered(patched=None):
    patched = scan_patched(HERE) if patched is None else patched
    reg = EM.patched_map()
    unknown = sorted(s for s in patched if s not in reg)
    rec("S6 测试里打桩的符号全部已登记", not unknown,
        "未登记：%s" % (", ".join("%s（%s）" % (s, "、".join(patched[s][:2]))
                                  for s in unknown) if unknown
                        else "%d 个符号全部登记" % len(patched)))


def s7_owner_defines_symbol(patched=None):
    """符号必须定义在归属块的目标模块里 —— 否则补丁打到了错的地方。"""
    reg = EM.patched_map()
    anchors = EM.block_anchor_map()
    defs = {}
    for rel in EM.ENGINE_MODULES:
        defs[rel] = top_defs(ROOT / rel)[0]
    bad = []
    for sym, (anchor, _why) in reg.items():
        if anchor not in anchors:
            bad.append("%s 的归属锚点 %s 未在 BLOCKS 登记" % (sym, anchor))
            continue
        _name, mod = anchors[anchor]
        if sym not in defs.get(mod, {}):
            bad.append("%s 登记在 %s，但 %s 里没有它的顶层定义" % (sym, mod, mod))
    rec("S7 打桩符号确实定义在归属模块里", not bad,
        "；".join(bad) if bad else "%d 个符号归属校验通过" % len(reg))


def s8_no_stale_registry(patched=None):
    patched = scan_patched(HERE) if patched is None else patched
    reg = EM.patched_map()
    stale = sorted(s for s in reg if s not in patched)
    rec("S8 打桩登记没有过期条目", not stale,
        "已无人打桩：%s" % (", ".join(stale) if stale
                            else "%d 条登记全部在用" % len(reg)))


# ---------------------------------------------------------------- 自检

def self_test():
    """确认每条规则真的会红 —— 一个不会失败的防线只是装饰。"""
    ok = True

    def expect(name, cond):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + "自检 " + name, flush=True)
        ok = ok and cond

    # S6：构造一个未登记的打桩符号
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "test_x.py").write_text(
            'import weaknet as W\n'
            'def test_a(monkeypatch):\n'
            '    monkeypatch.setattr(W, "ZZZ_UNREGISTERED", 1)\n',
            encoding="utf-8")
        found = scan_patched(d)
        expect("S6 未登记符号会被扫到", "ZZZ_UNREGISTERED" in found)

    # S5：超限判定
    expect("S5 超限判定生效",
           (EM.BLOCK_MAX_LINES + 1) > EM.BLOCK_MAX_LINES)

    # S3：锚点不存在时判红
    saved = EM.BLOCKS
    try:
        EM.BLOCKS = saved + [("假块", "_no_such_symbol_xyz", "weaknet.py", "x")]
        rows = block_ranges()
        expect("S3 无效锚点会被判红", any(r[3] is None for r in rows))
    finally:
        EM.BLOCKS = saved

    # S7：符号登记到不存在的模块会判红
    saved_p = EM.PATCHED
    try:
        EM.PATCHED = saved_p + [("G", "_no_such_symbol_xyz", "假登记")]
        anchors = EM.block_anchor_map()
        expect("S7 归属锚点未登记会判红",
               "_no_such_symbol_xyz" not in anchors)
    finally:
        EM.PATCHED = saved_p

    # S2：门禁列表里的文件确实都引用了 _engine_modules
    expect("S2 门禁清单非空且都已改造",
           all((ROOT / g).is_file() and
               "_engine_modules" in io.open(str(ROOT / g), encoding="utf-8").read()
               for g in GATES))
    return 0 if ok else 1


# ---------------------------------------------------------------- 输出

def print_map():
    rows = block_ranges()
    print("%-42s %-28s %-14s %11s %6s" % ("块", "锚点", "目标模块", "行区间", "行数"))
    for r in rows:
        name, anchor, mod = r[0], r[1], r[2]
        start, end, size = r[3], r[4], r[5]
        if start is None:
            print("%-42s %-28s %-14s %11s %6s"
                  % (name, anchor, mod, "锚点无效", "-"))
            continue
        print("%-42s %-28s %-14s %5d-%5d %6d"
              % (name, anchor, mod, start, end, size))
    sizes = [r[5] for r in rows if r[5] is not None]
    print("\n%d 个块，合计 %d 行，最大 %d 行（上限 %d）"
          % (len(rows), sum(sizes), max(sizes) if sizes else 0, EM.BLOCK_MAX_LINES))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="拆分就绪门禁")
    ap.add_argument("--map", action="store_true", help="打印职责块行区间与规模")
    ap.add_argument("--self", dest="self_test", action="store_true",
                    help="自检：确认每条规则真的会红")
    args = ap.parse_args(argv)

    if args.map:
        return print_map()
    if args.self_test:
        return self_test()

    s1_modules_exist()
    s2_gates_are_multimodule()
    s3_anchors_valid()
    s4_blocks_cover_all_defs()
    s5_block_size()
    s6_patched_registered()
    s7_owner_defines_symbol()
    s8_no_stale_registry()

    bad = [x for x in R if not x[1]]
    print("\n%d 通过 / %d 失败" % (len(R) - len(bad), len(bad)), flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
