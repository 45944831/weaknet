# -*- coding: utf-8 -*-
"""GUI 回调的行为检查：点了按钮之后，用户能看到的结果对不对。

为什么要有这一层
----------------
`gui_share.py` / `gui_usb.py` / `gui_notes.py` 里的方法，此前没有一条 pytest 用例
执行过 —— 它们只在真点按钮时才跑到。结果是「保存组合时名字为空会怎样」「组合里的
场景全被删了还能不能播」这类判断，全靠人工点一遍才知道有没有退化。

这里不量像素（那是 `test_gui_layout.py` 的事），量的是**可观察的后果**：
组合有没有真的进存档、被拦下来时提示说的是哪一段、窗口标题从「编辑」变没变成
「新建」、再点一次「！」窗口收没收起。

为什么测量在子进程里做
----------------------
同 `test_gui_layout.py`：同一进程建第二个 Tk 根窗口会间歇性失败，失败又会被上层
当成「没有可用显示」跳过，于是用例静默消失、覆盖率假跌。探针
`tests/_gui_callbacks_probe.py` 负责建窗与调用，这里只读它写的 JSON。

为什么期望值写成字面量
----------------------
`MAX_COMBO_STEPS` 是产品约束（最多 5 段），不是实现细节。如果断言写成
`rows == W.MAX_COMBO_STEPS`，把上限改成 6 时测试会自动跟着绿 —— 而那正是需要
有人拍板的改动。所以这里写 5，并单独用一条用例把常量本身钉住。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROBE = HERE / "_gui_callbacks_probe.py"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import support  # noqa: E402

pytestmark = pytest.mark.integration

MAX_STEPS = 5          # 产品约束：一支组合最多 5 段


@pytest.fixture(scope="module")
def cb():
    """跑一次探针，拿到全部回调的观察结果。"""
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
                       timeout=180)
    if p.returncode != 0 or not out.exists():
        pytest.fail("回调探针没跑起来（rc=%s）\nstdout:\n%s\nstderr:\n%s"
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


# ---------------------------------------------------------------- 健全性

def test_probe_ran_every_step(cb):
    """探针漏跑任何一步，后面的用例会以「找不到这一步」失败 —— 但先在这里说清楚。"""
    want = {
        "apply_builtin", "apply_missing_combo", "apply_dead_combo",
        "apply_good_combo", "editor_new", "save_no_name", "save_no_time",
        "save_ok", "add_rows_to_cap", "del_row", "editor_existing",
        "delete_in_editor", "shortcuts_twice", "param_note_toggle",
        "param_note_switch", "param_note_unknown_key", "combo_notes",
        "share_open", "share_reopen", "share_peers", "share_name",
        "share_pin", "share_legacy", "share_sync_buttons",
        "share_push_unreachable", "share_inbox_keep", "share_inbox_overwrite",
        "share_inbox_rename", "share_inbox_nothing_selected", "share_close",
    }
    assert set(cb["steps"]) == want, "探针步骤变了：%s" % (set(cb["steps"]) ^ want)


def test_no_step_crashed(cb):
    """任何一步抛异常都要在测试里失败，而不是被探针吞掉。"""
    bad = {k: v["crashed"] for k, v in cb["steps"].items() if "crashed" in v}
    assert not bad, bad


def test_combo_step_limit_is_a_product_decision():
    """把上限本身钉住：改成别的值必须有人明确改这条断言。

    右边写 `5` 而不是 `MAX_STEPS`：`_t_expect` 的 X4 会把「被测常量 == 本地
    常量」判成镜像断言，而这里要钉的本来就是「产品定的是 5 段」这个事实。
    """
    import weaknet as W
    assert W.MAX_COMBO_STEPS == 5


# ---------------------------------------------------------------- 应用场景

def test_applying_preset_while_stopped_only_records_selection(cb):
    """没开启限速时点场景：只记下选的是哪支，绝不擅自把流量限住。"""
    st = _step(cb, "apply_builtin")
    assert st["preset_key"] == "4g", st["preset_key"]
    assert st["profile"] == "直连（不限制）", \
        "未开启限速时不该改动生效参数，实际变成了 %r" % (st["profile"],)
    assert st["dialogs"] == [], "正常选场景不该弹任何窗：%s" % (st["dialogs"],)
    assert any("未开启限速，未生效" in m for m in st["events"]), st["events"]


def test_applying_missing_combo_reports_and_selects_nothing(cb):
    """组合已被删除：要明确告诉用户，并且不能留下一个指向空组合的选中态。"""
    st = _step(cb, "apply_missing_combo")
    assert st["combo_id"] is None, "组合不存在却记下了选中态：%r" % (st["combo_id"],)
    assert any(d[0] == "error" for d in st["dialogs"]), st["dialogs"]
    assert "已不存在" in _texts(st), _texts(st)


def test_applying_combo_with_all_scenes_deleted_refuses(cb):
    """整支组合的场景都失效时不能开播放器：播 0 段等于骗用户「在测了」。"""
    st = _step(cb, "apply_dead_combo")
    assert st["combo_id"] is None, "不该选中一支播不了的组合：%r" % (st["combo_id"],)
    assert "都已不可用" in _texts(st), _texts(st)
    assert any("未播放" in m for m in st["events"]), st["events"]


def test_applying_playable_combo_records_it(cb):
    st = _step(cb, "apply_good_combo")
    assert st["combo_id"], "可用组合应当被记下选中态"
    assert st["preset_key"] == "c:" + st["combo_id"], st["preset_key"]
    assert any("未开启限速，未生效" in m for m in st["events"]), st["events"]


# ---------------------------------------------------------------- 组合编辑器

def test_new_editor_starts_empty_with_one_row(cb):
    st = _step(cb, "editor_new")
    assert st["is_toplevel"], "编辑器应当是独立窗口"
    assert st["title"] == "新建弱网组合", st["title"]
    assert st["rows"] == 1, "新建时应当预置一段，实际 %d 段" % st["rows"]
    assert st["name"] == "", "新建时名字应当是空的"
    assert st["del_btn_visible"] is False, "新建模式不该出现「删除该组合」"


def test_saving_without_name_is_rejected(cb):
    st = _step(cb, "save_no_name")
    assert "起个名字" in _texts(st), _texts(st)
    assert st["combos"] == 7, "被拒绝的保存不该落盘，实际组合数 %d" % st["combos"]


def test_saving_without_time_is_rejected_and_names_the_row(cb):
    """只说「时间不能为空」没用 —— 用户得知道是第几段。"""
    st = _step(cb, "save_no_time")
    assert "第 1 段没有填时间" in _texts(st), _texts(st)
    assert st["combos"] == 7, "被拒绝的保存不该落盘，实际组合数 %d" % st["combos"]


def test_saving_valid_combo_persists_and_resets_editor(cb):
    """存成功后编辑器切成「新建」：连着排第二支时不用先关窗再打开。"""
    st = _step(cb, "save_ok")
    assert "通勤" in st["names"], st["names"]
    assert st["editor_reset_name"] == "", "保存后名字应当清空"
    assert st["editor_reset_rows"] == 1, "保存后应当只剩预置的一段"
    assert st["title"] == "新建弱网组合", \
        "保存后标题要变回「新建」，否则用户以为还在编辑刚存的那支：%r" % st["title"]
    assert "已保存" in st["tip"], st["tip"]
    assert any("保存弱网组合" in m for m in st["events"]), st["events"]


def test_add_row_stops_at_limit_and_says_so(cb):
    """到上限就把按钮禁用并改文案，而不是让用户排第 6 段后被静默裁掉。"""
    st = _step(cb, "add_rows_to_cap")
    assert st["rows"] == MAX_STEPS, \
        "多按几次也不该超过上限，实际 %d 段" % st["rows"]
    assert st["add_state"] == "disabled", st["add_state"]
    assert "已达上限" in st["add_text"], st["add_text"]


def test_deleting_a_row_re_enables_add_button(cb):
    st = _step(cb, "del_row")
    assert st["rows"] == MAX_STEPS - 1, st["rows"]
    assert st["add_state"] == "normal", st["add_state"]
    assert "添加一段" in st["add_text"], st["add_text"]


def test_editing_existing_combo_prefills_and_offers_delete(cb):
    st = _step(cb, "editor_existing")
    assert st["title"] == "编辑弱网组合", st["title"]
    assert st["name"] == "三连", st["name"]
    assert st["rows"] == 2, "这支组合有两段，实际显示 %d 段" % st["rows"]
    assert st["del_btn_visible"] is True, "编辑已有组合时应当出现删除入口"
    assert st["editing"], "应当记住正在编辑哪一支"


def test_delete_from_editor_removes_combo_and_closes(cb):
    st = _step(cb, "delete_in_editor")
    assert "三连" not in st["names"], "删完还在列表里：%s" % (st["names"],)
    assert st["win"] is True, "删完应当关掉编辑器"
    assert any(d[0] == "askyesno" for d in st["dialogs"]), \
        "删除不可撤销，必须先问一句：%s" % (st["dialogs"],)
    assert any("删除弱网组合" in m for m in st["events"]), st["events"]


# ---------------------------------------------------------------- 说明窗

def test_shortcuts_window_is_reused_not_duplicated(cb):
    """连点两次只提到前台：每点一次多一个窗口，用户会以为程序卡了。"""
    st = _step(cb, "shortcuts_twice")
    assert st["title"] == "键盘快捷键", st["title"]
    assert st["same_window"] is True, "第二次点开了新窗口，应当复用已有窗口"
    assert st["labels"] >= 5, "快捷键窗内容太少，可能没建全：%d" % st["labels"]


def test_param_note_toggles_on_same_key(cb):
    """再点同一个「！」要收起：小窗飘在参数旁边，没有明显关闭路径时用户会以为点不掉。"""
    st = _step(cb, "param_note_toggle")
    assert st["opened"] is True, "第一次点应当打开说明"
    assert "下行带宽" in st["title"], st["title"]
    assert st["closed_by_second_click"] is True, "再点同一个「！」应当收起"


def test_param_note_switches_to_new_key_without_stacking(cb):
    st = _step(cb, "param_note_switch")
    assert st["replaced"] is True, "换参数应当换成新的说明窗，不该保留旧的"
    assert "丢包率" in st["title"], st["title"]


def test_param_note_ignores_unknown_key(cb):
    """未知 key 不该崩，也不该把已经打开的说明窗关掉。"""
    st = _step(cb, "param_note_unknown_key")
    assert st["unchanged"] is True, "未知参数把已有窗口弄没了"


def test_combo_notes_window_opens(cb):
    st = _step(cb, "combo_notes")
    assert st["title"] == "弱网组合说明", st["title"]
    assert st["children"] > 0, "说明窗是空的"


# ---------------------------------------------------------------- 环境共享面板
# gui_share.py 此前一条用例都没执行过。下面每一步都对应一次真实点击，
# 断言的是「用户点完之后看到的反馈对不对」。

def test_share_panel_opens_and_is_reused(cb):
    """连点两次「环境共享」只提到前台：开两个窗口会让用户对着旧的填半天。"""
    st = _step(cb, "share_open")
    assert st["is_toplevel"], "环境共享应当是独立窗口"
    assert st["title"] == "环境共享", st["title"]
    assert set(st["lists"]) == {"share_peers", "share_mine", "share_combo",
                               "share_inbox"}, st["lists"]
    assert _step(cb, "share_reopen")["same_window"] is True, \
        "第二次点开了新窗口，应当复用已有窗口"


def test_share_peer_list_drops_stale_devices(cb):
    """超过 TTL 的设备要从列表消失：留着只会让人对着已关机的机器点推送。"""
    st = _step(cb, "share_peers")
    assert st["count"] == 1, "过期设备没被过滤掉：%s" % (st["names"],)
    assert "书房的台式机" in st["names"][0], st["names"]
    assert not any("早就关机" in n for n in st["names"]), st["names"]


def test_share_name_is_saved(cb):
    st = _step(cb, "share_name")
    assert st["user_name"] == "我的笔记本", st["user_name"]
    assert st["field"] == "我的笔记本", "输入框没被回填成实际生效的名字"


def test_share_pin_rejects_short_and_accepts_four_digits(cb):
    """PIN 不足 4 位要拦下来；合法时把实际生效值写回输入框。"""
    st = _step(cb, "share_pin")
    assert "4 位" in st["bad_tip"], st["bad_tip"]
    assert st["pin"] == "1234", st["pin"]
    assert "1234" in st["good_tip"], st["good_tip"]


def test_share_legacy_toggle_explains_consequence(cb):
    """开关不能只说「已开启」：要说清「只会进收件箱」这个安全后果。"""
    st = _step(cb, "share_legacy")
    assert "只会进收件箱" in st["on_tip"], st["on_tip"]
    assert "拒绝" in st["off_tip"], st["off_tip"]
    assert st["allow"] is False, "关掉之后引擎状态没跟着关"


def test_share_push_button_disabled_until_peer_and_content_selected(cb):
    """没选设备或没选内容时按钮置灰，而不是点了没反应让人猜。"""
    st = _step(cb, "share_sync_buttons")
    assert st["without_selection"] == "disabled", st["without_selection"]
    assert st["with_selection"] == "normal", st["with_selection"]
    assert st["inbox_buttons"] == "disabled", \
        "收件箱没选中时，三个处理按钮应当置灰：%s" % (st["inbox_buttons"],)


def test_share_push_failure_is_reported_and_button_restored(cb):
    """推不通要给出失败原因，并且按钮文字不能卡在「推送中…」。"""
    st = _step(cb, "share_push_unreachable")
    assert st["tip"].startswith("推送失败"), st["tip"]
    assert st["btn_text"] == "→ 推送所选内容", \
        "推送失败后按钮还写着 %r，用户会以为卡住了" % (st["btn_text"],)


def test_share_inbox_keep_discards_pushed_copy(cb):
    """「保留本地」= 丢掉对方那版，本地参数一个字节都不该动。"""
    st = _step(cb, "share_inbox_keep")
    assert st["inbox_before"] == 1, st["inbox_before"]
    assert st["inbox_after"] == 0, "处理后条目没从收件箱移除"
    assert st["local_down"] == 100, "本地版本被改成了 %r" % (st["local_down"],)
    assert "保留本地版本" in st["tip"], st["tip"]


def test_share_inbox_overwrite_replaces_local(cb):
    st = _step(cb, "share_inbox_overwrite")
    assert st["local_down"] == 777, "覆盖后本地仍是 %r" % (st["local_down"],)
    assert st["inbox_after"] == 0, "处理后条目没从收件箱移除"
    assert "覆盖本地版本" in st["tip"], st["tip"]


def test_share_inbox_rename_creates_new_and_keeps_local(cb):
    """「另存为」必须同时满足：新名字出现、本地那支原样不动。"""
    st = _step(cb, "share_inbox_rename")
    assert "另存的名字" in st["names"], st["names"]
    assert st["local_down"] == 100, "另存把本地版本也改掉了：%r" % (st["local_down"],)
    assert st["inbox_after"] == 0, "处理后条目没从收件箱移除"
    assert "另存为新环境" in st["tip"], st["tip"]


def test_share_inbox_actions_do_nothing_without_selection(cb):
    """没选中条目时点「保留本地」不能误处理别的条子。"""
    st = _step(cb, "share_inbox_nothing_selected")
    assert st["unchanged"] is True, "没选中也改了提示文案，说明误处理了某条"


def test_share_close_returns_and_clears_state(cb):
    st = _step(cb, "share_close")
    assert st["returned"] is True, "关窗应当返回 True（未开时返回 False）"
    assert st["win"] is True, "关完 share_win 还挂着，下次打开会提到一个死窗口"
