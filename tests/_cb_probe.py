# -*- coding: utf-8 -*-
"""GUI 回调探针的共享夹具：跑一次探针，把观察结果交给各区域用例读。

为什么夹具放在 conftest、机制放在这里
--------------------------------------
181 条用例按区域拆成 9 个兄弟文件。fixture 如果定义在某个 test 模块里、再
import 到别的模块，用例的同名形参就成了「重新定义已导入的名字」—— ruff 的
F811 会对 181 条用例各报一次，加 noqa 又得逐条加在形参行上。所以 fixture 放
`tests/conftest.py`（各文件只声明形参），跑探针的实现留在这里。

为什么是 session 作用域（原来在被拆文件里是 module）
----------------------------------------------------
探针每跑一次要建主窗、点 185 步，几十秒起步。原来只有一个文件，module 与
session 没有区别；拆成 9 个文件后如果各自 module 一次，就是 9 倍开销。
观察结果只依赖探针本身（自己建窗、自己销毁、不读仓库状态），与用例顺序
无关，所以整场会话共用一份是安全的 —— 反过来，如果哪条用例会改这份数据，
它就必须先 deepcopy（`_t_cb_negctl.py` 就是这么做的）。

为什么测量在子进程里做、期望为什么写成字面量：见 `tests/test_gui_callbacks.py`
的文件头，那里是这套做法的唯一权威说明。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROBE = HERE / "_gui_callbacks_probe.py"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import support  # noqa: E402

MAX_STEPS = 5          # 产品约束：一支组合最多 5 段


def run_probe():
    """跑一次探针，返回全部回调的观察结果。

    由 `tests/conftest.py` 的 `cb` 夹具调用（session 作用域）。不直接做成
    fixture：fixture 只要 import 进 test 模块，就和用例的同名形参撞 ruff 的
    F811（「import 的名字又被形参重新定义」），181 条用例各报一次。
    """
    out = ROOT / "_tmp" / "gui_callbacks.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    subcov = support.subcov_target("gui_callbacks")
    if subcov:
        env[support.SUBCOV_ENV] = subcov
    else:
        env.pop(support.SUBCOV_ENV, None)
    p = subprocess.run([sys.executable, str(PROBE), str(out)],
                       cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    if p.returncode != 0 or not out.exists():
        raise AssertionError("回调探针没跑起来（rc=%s）\nstdout:\n%s\nstderr:\n%s"
                             % (p.returncode, p.stdout[-1500:], p.stderr[-1500:]))
    data = json.loads(out.read_text(encoding="utf-8"))
    data["_stdout"] = p.stdout
    return data


def _step(cb, name):
    steps = cb["steps"]
    assert name in steps, "探针没跑到这一步：%s（已跑：%s）" % (name, list(steps))
    st = steps[name]
    assert "crashed" not in st, "%s 抛异常了：%s" % (name, st["crashed"])
    return st


def _texts(st):
    """该步弹出的所有对话框正文，拼起来方便断言。"""
    return "\n".join(d[2] for d in st["dialogs"])
