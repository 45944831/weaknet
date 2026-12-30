# -*- coding: utf-8 -*-
"""变异测试探针：验证「测试真的会因实现改坏而变红」。

为什么需要它
------------
测试数量、覆盖率、断言条数都只能证明「代码被执行过」，不能证明「错误会被
抓住」。本项目出现过两次反例：测试跟着实现写（把 bug 当成期望），以及
`assert W.X == W.X` 这类恒真断言。变异测试从另一头问：把实现里的一个运算符
改错，测试会不会红？不会红的变异体叫「幸存者」，它指向的要么是缺断言，
要么是等价变异。

做法
----
1. 用 `ast` 定位目标函数，用 `tokenize` 在函数范围内生成单点变异：
   比较符互换、`and/or` 互换、`not` 删除、整数 ±1、布尔取反、`+ - * /` 互换。
2. 把仓库复制到临时目录（绝不改工作区），只替换 `weaknet.py`。
3. 跑该函数对应的测试子集：绿 = 幸存，红 = 杀死，收集/语法错误 = 无效变异。
4. 输出变异得分与幸存者清单。等价变异需人工判定，不能直接当「测试没问题」。

用法
----
    python tests/_t_mutation.py                 # 跑默认抽样（112 个变异体，约 6 分钟）
    python tests/_t_mutation.py --list          # 只列出变异体，不跑
    python tests/_t_mutation.py --only Bucket.consume
    python tests/_t_mutation.py --json _tmp/mutation.json
    python tests/_t_mutation.py --min-score 85   # CI 门禁：低于门槛返回 1

设计取舍
--------
* 默认单进程串行：目标测试含令牌桶速率、延迟投递等时间敏感用例，并发跑会把
  CPU 争抢导致的超时误判成「杀死」，反而掩盖幸存者。
* 每个变异体都删一次 `__pycache__`：同一秒内改写同长度源码时，CPython 可能
  继续加载旧 pyc，导致「跑了变异体、其实还是原实现」。
* 变异体只做单点替换，不做多步组合：组合变异几乎必然被杀死，但对定位缺口的
  信息量更低。
"""
import argparse
import ast
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 引擎模块清单来自 tests/_engine_modules.py。通用变异（TARGETS）现在按
# 「函数在哪个引擎模块」定位，拆分后自动跟上；单模块时行为与写死 weaknet.py
# 完全一致。
sys.path.insert(0, str(ROOT / "tests"))
import _engine_modules as _EM  # noqa: E402

SRC = ROOT / _EM.ENGINE_MODULES[0]   # 兼容旧引用；真正的扫描走 engine_paths()

# 函数 → 最多保留多少个变异体（均匀抽样）。数字是按「一条测试 2~3 秒」估的，
# 总量控制在一次咖啡时间内；要全量跑把 cap 调大即可。
TARGETS = [
    ("Bucket.sync", 6),
    ("Bucket.cap", 4),
    ("Bucket.consume", 18),
    ("DelayLine._idle", 4),
    ("DelayLine._peer_alive", 8),
    ("DelayLine._drain", 5),
    ("DelayLine._mark_dead", 6),
    ("DelayLine.submit", 10),
    ("_hdr_get", 4),
    ("_hdr_values", 5),
    ("_hdr_tokens", 5),
    ("_resp_frame", 14),
    ("_resp_keepalive", 7),
    ("_client_keepalive", 6),
    ("_req_framing_error", 12),
    ("_down_head", 10),
    ("_rewrite_origin_request", 9),
]

FRAMING_UNIT = ["tests/test_unit_http_framing_rules.py"]
FRAMING_INTEG = ["tests/test_integration_http_framing.py"]

