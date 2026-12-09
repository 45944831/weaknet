# -*- coding: utf-8 -*-
"""主题层的行为检查：深色是从哪来的、来了之后有没有真的落到控件上。

为什么单独一个文件
------------------
`gui_theme.DARK` 是 import 时算出来的常量，深色那半代码只有在那个常量成立时
才会执行。测试进程本身是浅色的（不设环境变量），所以深色观察只能另起一个带
`WEAKNET_THEME=dark` 的子进程 —— 和 `test_gui_callbacks.py` 用探针的理由一样，
只是这里的开关是环境变量而不是「第二个 Tk 根窗口」。

为什么期望值写成颜色字面量
--------------------------
这些色号是设计决定（与采集端 style.css 同一套），不是实现细节。写成
`assert BG == T.BG` 等于什么都没验；写成 `#0f1117` 才能拦住「顺手调个色」
这种会同时改变宿主里两块界面观感的改动。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROBE = HERE / "_gui_theme_probe.py"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import support  # noqa: E402

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def th():
    """跑一次深色探针，拿到配色、判定结果与控件实际解析出的颜色。"""
    out = ROOT / "_tmp" / "gui_theme.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        out.unlink()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["WEAKNET_THEME"] = "dark"          # 这一行就是整个文件的存在理由
    subcov = support.subcov_target("gui_theme")
    if subcov:
        env[support.SUBCOV_ENV] = subcov
    else:
        env.pop(support.SUBCOV_ENV, None)
    p = subprocess.run([sys.executable, str(PROBE), str(out)],
                       cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    if p.returncode != 0 or not out.exists():
        pytest.fail("主题探针没跑起来（rc=%s）\nstdout:\n%s\nstderr:\n%s"
                    % (p.returncode, p.stdout[-1500:], p.stderr[-1500:]))
    return json.loads(out.read_text(encoding="utf-8"))


def test_probe_ran_without_error(th):
    """探针内部的任何异常都要在这里失败，而不是被它自己吞进 JSON。"""
    assert "error" not in th, th["error"]


def test_dark_theme_is_actually_on(th):
    """先确认开关生效：否则下面所有断言都在验浅色，看起来还全绿。"""
    assert th["dark"] is True


def test_dark_palette_matches_the_host_style(th):
    """深色配色与采集端 style.css 同一套：色号本身就是约定。"""
    pal = th["palette"]
    assert pal["BG"] == "#0f1117", pal["BG"]
    assert pal["CARD"] == "#161922", pal["CARD"]
    assert pal["TEXT"] == "#e0e4ef", pal["TEXT"]
    assert pal["MUTED"] == "#8a90a0", pal["MUTED"]
    assert pal["ACCENT"] == "#4f8ef7", pal["ACCENT"]
    assert pal["WARN"] == "#f5a623", pal["WARN"]
    assert pal["ERR"] == "#f85151", pal["ERR"]
    # 输入框要比卡片更暗一档，才有「凹进去」的层次；相等就等于没做层次
    assert pal["FIELD"] != pal["CARD"], "输入框底色和卡片一样，看不出是输入框"


def test_environment_variable_wins_over_command_line(th):
    """优先级：环境变量 > --theme/--dark > 目录位置。"""
    d = th["detect"]
    assert d["env_dark"] is True
    assert d["env_one"] is True
    assert d["env_light"] is False
    assert d["env_no"] is False
    assert d["env_beats_argv"] is False, \
        "命令行把环境变量压过去了，随宿主启动时配色会被改成浅色"


def test_theme_flag_accepts_both_spellings(th):
    """`--theme dark` 和 `--theme=dark` 都要认：两种写法用户都会用。"""
    d = th["detect"]
    assert d["argv_theme_dark"] is True
    assert d["argv_theme_light"] is False
    assert d["argv_theme_eq_dark"] is True
    assert d["argv_theme_eq_light"] is False


def test_theme_flag_without_value_does_not_crash(th):
    """`--theme` 后面忘了给值：不能抛，退回到目录探测（探针不在宿主里 → 浅色）。"""
    assert th["detect"]["argv_theme_without_value"] is False


def test_bare_dark_and_light_switches(th):
    d = th["detect"]
    assert d["argv_dark"] is True
    assert d["argv_light"] is False


def test_standalone_run_stays_light(th):
    """源码直跑 / 独立发布包不是宿主布局，应当保持浅色。"""
    assert th["detect"]["bare"] is False
    assert th["detect"]["env_unrecognized"] is False, \
        "认不出的环境变量值不该被当成「要深色」"


def test_broken_path_probe_falls_back_to_light(th):
    """目录探测本身出错时不能把程序挡在启动前 —— 退回浅色即可。"""
    assert th["detect"]["path_probe_broken"] is False


def test_dark_mode_switches_ttk_to_clam(th):
    """vista 主题不认 fieldbackground/arrowcolor，深色下必须换成 clam。"""
    assert th["ttk"]["theme"] == "clam", th["ttk"]["theme"]


def test_ttk_widgets_take_the_dark_colors(th):
    ttk_facts = th["ttk"]
    assert ttk_facts["combo_field"] == "#0f1117", ttk_facts["combo_field"]
    assert ttk_facts["combo_arrow"] == "#e0e4ef", ttk_facts["combo_arrow"]
    assert ttk_facts["spin_field"] == "#0f1117", ttk_facts["spin_field"]
    # 两个方向都要配：只配 Vertical 的话，横向滚动条会在深色窗里留一条浅色
    assert ttk_facts["vscroll_bg"] == "#1e2230", ttk_facts["vscroll_bg"]
    assert ttk_facts["hscroll_bg"] == "#1e2230", ttk_facts["hscroll_bg"]


def test_unstyled_widgets_get_dark_defaults(th):
    """没写底色的控件靠 option 数据库兜底：漏一个，深色窗上就闪一块白。"""
    w = th["widgets"]
    assert w["button_active_bg"] == "#2a2f3d", \
        "按钮按下时的底色没兜住，会闪白：%r" % (w["button_active_bg"],)
    assert w["button_disabled_fg"] == "#8a90a0", w["button_disabled_fg"]
    assert w["entry_bg"] == "#0f1117", w["entry_bg"]
    assert w["entry_insert_bg"] == "#e0e4ef", w["entry_insert_bg"]
    assert w["text_select_bg"] == "#4f8ef7", w["text_select_bg"]
    assert w["listbox_bg"] == "#161922", w["listbox_bg"]
    assert w["scrollbar_trough"] == "#0f1117", w["scrollbar_trough"]
    assert w["check_select"] == "#22304d", w["check_select"]


def test_scrollbar_becomes_ttk_in_dark_mode(th):
    """Windows 的 tk.Scrollbar 走原生绘制，改不动底色：深色下必须换成 ttk。"""
    sb = th["scrollbar"]
    assert sb["is_ttk"] is True, "深色下还在用原生滚动条，边上会留一条白条"
    assert sb["orient"] == "vertical", sb["orient"]


def test_titlebar_darkening_is_best_effort(th):
    """标题栏变深是锦上添花：调不到也不能抛（旧系统 / 非 Win32 都会失败）。"""
    assert th["darken_returned"] is True
