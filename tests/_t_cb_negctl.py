# -*- coding: utf-8 -*-
# @probe: 历史一次性探针，验证的临时状态已清理；保留供事故复盘
"""GUI 回调断言的负对照：把观察结果逐项改坏，要求每一条都被断言抓住。

为什么需要它
------------
`tests/test_gui_callbacks.py` 及其 9 个兄弟文件里的断言全是「某个字段等于某个值」。这种写法最容易在
一次「先让它绿」的改动里被悄悄放宽（`==` 改 `in`、加 `or True`、整条删掉），
而外面看不出任何区别 —— 测试还是绿的，只是不再证明任何事。

这个脚本把 `_tmp/gui_callbacks.json` 复制一份、按「用户真能看见的毛病」改坏
（组合没落盘、上限失效、删除不问、窗口叠了两个……），再喂给真实的断言函数。
任何一个变异没被抓到，就说明那条断言已经失去判别力。

用法：
    python tests/_t_cb_negctl.py            # 全部变异都必须被抓住
    python tests/_t_cb_negctl.py -v         # 打印每个变异的捕获情况
"""
import argparse
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

# 用例按区域拆成 9 个兄弟文件，所以「按名字取断言函数」要跨模块找。
# 只认 test_* 模块里的顶层函数：拿到的是真实的断言，不是复制品。
CASE_MODULES = ["test_gui_callbacks", "test_gui_cb_combo", "test_gui_cb_defensive",
                "test_gui_cb_notes_share", "test_gui_cb_params", "test_gui_cb_scenes",
                "test_gui_cb_scope", "test_gui_cb_startup", "test_gui_cb_usb",
                "test_gui_cb_window"]
_MODS = []


def _modules():
    if not _MODS:
        for name in CASE_MODULES:
            _MODS.append(__import__(name))
    return _MODS


def find_case(name):
    for m in _modules():
        fn = getattr(m, name, None)
        if fn is not None:
            return fn
    return None


from _t_cb_negctl_cases import MUTATIONS  # noqa: E402



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--json", default=str(ROOT / "_tmp" / "gui_callbacks.json"))
    a = ap.parse_args()

    src = Path(a.json)
    if not src.exists():
        print("缺少观察结果：%s\n先跑 `py -3 -m pytest tests/test_gui_callbacks.py "
              "tests/test_gui_cb_*.py`" % src)
        return 2
    base = json.loads(src.read_text(encoding="utf-8"))

    missed = []
    for desc, mutate, case in MUTATIONS:
        d = copy.deepcopy(base)
        mutate(d)
        fn = find_case(case)
        if fn is None:
            missed.append((desc, case, "用例不存在"))
            continue
        try:
            fn(d)
        except AssertionError:
            if a.verbose:
                print("  抓到  %-28s -> %s" % (desc, case))
        except Exception as e:                     # noqa: BLE001
            missed.append((desc, case, "抛了非断言异常：%r" % e))
        else:
            missed.append((desc, case, "断言全通过（变异没被发现）"))

    print("\n负对照：%d 个变异，%d 个被抓到，%d 个漏掉"
          % (len(MUTATIONS), len(MUTATIONS) - len(missed), len(missed)))
    for desc, case, why in missed:
        print("  MISS  %-28s %s  (%s)" % (desc, case, why))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