# ---------------------------------------------------------------- 定点变异
#
# 通用 token 变异（上面的 candidates）能扫运算符/比较符，但对本项目几处
# 「整段守卫」修复无能为力：删掉一整个 `exclude=(...)` 实参、把单调钟换回
# 墙上钟、把快速 400 守卫反转 —— 这些都不是单 token 能表达的。定点变异用
# 精确字符串替换把**刚修的 bug 还原回去**，跑对应用例，必须变红。
#
# 每项：(名字, 文件, 旧串, 新串, 测试文件)。替换前 assert 旧串存在，避免
# `str.replace` 静默失败导致「跑了变异体其实还是原实现」。
# 每项：(名字, 模块, 旧串, 新串, 测试文件)。old/new 用相邻字符串字面量分行拼接，
# 与源码逐字一致（含缩进与结尾 \n）；禁止为省行压成一整行，否则 review 看不出改了哪几行。
# 迁移提醒：引擎拆分后这些串会漂移，改完必须跑 `--list` + 9 项定点全 KILLED（见 docs/testing.md）。
TARGETED = [
    # ---- 端口顺延：删掉 exclude 实参，还原「两口相撞」的 bug ----
    ('exclude-端口顺延',
     'wn_serve.py',
     '        ctrl_port = NU.find_free_port(ctrl_port, "127.0.0.1",\n'
     '                                   exclude=(G.proxy_port,))\n',
     '        ctrl_port = NU.find_free_port(ctrl_port, "127.0.0.1")  # 去掉 exclude\n',
     ['tests/test_integration_multi_instance.py']),
    ('exclude-GUI顺延',
     'weaknet_gui.py',
     '        ctrl_port = W.find_free_port(ctrl_port, "127.0.0.1",\n'
     '                                     exclude=(proxy_port,))',
     '        ctrl_port = W.find_free_port(ctrl_port, "127.0.0.1")',
     ['tests/test_gui_cb_startup.py']),
    # ---- 单调钟：换回墙上钟，还原「校时后就永不超时」的 bug ----
    ('单调钟-reap_peers',
     'wn_share.py',
     '    mono = time.monotonic()\n',
     '    mono = time.time()\n',
     ['tests/test_unit_clock_robustness.py']),
    ('单调钟-sleep_step',
     'wn_ctrl.py',
     '    end = time.monotonic() + max(0, dur)\n',
     '    end = time.time() + max(0, dur)\n',
     ['tests/test_unit_clock_robustness.py']),
    # ---- 空主机 400：守卫反转，还原「畸形 URI 卡 4 秒」的 bug ----
    # 守卫随 handle_proxy 拆分移到 _proxy_absolute_http；old 带注释唯一定位该分支。
    ('空主机400守卫',
     'wn_proxy.py',
     '    if not host:\n'
     '        # `http://:` 的 hostname 是空串，交给 open_connection("") 会先解析空名字\n',
     '    if host:\n'
     '        # `http://:` 的 hostname 是空串，交给 open_connection("") 会先解析空名字\n',
     ['tests/test_integration_proxy_guards.py']),
    # ---- 采集记账：2026-12-09 审计的 4 个缺口，删掉记账动作还原「流量发生了、计数是 0」----
    # 注意：记账已从 `_count_bytes(ctx, dir, n)` 重构成 `write_block(...)`；
    # 直通下行的记账藏在 dl.submit→MeteredWriter 里，必须换成裸 writer 直写才能骗过「响应体完整」断言。
    ('采集-请求头不记账',
     'wn_http.py',
     '                    await write_block(s_writer, hdr, ctx, "up")\n',
     '                    pass\n',
     ['tests/test_integration_collection_accuracy.py']),
    ('采集-直通请求体不记账',
     'wn_http.py',
     '        await write_block(s_writer, block, ctx, "up")\n',
     '        pass\n',
     ['tests/test_integration_collection_accuracy.py']),
    ('采集-直通下行不记账',
     'wn_http.py',
     '            await dl.submit(block, 0, G.gen)\n',
     '            c_writer.write(block)\n'
     '            await c_writer.drain()\n',
     ['tests/test_integration_collection_accuracy.py']),
    ('采集-keepalive故障不计数',
     'wn_http.py',
     '                        log_event("reject", "模拟拒连（完全断网）：" + _redact_url(target)[:80])\n',
     '                        pass  # 去掉 log_event：故障不计数\n',
     ['tests/test_integration_collection_accuracy.py']),
]

