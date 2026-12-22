# -*- coding: utf-8 -*-
"""GUI 布局检查：主窗真的建出来，量每个控件的实际几何，再断言「排得对」。

为什么要有这一层
----------------
现有 GUI 测试（`test_gui_state.py` / `test_gui_text.py`）断言的是**文案与状态**，
完全不碰 tkinter；`_t_combo_gui.py` 那类探针会建窗口，但只读 `cget("text")`。
于是「控件互相压住」「按钮跑到窗口外」「某块被挤成 1px」这类问题一路没人管 ——
它们不影响任何字符串断言，用户却一眼看见。

这里只断言**不依赖字体度量**的性质：
  * 每个可见控件都落在窗口客户区内（可滚动区按设计允许纵向溢出）；
  * 同一父容器下的兄弟控件不互相重叠；
  * 子控件不溢出父容器（抓「文字变长把控件顶出卡片」）；
  * 按钮都有文字、有正尺寸；
  * 主操作在范围声明上方，左栏在右栏左边；
  * 折叠的「连接与本机设置」展开后诊断控件出现、仍在窗内、不压统计行。

不断言具体像素：换 DPI / 字体后 852px 会变成 1065px，那种基线一换机器就红，
最后只会被改成 `assert True`。

为什么测量在子进程里做
----------------------
同一进程里建第二个 Tk 根窗口，本机会间歇性报
`couldn't read file ".../tcl8.6/auto.tcl"`（文件其实存在），而
`test_gui_refresh.py` 把 TclError 当成「没有可用显示」跳过 —— 于是它 7 个用例
静默消失、`gui_scope.py` 覆盖率从 63% 掉到 23%，整套还是绿的。
测量放进 `tests/_gui_layout_probe.py` 后，pytest 进程一行 Tk 代码都不执行。

人工确认用的快照
----------------
每次运行都会写 `_tmp/gui_layout_snapshot.json`；要图的话：

    WN_GUI_SHOT=1 py -3 -m pytest tests/test_gui_layout.py -q

会额外留一张 `_tmp/gui_layout_shot.png`（窗口会短暂移到屏幕左上角）。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROBE = HERE / "_gui_layout_probe.py"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import support  # noqa: E402

pytestmark = pytest.mark.integration

WIN_W, WIN_H = 880, 860


def _pairs(widgets):
    """同一父容器下的可见控件两两组合。"""
    groups = {}
    for w in widgets:
        groups.setdefault(w["parent"], []).append(w)
    for kids in groups.values():
        if len(kids) < 2:
            continue
        for i in range(len(kids)):
            for j in range(i + 1, len(kids)):
                yield kids[i], kids[j]


def _overlap(a, b, tol=1):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return (ax < bx + bw - tol and bx < ax + aw - tol and
            ay < by + bh - tol and by < ay + ah - tol)


def _inside(rect, w, h, tol=2):
    x, y, rw, rh = rect
    return x >= -tol and y >= -tol and x + rw <= w + tol and y + rh <= h + tol


def _name(w):
    t = w["text"].replace("\n", " ")[:18]
    return "%s(%r)" % (w["cls"], t) if t else w["cls"]


def _run_probe(out_name, scaling=None, tag="gui_layout"):
    """跑一次布局探针，拿到收起态与展开态的几何快照。"""
    out = ROOT / "_tmp" / out_name
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    subcov = support.subcov_target(tag)
    if subcov:
        env[support.SUBCOV_ENV] = subcov
    else:
        env.pop(support.SUBCOV_ENV, None)
    argv = [sys.executable, str(PROBE), str(out)]
    if scaling is not None:
        argv.append(str(scaling))
    p = subprocess.run(argv, cwd=str(ROOT), env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120)
    if p.returncode != 0 or not out.exists():
        pytest.fail("布局探针没跑起来（scaling=%s, rc=%s）\nstdout:\n%s\nstderr:\n%s"
                    % (scaling, p.returncode, p.stdout[-1500:], p.stderr[-1500:]))
    data = json.loads(out.read_text(encoding="utf-8"))
    data["_stdout"] = p.stdout
    return data


@pytest.fixture(scope="module")
def layout():
    return _run_probe("gui_layout_snapshot.json")


@pytest.fixture(scope="module")
def layout_factory():
    """按缩放档位缓存探针结果：同一档只建一次窗口，四档不会重复跑。"""
    cache = {}

    def get(scaling=None):
        key = str(scaling) if scaling is not None else "default"
        if key not in cache:
            cache[key] = _run_probe("gui_layout_snapshot_%s.json" % key.replace(".", "_"),
                                    scaling=(None if scaling is None else str(scaling)),
                                    tag="gui_layout_%s" % key.replace(".", "_"))
        return cache[key]

    return get


def test_key_regions_are_inside_window_and_ordered(layout):
    """主操作 → 范围声明 → 主体（左栏在右栏左边），且都在窗口里。"""
    # Windows runner 的屏幕常只有 1024x768，Tk 会把请求的 880x860 夹到约
    # 880x678。宽度必须准确；高度只允许被屏幕夹小，不能大到超过设计尺寸。
    # 后续断言一律用实测高度，低分辨率下验的仍是同一组布局不变量。
    w, h = layout["window"]
    assert w == WIN_W, layout["window"]
    assert 600 <= h <= WIN_H, layout["window"]
    ws = layout["states"]["collapsed"]["widgets"]
    by_role = {x["role"]: x for x in ws if x["role"]}

    for role in ("btn_run", "lab_scope", "col_right", "logbox"):
        assert role in by_role, "找不到控件：%s（界面没建全？）" % role
        r = by_role[role]["rect"]
        assert _inside(r, w, h), "%s 越界：%s" % (role, r)
        assert r[2] > 20 and r[3] > 15, "%s 尺寸异常：%s" % (role, r)

    # 左栏是 Canvas 滚动区的**内容**，纵向比视口高是设计（能滚），所以不套
    # `_inside`。改断言三件与滚动有关、出问题就会被用户看见的事：横向在窗内、
    # 宽度撑满视口（否则右边会留一条空白缝）、静止时没被滚走（顶边对齐视口）。
    assert "col_left" in by_role, "找不到控件：col_left（界面没建全？）"
    assert "left_canvas" in by_role, "找不到控件：left_canvas（界面没建全？）"
    cr, vr = by_role["col_left"]["rect"], by_role["left_canvas"]["rect"]
    assert cr[0] >= -2 and cr[0] + cr[2] <= w + 2, "左栏横向越界：%s" % (cr,)
    assert abs(cr[2] - vr[2]) <= 2, \
        "左栏宽度没撑满滚动视口：内容 %d / 视口 %d" % (cr[2], vr[2])
    assert abs(cr[1] - vr[1]) <= 2, \
        "左栏静止时应与视口顶部对齐：%s vs %s" % (cr, vr)

    btn = by_role["btn_run"]
    assert "限速" in btn["text"], btn["text"]
    assert btn["rect"][2] >= 80 and btn["rect"][3] >= 28, btn["rect"]

    # 主操作在范围声明上方；范围声明在主体上方
    run_y = by_role["btn_run"]["rect"][1]
    scope = by_role["lab_scope"]["rect"]
    body_y = by_role["col_left"]["rect"][1]
    assert run_y < scope[1], "限速开关应排在范围声明上方：%d vs %d" % (run_y, scope[1])
    assert scope[1] + scope[3] <= body_y + 1, \
        "范围声明应排在主体上方：%s vs %s" % (scope, by_role["col_left"]["rect"])

    left = by_role["col_left"]["rect"]
    right = by_role["col_right"]["rect"]
    assert left[0] + left[2] <= right[0] + 1, "左栏与右栏重叠：%s vs %s" % (left, right)
    assert right[2] >= 240, "右栏（日志）被挤窄了：%d" % right[2]


def test_no_sibling_widgets_overlap(layout):
    """同一父容器下的兄弟控件不得互相压住（滚动区内容按设计比视口高）。"""
    bad = []
    for state, v in layout["states"].items():
        for a, b in _pairs(v["widgets"]):
            if _overlap(a["rect"], b["rect"]):
                bad.append("[%s] %s@%s 压住 %s@%s" % (
                    state, _name(a), a["rect"][:2], _name(b), b["rect"][:2]))
    assert not bad, "控件重叠 %d 处：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_visible_widgets_stay_inside_window(layout):
    """除滚动区内容外，所有可见控件都在客户区内。"""
    w, h = layout["window"]
    bad = []
    for state, v in layout["states"].items():
        for node in v["widgets"]:
            if node["scroll"]:
                continue
            r = node["rect"]
            if r[2] <= 1 or r[3] <= 1:
                continue
            if not _inside(r, w, h):
                bad.append("[%s] %s @%s %dx%d" % (state, _name(node), r[:2], r[2], r[3]))
    assert not bad, "越界控件 %d 个：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_children_stay_within_parent(layout):
    """子控件不得溢出父容器：抓「文字变长把控件顶出卡片」。"""
    bad = []
    for state, v in layout["states"].items():
        by_id = {n["id"]: n for n in v["widgets"]}
        for node in v["widgets"]:
            if node["scroll"]:
                continue
            parent = by_id.get(node["parent"])
            if parent is None:
                continue
            rn, rp = node["rect"], parent["rect"]
            if rn[2] <= 1 or rn[3] <= 1:
                continue
            if (rn[0] < rp[0] - 2 or rn[1] < rp[1] - 2 or
                    rn[0] + rn[2] > rp[0] + rp[2] + 2 or
                    rn[1] + rn[3] > rp[1] + rp[3] + 2):
                bad.append("[%s] %s@%s 溢出 %s@%s" % (
                    state, _name(node), rn, _name(parent), rp))
    assert not bad, "溢出父容器的控件 %d 个：\n  %s" % (len(bad), "\n  ".join(bad[:12]))


def test_buttons_have_text_and_usable_size(layout):
    """可见按钮必须有文字、尺寸够点。空文字按钮是「图标没加载出来」的典型症状。"""
    bad = []
    count = 0
    for state, v in layout["states"].items():
        for node in v["widgets"]:
            if node["cls"] != "Button":
                continue
            count += 1
            r = node["rect"]
            if not node["text"].strip():
                bad.append("[%s] 空文字按钮 @%s" % (state, r[:2]))
            if r[2] < 24 or r[3] < 18:
                bad.append("[%s] 按钮过小 %r %dx%d" % (state, node["text"], r[2], r[3]))
    assert count >= 15, "可见按钮只有 %d 个，界面大概没建全" % count
    assert not bad, "按钮异常：\n  %s" % "\n  ".join(bad[:12])


def test_preset_buttons_fit_in_left_column(layout):
    """左栏按钮不得横向溢出左栏：名字一长最容易把按钮顶出卡片。"""
    ws = layout["states"]["collapsed"]["widgets"]
    col = next((x for x in ws if x["role"] == "col_left"), None)
    assert col is not None
    by_id = {x["id"]: x for x in ws}

    def _under(node, root_id):
        """沿 parent 链回到 col_left：右栏 USB 卡现在也有自己的滚动区，
        光看 `scroll` 标记会把「连接手机 / 断开」当成左栏按钮。"""
        i = node["parent"]
        while i in by_id:
            if i == root_id:
                return True
            i = by_id[i]["parent"]
        return False

    x0, x1 = col["rect"][0], col["rect"][0] + col["rect"][2]
    btns = [x for x in ws if x["cls"] == "Button" and _under(x, col["id"])]
    assert len(btns) >= 12, "左栏可见按钮只有 %d 个" % len(btns)
    bad = ["%s@%s" % (_name(b), b["rect"]) for b in btns
           if b["rect"][0] < x0 - 2 or b["rect"][0] + b["rect"][2] > x1 + 2]
    assert not bad, "按钮横向溢出左栏：\n  %s" % "\n  ".join(bad[:12])


def test_expanding_diag_keeps_layout_sane(layout):
    """展开「连接与本机设置」后：诊断控件出现、仍在窗内、且不压统计行。"""
    w, h = layout["window"]
    collapsed = {x["role"] for x in layout["states"]["collapsed"]["widgets"] if x["role"]}
    expanded = {x["role"]: x for x in layout["states"]["expanded"]["widgets"] if x["role"]}

    for role in ("lab_proxy", "lab_ctrl", "btn_sys", "btn_lan"):
        assert role not in collapsed, "%s 收起态不该出现" % role
        assert role in expanded, "展开后 %s 没出现" % role
        r = expanded[role]["rect"]
        assert _inside(r, w, h), "展开后 %s 越界：%s" % (role, r)

    assert "127.0.0.1:" in expanded["lab_proxy"]["text"], expanded["lab_proxy"]["text"]
    assert "控制接口" in expanded["lab_ctrl"]["text"], expanded["lab_ctrl"]["text"]

    # 诊断区按钮必须在统计行上方，不能被统计行盖住
    btn_bottom = expanded["btn_sys"]["rect"][1] + expanded["btn_sys"]["rect"][3]
    stat_top = expanded["stat_scene"]["rect"][1]
    assert btn_bottom <= stat_top + 1, \
        "诊断按钮压到统计行：按钮底 %d / 统计顶 %d" % (btn_bottom, stat_top)


def test_snapshot_is_written_for_human_review(layout):
    """快照落盘：几何 JSON 每次都写，截图只在 WN_GUI_SHOT=1 时抓。"""
    out = ROOT / "_tmp" / "gui_layout_snapshot.json"
    assert out.exists()
    total = sum(len(v["widgets"]) for v in layout["states"].values())
    assert total >= 60, "可见控件只有 %d 个" % total

    if os.environ.get("WN_GUI_SHOT") != "1":
        pytest.skip("要截图请设 WN_GUI_SHOT=1")
    if layout.get("shot_error"):
        pytest.fail("截图失败：%s" % layout["shot_error"])
    png = ROOT / "_tmp" / "gui_layout_shot.png"
    assert png.exists() and png.stat().st_size > 8000, "截图太小，可能是全白"


# ---------------------------------------------------------------- 多档缩放

@pytest.mark.parametrize("scaling", ["1.0", "1.25", "1.5", "2.0"])
def test_layout_survives_font_scaling(layout_factory, scaling):
    """系统字体放大（高 DPI / 用户调大字号）后，布局仍要满足同一组不变量。

    不是另写一套宽松断言：直接复用上面那些逐条检查，保证「放大之后」和
    「默认字号」用的是同一把尺子。控件按像素布局、文字按字体度量，缩放
    一变最容易出的事就是按钮被撑破、标签压住邻居 —— 上面六条正好都覆盖。

    窗口请求 880x860（和默认档一样）；低分辨率 runner 上 Tk 可能把高度夹小，
    断言按实测高度复用同一组不变量。这正是要验的场景 —— 用户没有更大的
    显示器，只是把字体调大了，界面不能因此散架。
    """
    data = layout_factory(scaling)

    test_key_regions_are_inside_window_and_ordered(data)
    test_no_sibling_widgets_overlap(data)
    test_visible_widgets_stay_inside_window(data)
    test_children_stay_within_parent(data)
    test_buttons_have_text_and_usable_size(data)
    test_preset_buttons_fit_in_left_column(data)
    test_expanding_diag_keeps_layout_sane(data)


def test_usb_card_has_wifi_manual_proxy_entry(layout):
    """错误弹窗里提到的 Wi-Fi 退路，必须在 USB 卡片里有看得见的入口。"""
    texts = [x["text"] for x in layout["states"]["collapsed"]["widgets"]]
    assert any("Wi-Fi 手动代理" in t for t in texts), \
        "右栏看不到「Wi-Fi 手动代理」按钮：%r" % (texts,)
