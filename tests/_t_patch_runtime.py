# -*- coding: utf-8 -*-
"""运行时打桩一致性门禁：验证 monkeypatch.setattr(目标, sym) 真能影响调用点。

静态门禁 S6/S7 只能证明「符号登记了、定义在归属模块」。它证明不了运行时
补丁是否打到实际调用者——这是拆分最危险的假绿来源。

判据（按 Python 的 LOAD_GLOBAL 语义）
------------------------------------
模块里的名字求值分两种：

* **裸名** `sym(...)` → 编译成 LOAD_GLOBAL，查**函数定义所在模块**的 `__dict__`；
* **属性** `B.sym(...)` → 走 `B` 指向的那个模块对象的 `__dict__`。

所以「补丁生效」要求两件事同时成立：

1. **打对了地方**：`setattr(目标, sym, fake)` 里的目标必须就是 sym 的归属模块
   （`setattr(W, "IS_WIN", ...)` 改的是 `weaknet.__dict__`，而 sym 若归属
   `wn_base`，那次打桩对 `wn_base` 里的一切都无效）；
2. **调用点也查那个模块**：调用点要么在归属模块内（裸名），要么写
   `归属模块别名.sym`（属性访问）。

任一不成立就是假绿风险，本门禁判红。

为什么要这道门禁：S6/S7 全绿但打桩失效的组合是真实存在的（临时树实测：
find_free_port 搬进 wn_ports.py 且模块内自调用，S4–S8 8/8 通过，而
`setattr(W, "find_free_port", fake)` 对模块内调用完全无效）。

只算**函数体**内的求值点：模块级（`if IS_WIN:` 里的 ctypes 配置）与类体
（`started_at = time.time()`）在 import 时就定型了，任何打桩都改不了它们，
把它们算成风险是误报。

能力边界：动态取用（`globals()["sym"]` / `getattr(sys.modules[__name__], "sym")`）
静态分析看不到——这类写法在仓库中不存在，新增时需人工评审。
"""
import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import _engine_modules as E  # noqa: E402


def home_modules():
    """{符号: 归属模块名（不带 .py）}，由 PATCHED 的锚点经 BLOCKS 反查得到。"""
    anchor_to_mod = {b[1]: b[2] for b in E.BLOCKS}
    return {t[0]: (anchor_to_mod.get(t[1]) or '').replace('.py', '')
            for t in E.PATCHED}


def import_aliases(tree):
    """模块里的导入别名：{本地名: 被导入的模块名}。"""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split('.')[0]] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names:
                out[a.asname or a.name] = n.module
    return out


def state_aliases(tree):
    """{本地名: 状态单例所属模块}，如 `G = S.G`（S 是 wn_state 的导入别名）。

    这类局部名指向的是 `wn_state.G` 实例而不是模块，`G.combo_id = ...` 改的是
    状态字段（合法），不能当成「给 wn_state 模块打全局补丁」误报。
    """
    aliases = import_aliases(tree)
    engine = {rel[:-3] for rel in E.ENGINE_MODULES} | {"weaknet", "wn"}
    out = {}
    for n in ast.walk(tree):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                and isinstance(n.value, ast.Attribute) and n.value.attr == 'G'
                and isinstance(n.value.value, ast.Name)):
            mod = aliases.get(n.value.value.id, n.value.value.id).replace('.py', '')
            if mod in engine:
                out[n.targets[0].id] = mod
    return out


def scan_patched():
    """测试里打桩的目标：{符号: {打桩目标模块, ...}}。

    符号搬到哪里，补丁就得打到哪里。这里把 `setattr(B, "IS_WIN", ...)` 里的
    `B` 经该测试文件的 import 别名解析成 `wn_base`，才能判断补丁打对没有。
    状态单例字段以 `G.<字段>` 记名，与模块全局符号区分开。

    打桩目标集合从 `ENGINE_MODULES` **动态**取，不写死模块名：拆分新增
    `wn_scope.py` 时，硬编码白名单会把 `setattr(S, ...)` 静默跳过 —— 门禁照样
    打印 PASS，实际却不再保护这个模块（正是 S6/S7/S8 要防的「假绿」）。
    """
    engine = {rel[:-3] for rel in E.ENGINE_MODULES} | {"weaknet", "wn"}
    found = {}
    for p in (ROOT / 'tests').rglob('*.py'):
        try:
            tree = ast.parse(p.read_text(encoding='utf-8'))
        except Exception:
            continue
        aliases = import_aliases(tree)
        states = state_aliases(tree)
        for n in ast.walk(tree):
            # 直接赋值形式：`W.can_bind = lambda ...`。探针脚本大量用这种写法，
            # 只认 setattr 会把这些补丁当成「不存在」，打错模块也照样 PASS。
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                tgts = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in tgts:
                    if not (isinstance(t, ast.Attribute)
                            and isinstance(t.value, ast.Name)):
                        continue
                    if t.value.id in states:
                        found.setdefault('G.' + t.attr, set()).add(states[t.value.id])
                        continue
                    mod = aliases.get(t.value.id, t.value.id).replace('.py', '')
                    if mod in engine:
                        found.setdefault(t.attr, set()).add(mod)
                continue
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == 'setattr' and len(n.args) >= 2):
                continue
            owner = n.args[0]
            if not isinstance(owner, ast.Name):
                continue
            key = n.args[1]
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                continue
            if owner.id in states:
                found.setdefault('G.' + key.value, set()).add(states[owner.id])
                continue
            mod = aliases.get(owner.id, owner.id).replace('.py', '')
            if mod not in engine:
                continue
            found.setdefault(key.value, set()).add(mod)
    return found