# ---------------------------------------------------------------- 非引擎模块
#
# 通用变异原本只扫 _engine_modules 里的引擎模块，导致 12-28 新增的
# wn_config_tpl / usb_autorestore / wn_identity 草稿 / report_gen 闭环时间线 /
# gui.chart 等纯函数 0 变异覆盖。这里显式列出模块与对应测试文件，
# 沿用同一套 token 变异与「跑测试判杀死/幸存」流程。
# 每项：(显示名, 模块相对路径, 每个函数最多抽几个变异, 对应测试文件)。
EXTRA_TARGETS = [
    ("wn_config_tpl.clean_profile", "wn_config_tpl.py", 4, ["tests/test_unit_wn_config.py"]),
    ("wn_config_tpl.validate", "wn_config_tpl.py", 8, ["tests/test_unit_wn_config.py"]),
    ("wn_config_tpl.import_plan", "wn_config_tpl.py", 4, ["tests/test_unit_wn_config.py"]),
    ("wn_config_tpl.apply_plan", "wn_config_tpl.py", 10, ["tests/test_unit_wn_config.py"]),
    ("usb_autorestore.restore_targets", "usb_autorestore.py", 6,
     ["tests/test_unit_usb_autorestore.py"]),
    ("AutoRestorer.poll_once", "usb_autorestore.py", 6,
     ["tests/test_unit_usb_autorestore.py"]),
    ("wn_identity.load_draft", "wn_identity.py", 5, ["tests/test_unit_op_sequences.py"]),
    ("report_gen.closed_loop_events", "report_gen.py", 6, ["tests/test_report_gen_regress.py"]),
    ("gui.chart.overlay_plan", "gui/chart.py", 5, ["tests/test_unit_chart.py"]),
    ("gui.chart.render_svg", "gui/chart.py", 4, ["tests/test_unit_chart.py"]),
]


def extra_test_files():
    """返回扩展目标涉及的全部测试文件（也进基线检查，避免误判杀死）。"""
    return sorted({t for _, _, _, files in EXTRA_TARGETS for t in files})


def build_extra_mutants(cap_override=0):
    """按 EXTRA_TARGETS 在非引擎模块里生成与通用变异同结构的变异体。"""
    mutants = []
    for qual, rel, cap, tests in EXTRA_TARGETS:
        src = (ROOT / rel).read_text(encoding="utf-8")
        funcs = find_functions(ast.parse(src))
        # find_functions 的键是完整限定名（含类名，如 AutoRestorer.poll_once），
        # 必须先按限定名查，再回退到裸函数名，否则类方法一律找不到。
        node = funcs.get(qual) or funcs.get(qual.split(".")[-1])
        if node is None:
            print("!! 找不到扩展目标函数：%s（%s）" % (qual, rel))
            continue
        for sr, sc, old, new, src2 in sample(candidates(src, node), cap_override or cap):
            try:
                compile(src2, rel, "exec")
            except SyntaxError:
                continue
            mutants.append({"func": qual, "file": rel, "line": sr, "col": sc,
                            "old": old, "new": new, "src": src2, "tests": tests})
    return mutants


def tests_for(qualname):
    """每个函数跑能观察到它的最小用例集。

    全集跑一遍要 10 秒，112 个变异体就是 16 分钟；按文件收窄后单轮 3~5 分钟。

    **不要用 `-k` 按测试名收窄**：新加的用例只要名字不含关键字就被跳过，
    于是「补了断言仍然 SURVIVED」—— 本探针第一版就这样误报过两个幸存者
    （`test_rewrite_origin_defaults_to_keepalive` 被 `-k content_length` 排除）。
    按文件收窄是安全的：文件里所有用例都会跑。
    """
    if qualname.startswith("Bucket."):
        return ["tests/test_unit_engine.py"]
    if qualname.startswith("DelayLine."):
        return ["tests/test_unit_delayline.py"]
    if qualname in ("_rewrite_origin_request", "_down_head"):
        # 只有这两个函数的变异体能被 socket 级用例杀死（其余单测已足够）
        return FRAMING_UNIT + FRAMING_INTEG
    return FRAMING_UNIT


def find_functions(tree):
    """返回 {qualname: FunctionDef}，含类方法。"""
    out = {}
    stack = []

    class V(ast.NodeVisitor):
        def visit_ClassDef(self, node):
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_FunctionDef(self, node):
            out[".".join(stack + [node.name])] = node
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

    V().visit(tree)
    return out


CMP = {"==": "!=", "!=": "==", "<": "<=", "<=": "<", ">": ">=", ">=": ">"}
ARITH = {"+": "-", "-": "+", "*": "/", "/": "*", "//": "/"}
NAMES = {"and": "or", "or": "and", "not": "", "True": "False", "False": "True"}


