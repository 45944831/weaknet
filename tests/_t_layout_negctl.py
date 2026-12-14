# -*- coding: utf-8 -*-
# @probe: 历史一次性探针，验证的临时状态已清理；保留供事故复盘
"""布局断言的负对照：把真实快照按「用户能一眼看见的毛病」改坏，确认断言会红。

为什么需要它
------------
`test_gui_layout.py` 的断言都是「不该发生」型（不重叠 / 不越界 / 不空文字）。
这类断言最容易悄悄失效：某天为了让它变绿，把 `_inside` 换成 `pass`，
整套测试照样是绿的，而且再也发现不了布局退化。所以每次改完布局断言，
都应该跑一遍这里 —— 只要有一个变异没被抓到，就说明对应断言已经形同虚设。

怎么做的
--------
不建窗口、不改源码：先让 `_gui_layout_probe.py` 出一份真实几何快照，
然后对快照做定向变异（左栏变窄 / 被滚走 / 右栏出窗 / 顺序颠倒 / 兄弟重叠 /
按钮空文字 / 按钮溢出左栏 / 诊断区压统计行），逐个喂给 `test_gui_layout`
里的断言函数，要求每个变异都被 AssertionError 抓住。

    py -3 tests/_t_layout_negctl.py

退出码 0 表示全部被抓到；1 表示有变异漏网（打印是哪一个）。
"""
import copy
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import test_gui_layout as T  # noqa: E402


def build_snapshot():
    """跑一次探针，拿真实几何。"""
    out = pathlib.Path(tempfile.mkdtemp(prefix="wn_negctl_")) / "snap.json"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("WN_GUI_SHOT", None)          # 负对照不需要截图
    p = subprocess.run([sys.executable, str(HERE / "_gui_layout_probe.py"), str(out)],
                       cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    if p.returncode != 0 or not out.exists():
        print("探针没跑起来（rc=%s）\nstdout:\n%s\nstderr:\n%s"
              % (p.returncode, p.stdout[-1200:], p.stderr[-1200:]))
        raise SystemExit(2)
    return json.loads(out.read_text(encoding="utf-8"))


def _node(data, state, role):
    return next(x for x in data["states"][state]["widgets"] if x["role"] == role)


# ---------------------------------------------------------------- 变异
# 每个函数只改一处，模拟一个真实会被用户看见的问题。


def mutate_col_left_narrow(d):
    """左栏没撑满视口：右边留一条空白缝。"""
    _node(d, "collapsed", "col_left")["rect"][2] -= 60


def mutate_col_left_scrolled(d):
    """左栏静止时被滚走 50px：顶部露出一截空白。"""
    _node(d, "collapsed", "col_left")["rect"][1] -= 50


def mutate_col_right_out(d):
    """右栏被顶出窗口右边界。"""
    _node(d, "collapsed", "col_right")["rect"][0] += 200


def mutate_order_swapped(d):
    """范围声明跑到主体下面去了。"""
    scope = _node(d, "collapsed", "lab_scope")["rect"]
    col = _node(d, "collapsed", "col_left")["rect"]
    scope[1] = col[1] + 100


def mutate_overlap(d):
    """两个兄弟控件压在一起。"""
    a = _node(d, "collapsed", "lab_scope")
    b = next(x for x in d["states"]["collapsed"]["widgets"]
             if x["cls"] == "Label" and x["parent"] == a["parent"] and x is not a)
    b["rect"][0], b["rect"][1] = a["rect"][0], a["rect"][1]


def mutate_empty_button(d):
    """按钮文字丢了（图标没加载出来的典型症状）。"""
    btn = _node(d, "collapsed", "btn_run")
    btn["text"] = "   "


def mutate_button_out_of_column(d):
    """左栏按钮横向溢出卡片。"""
    btn = next(x for x in d["states"]["collapsed"]["widgets"]
               if x["cls"] == "Button" and x["scroll"])
    btn["rect"][2] += 400


def mutate_diag_overlaps_stat(d):
    """展开后诊断按钮压到统计行。"""
    b = _node(d, "expanded", "btn_sys")["rect"]
    s = _node(d, "expanded", "stat_scene")["rect"]
    s[1] = b[1] + b[3] - 10


CASES = (
    ("左栏没撑满视口", mutate_col_left_narrow,
     T.test_key_regions_are_inside_window_and_ordered),
    ("左栏被滚走", mutate_col_left_scrolled,
     T.test_key_regions_are_inside_window_and_ordered),
    ("右栏出窗", mutate_col_right_out,
     T.test_key_regions_are_inside_window_and_ordered),
    ("顺序颠倒", mutate_order_swapped,
     T.test_key_regions_are_inside_window_and_ordered),
    ("兄弟控件重叠", mutate_overlap, T.test_no_sibling_widgets_overlap),
    ("按钮空文字", mutate_empty_button, T.test_buttons_have_text_and_usable_size),
    ("按钮溢出左栏", mutate_button_out_of_column,
     T.test_preset_buttons_fit_in_left_column),
    ("诊断压统计行", mutate_diag_overlaps_stat,
     T.test_expanding_diag_keeps_layout_sane),
)


def main():
    base = build_snapshot()

    # 先确认未变异时全绿，否则负对照没有意义（断言本来就红，抓什么都「成功」）
    for name, _mut, fn in CASES:
        try:
            fn(copy.deepcopy(base))
        except AssertionError as e:
            print("基线就红了：%s -> %s" % (name, str(e).splitlines()[0][:100]))
            return 2
    print("基线：%d 项断言在真实快照上全绿" % len(CASES))

    missed = []
    for name, mut, fn in CASES:
        d = copy.deepcopy(base)
        mut(d)
        try:
            fn(d)
        except AssertionError as e:
            print("  抓到  %-12s %s" % (name, str(e).splitlines()[0][:80]))
        except Exception as e:  # noqa: BLE001
            print("  异常  %-12s %r（变异把结构改坏了，需要换写法）" % (name, e))
            missed.append(name)
        else:
            print("  漏了  %-12s 断言仍然通过" % name)
            missed.append(name)

    print()
    if missed:
        print("失败：%d 个变异没被抓到 -> %s" % (len(missed), list(missed)))
        return 1
    print("通过：%d 个变异全部被抓到" % len(CASES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