def eval_sources(path, syms):
    """该模块里各符号的求值来源：{符号: {来源模块, ...}}。

    * 函数体内的裸名 `sym` → 来源是本模块；
    * `<别名>.sym` → 来源是别名指向的模块。
    """
    try:
        tree = ast.parse(pathlib.Path(path).read_text(encoding='utf-8'))
    except Exception:
        return {}
    aliases = import_aliases(tree)
    me = pathlib.Path(path).stem
    # 只看引擎模块之间的引用：`time` / `ctypes` 这类标准库别名不是打桩目标，
    # 把它们记成「求值来源」只会制造噪声。
    engine = {m.replace('.py', '') for m in E.ENGINE_MODULES}
    out = {}

    def add(sym, src):
        if src in engine:
            out.setdefault(sym, set()).add(src)

    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for n in ast.walk(fn):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in syms:
                add(n.id, me)
            elif (isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)
                  and n.attr in syms and isinstance(n.value, ast.Name)):
                src = aliases.get(n.value.id)
                if src:
                    add(n.attr, src)
    return out


def main():
    patched = scan_patched()
    homes = home_modules()
    facade = E.FACADE.replace(".py", "")
    syms = set(patched)
    risks = []
    notes = []

    per_mod = {rel: eval_sources(ROOT / rel, syms) for rel in E.ENGINE_MODULES}

    for sym in sorted(syms):
        if sym.startswith('G.'):
            import wn_state as ST
            field = sym[2:]
            if not hasattr(ST.G, field):
                risks.append('%s: wn_state.G 没有该字段' % sym)
            elif 'wn_state' not in patched[sym]:
                risks.append('%s: 状态字段打桩目标是 %s，应为 wn_state'
                             % (sym, '、'.join(sorted(patched[sym]))))
            continue
        home = homes.get(sym)
        targets = patched[sym]
        # 各模块里的求值点，以及它们实际查的是谁的 __dict__
        sites = {}
        for rel, hits in per_mod.items():
            if sym in hits:
                sites[rel] = hits[sym]

        # 1) 打桩目标必须落在「可能被查到的地方」：符号归属模块、门面，
        #    或者任一模块里该符号的求值来源。打到别处（比如符号在 wn_base，
        #    却去打 wn_state）一定无效，这是硬错误。
        sources = {src for srcs in sites.values() for src in srcs}
        allowed = ({home, facade} | sources) - {'', None}
        stray = targets - allowed
        if stray:
            risks.append('%s: 打桩目标是 %s，但它的归属/求值来源只有 %s —— 补丁必然无效'
                         % (sym, "、".join(sorted(stray)), "、".join(sorted(allowed))))
            continue

        # 2) 提示：同一个符号在别的模块里也有求值点，而那些点没被这次打桩覆盖。
        #    这不是错误 —— 不同测试打同一个符号、各自覆盖自己那条路径是正常的
        #    （sysproxy 打 W._kernel32 只关心门面，list_procs 打 B._tcp_rows 只关心
        #    wn_proc）。列出来是为了「将来有人以为一处打桩覆盖全部」时能看见。
        uncovered = []
        covered = set(targets) | {home, facade} - {''}
        for rel, srcs in sites.items():
            for src in srcs:
                if src not in targets and rel not in covered:
                    uncovered.append('%s（求值来自 %s）' % (rel, src))
        if uncovered:
            notes.append('%s: 另有求值点未覆盖 —— %s' % (sym, "；".join(sorted(set(uncovered)))))

    print('运行时打桩一致性：%d 个符号，引擎模块 %d 个' % (len(syms), len(E.ENGINE_MODULES)))
    for rel in E.ENGINE_MODULES:
        hits = per_mod[rel]
        names = sorted(hits)
        print('  %-14s 求值符号 %d 个%s'
              % (rel, len(names),
                 ('：' + "、".join(names[:6]) + ('…' if len(names) > 6 else '')) if names else ''))
    for r in risks:
        print('  RISK', r)
    for n in notes:
        print('  NOTE', n)
    if not risks:
        print('  PASS 每个打桩都打在符号归属模块或门面上（%d 条未覆盖提示）' % len(notes))
    return 1 if risks else 0


if __name__ == '__main__':
    sys.exit(main())