def candidates(src, node):
    """函数范围内的单点变异候选：[(line, col, old, new, src2)]"""
    out = []
    lines = src.splitlines(keepends=True)
    toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    for tok in toks:
        sr, sc = tok.start
        er, ec = tok.end
        if sr < node.lineno or er > node.end_lineno or sr != er:
            continue
        new = None
        if tok.type == tokenize.OP and tok.string in CMP:
            new = CMP[tok.string]
        elif tok.type == tokenize.OP and tok.string in ARITH:
            new = ARITH[tok.string]
        elif tok.type == tokenize.NAME and tok.string in NAMES:
            new = NAMES[tok.string]
        elif tok.type == tokenize.NUMBER:
            try:
                n = int(tok.string)
            except ValueError:
                continue                    # 浮点/复数先不动，噪声太大
            new = str(n + 1)
        if new is None or new == tok.string:
            continue
        line = lines[sr - 1]
        mutated = list(lines)
        mutated[sr - 1] = line[:sc] + new + line[ec:]
        out.append((sr, sc, tok.string, new, "".join(mutated)))
    return out


def sample(items, cap):
    """按顺序均匀抽样，保留跨度；cap<=0 表示全要。"""
    if cap <= 0 or len(items) <= cap:
        return items
    step = len(items) / float(cap)
    return [items[int(i * step)] for i in range(cap)]


def build_mutants(caps):
    """按引擎模块逐个定位目标函数，生成通用变异体。

    每个变异体带 ``file`` 字段标明它改的是哪个引擎模块 —— 拆分后函数搬进
    兄弟模块，变异体必须跟着改对文件，否则「跑了变异体其实还是原实现」。
    单模块时结果与旧实现（只扫 weaknet.py）完全一致。
    """
    mutants = []
    located = set()
    for path in _EM.engine_paths():
        rel = path.name
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        funcs = find_functions(tree)
        for qual, cap in caps:
            node = funcs.get(qual)
            if node is None:
                continue          # 这个模块里没有；可能定义在别的引擎模块
            located.add(qual)
            cands = candidates(src, node)
            # 同一个起始位置只留一个替换（比较符不会和算术符重叠，但 not/True 可能）
            for sr, sc, old, new, src2 in sample(cands, cap):
                try:
                    compile(src2, rel, "exec")
                except SyntaxError:
                    continue
                mutants.append({"func": qual, "file": rel, "line": sr, "col": sc,
                                "old": old, "new": new, "src": src2,
                                "tests": tests_for(qual)})
    # 只对「所有引擎模块里都找不到定义」的函数报警。候选数为 0（函数里没有可
    # 变异的运算符）不算找不到 —— 那只是这一轮没抽到变异体。
    for qual, _cap in caps:
        if qual not in located:
            print("!! 找不到函数：%s（已扫 %s）"
                  % (qual, "、".join(_EM.ENGINE_MODULES)))
    return mutants


def make_tree():
    d = Path(tempfile.mkdtemp(prefix="wn_mut_"))
    # 复制全部根模块：定点变异要改 weaknet_gui.py，而它 import 了一串
    # gui/ 包与 report_gen 兄弟模块。只挑几个文件会在变异轮里 ImportError，
    # 那是「无效变异」而不是「测试没抓到」，会把得分算歪。
    for p in ROOT.glob("*.py"):
        shutil.copy2(p, d / p.name)
    # gui/ 是视图层包，weaknet_gui 与 GUI 用例都要 import 它，漏掉同样是无效变异。
    if (ROOT / "gui").is_dir():
        shutil.copytree(ROOT / "gui", d / "gui",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ROOT / "pytest.ini", d / "pytest.ini")
    # tools/wn_config.py 等被子模块导入；缺了会在基线阶段 ImportError。
    if (ROOT / "tools").is_dir():
        shutil.copytree(ROOT / "tools", d / "tools",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "tests", d / "tests",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if (ROOT / "spec").is_dir():
        shutil.copytree(ROOT / "spec", d / "spec")
    return d


def build_targeted():
    """把 TARGETED 变成与通用变异体同结构的列表。"""
    out = []
    for name, rel, old, new, tests in TARGETED:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert old in src, "定点变异目标串不存在：%s / %s" % (name, rel)
        src2 = src.replace(old, new, 1)
        try:
            compile(src2, rel, "exec")
        except SyntaxError as e:
            raise AssertionError("定点变异产生语法错误：%s / %s" % (name, e))
        out.append({"func": name, "file": rel, "line": 0, "col": 0,
                    "old": old.splitlines()[0].strip()[:40],
                    "new": new.splitlines()[0].strip()[:40],
                    "src": src2, "src_orig": src, "tests": tests})
    return out


def clean_cache(d):
    for p in (d / "__pycache__", d / "tests" / "__pycache__"):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)


_BASETEMP_SEQ = 0


def _next_basetemp(d):
    """每次 pytest 调用给一个全新的 --basetemp。

    pytest 默认在结束时清理 `%TEMP%/pytest-of-<user>/` 下的临时目录；用例多时
    一次删几百个文件会触发本机安全钩子的批量删除拦截，进程卡在清理阶段直到
    超时（表现为「基线未通过（timeout）」）。pytest 对显式指定的 basetemp
    不在结束时删除；每次换新路径也避免下一次启动时 rm_rf 上一轮目录。
    """
    global _BASETEMP_SEQ
    _BASETEMP_SEQ += 1
    return str(d / ("_basetemp_%d" % _BASETEMP_SEQ))


SLOW_TEST_MARKERS = ("test_gui_cb_", "test_integration_multi_instance")
SLOW_TARGET_FLOOR = 90


def target_timeout(test_files, base):
    """按目标测试文件决定超时：带慢夹具的放宽下限，普通目标用 base 抓死循环。

    `test_gui_cb_*` 的 cb fixture 单 setup 就约 30s，`test_integration_multi_instance`
    要多进程启动；统一 20s 会在测试真正跑完前判超时，把「杀死」假记一次、
    掩盖真实幸存者。只对这两类放宽，其余保持 base 不变。
    """
    slow = any(any(mark in t for mark in SLOW_TEST_MARKERS) for t in test_files)
    return max(base, SLOW_TARGET_FLOOR) if slow else base


def run_tests(d, test_files, timeout):
    env = {k: v for k, v in __import__("os").environ.items()
           if k != "PYTHONPATH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # 子进程自己的临时文件也收进临时树，随 make_tree 的目录一起清掉。
    tmpdir = d / "_tmp"
    tmpdir.mkdir(exist_ok=True)
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = str(tmpdir)
    # 变异体经常把循环条件改坏 → 死循环。默认 30s 的 run_async 超时会把
    # 一轮 112 个变异体拖到一小时；5s 足以区分「慢」和「卡死」。
    env["WN_TEST_TIMEOUT"] = "5"
    cmd = [sys.executable, "-m", "pytest", "-x", "-q", "--tb=no",
           "-p", "no:cacheprovider",
           "--basetemp=" + _next_basetemp(d)] + test_files
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(d), env=env, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return "timeout", "(超过 %ds)" % timeout, time.time() - t0
    out = p.stdout.decode("utf-8", "replace")
    if p.returncode == 0:
        return "survived", "", time.time() - t0
    if p.returncode == 1:
        m = re.search(r"FAILED (\S+)", out)
        return "killed", (m.group(1) if m else "(退出 1，未解析到用例名)"), time.time() - t0
    return "invalid", ("pytest 退出码 %d: %s" %
                       (p.returncode, out.strip().splitlines()[-1][:200] if out.strip() else "(无输出)")), time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="只列出变异体")
    ap.add_argument("--only", default="", help="只跑 qualname 含该子串的")
    ap.add_argument("--cap", type=int, default=0, help="覆盖每个函数的上限（0=用默认）")
    ap.add_argument("--timeout", type=int, default=20,
                    help="单个变异体的硬超时；CPU 死循环时 run_async 的取消无法生效")
    ap.add_argument("--baseline-timeout", type=int, default=60,
                    help="基线 4 个测试文件的超时；正常约 14s，留足余量避免负载误判")
    ap.add_argument("--json", default="")
    ap.add_argument("--min-score", type=float, default=0.0,
                    help="低于该分数返回 1（CI 门禁用；等价变异要人工判定，"
                         "所以门槛取略低于实测值，而不是 100）")
    args = ap.parse_args()

    caps = [(q, args.cap or c) for q, c in TARGETS]
    mutants = build_mutants(caps)
    # 扩展目标（非引擎模块）与定点变异默认一起跑；--cap 一起控制抽样密度。
    mutants += build_extra_mutants(args.cap)
    mutants += build_targeted()
    if args.only:
        mutants = [m for m in mutants if args.only in m["func"]]
    if not mutants:
        print("没有变异体。")
        return 2

    if args.list:
        for i, m in enumerate(mutants, 1):
            print("%3d. %-26s %-16s %r -> %r" %
                  (i, m["func"], m.get("file", "weaknet.py"), m["old"], m["new"]))
        print("共 %d 个" % len(mutants))
        return 0

    d = make_tree()
    try:
        clean_cache(d)
        status, detail, secs = run_tests(
            d, ["tests/test_unit_engine.py", "tests/test_unit_delayline.py",
                "tests/test_unit_http_framing_rules.py",
                "tests/test_integration_http_framing.py"] + extra_test_files(),
            args.baseline_timeout)
        if status != "survived":
            print("基线未通过（%s %s），变异测试无意义，先修测试。" % (status, detail))
            return 2
        print("基线通过（%.1fs），临时树：%s\n" % (secs, d))

        results = []
        t0 = time.time()
        for i, m in enumerate(mutants, 1):
            # 通用变异改 weaknet.py；定点变异可能改 weaknet_gui.py。先把本轮
            # 会碰的文件全部还原成原始副本，再写当前变异体 —— 否则上一个
            # 定点变异对 weaknet_gui.py 的改动会残留到后面的通用变异轮里。
            for rel0 in {x.get("file", "weaknet.py") for x in mutants}:
                orig = ROOT / rel0
                (d / rel0).write_bytes(orig.read_bytes())
            rel = m.get("file", "weaknet.py")
            (d / rel).write_text(m["src"], encoding="utf-8")
            clean_cache(d)
            st, detail, secs = run_tests(d, m["tests"],
                                          target_timeout(m["tests"], args.timeout))
            m2 = {k: m[k] for k in ("func", "line", "old", "new")}
            m2.update({"status": st, "detail": detail, "secs": round(secs, 2)})
            results.append(m2)
            mark = {"killed": "KILLED  ", "survived": "SURVIVED",
                    "invalid": "INVALID ", "timeout": "TIMEOUT "}[st]
            print("[%3d/%3d] %s %-26s :%-5d %r -> %r  %s" %
                  (i, len(mutants), mark, m["func"], m["line"],
                   m["old"], m["new"], detail))
            sys.stdout.flush()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    valid = [r for r in results if r["status"] in ("killed", "survived", "timeout")]
    killed = [r for r in valid if r["status"] in ("killed", "timeout")]
    survived = [r for r in valid if r["status"] == "survived"]
    invalid = [r for r in results if r["status"] == "invalid"]
    score = (100.0 * len(killed) / len(valid)) if valid else 0.0

    print("\n===== 汇总 =====")
    per = {}
    for r in valid:
        k = per.setdefault(r["func"], [0, 0])
        if r["status"] in ("killed", "timeout"):
            k[0] += 1
        else:
            k[1] += 1
    names = [q for q, _ in TARGETS] + [t[0] for t in EXTRA_TARGETS] + [t[0] for t in TARGETED]
    for fn in names:
        if fn not in per:
            continue
        k, s = per[fn]
        print("  %-26s 杀死 %2d / 幸存 %2d  %5.1f%%" %
              (fn, k, s, 100.0 * k / (k + s)))
    print("\n变异得分：%d/%d = %.1f%%（无效 %d 个，未计入）" %
          (len(killed), len(valid), score, len(invalid)))
    if survived:
        print("\n幸存者（需人工判定：缺断言 or 等价变异）：")
        for r in survived:
            print("  - %s:%-5d %r -> %r" %
                  (r["func"], r["line"], r["old"], r["new"]))
    print("总耗时 %.1fs" % (time.time() - t0))

    if args.json:
        p = Path(args.json)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"score": round(score, 2),
                                 "killed": len(killed), "valid": len(valid),
                                 "invalid": len(invalid), "results": results},
                                ensure_ascii=False, indent=2), encoding="utf-8")
        print("已写入 %s" % p)
    # 无效变异体（改了源码后语法错/导入失败）既不算杀死也不算幸存。
    # 不判它等于给门禁留后门：变异生成器一坏，变异体批量失效，得分反而满分。
    if invalid:
        print("\n有 %d 个变异体无效（源码改完跑不起来），得分不可信："
              "无效项不计入分母会让分数虚高，必须先修变异生成器。" % len(invalid))
        for r in invalid[:10]:
            print("  - %s:%s %r" % (r.get("func"), r.get("line"), r.get("detail")))
        return 1
    if args.min_score and score < args.min_score:
        print("\n变异得分 %.1f%% 低于门槛 %.1f%%：测试没有想象中会红，"
              "逐个看幸存者是不是缺断言。" % (score, args.min_score))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
