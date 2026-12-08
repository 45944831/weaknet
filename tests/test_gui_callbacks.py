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
        "share_push_ok", "share_pin_refresh",
        "usb_refresh_no_adb", "usb_refresh_error", "usb_pick_adb_missing",
        "usb_pick_adb_ok", "usb_devices_one", "usb_devices_keep_selection",
        "usb_devices_blocked", "usb_devices_empty", "usb_devices_quiet_no_dialog",
        "usb_pick_event", "usb_connect_ok", "usb_connect_ok_but_not_limiting",
        "usb_connect_rejected", "usb_connect_preflight", "usb_connect_reverse",
        "usb_connect_unknown_stage", "usb_connect_prev_cleanup",
        "usb_connect_prev_pending", "usb_connect_no_device",
        "usb_disconnect_restored", "usb_disconnect_pending", "usb_disconnect_failed",
        "usb_disconnect_no_adb", "usb_disconnect_wait_sync",
        "usb_restore_on_close", "usb_restore_on_close_no_device",
        "usb_run_real_thread", "usb_run_wraps_exception", "usb_run_busy_is_ignored",
        "usb_stale_hint", "usb_run_non_dict_result",
        "scope_initial", "scope_all_noop", "scope_open", "scope_open_again",
        "scope_select", "scope_search", "scope_all_filtered", "scope_clear_filtered",
        "scope_clear_all", "scope_close_dirty_keep", "scope_close_dirty_discard",
        "scope_close_when_closed", "scope_close_clean", "scope_sync_count_no_win",
        "scope_apply_only", "scope_apply_exclude", "scope_apply_empty_only",
        "scope_all_from_only", "scope_all_with_win_open", "scope_reload_with_win",
        "custom_field_bad_keeps_old_value", "custom_field_fixed_hides_error",
        "custom_apply_zero_means_direct", "custom_apply_values",
        "export_cancelled", "export_redacted", "export_write_fails",
        "export_opens_after_save", "sysproxy_unsupported_platform",
        "sysproxy_on_then_off", "sysproxy_failure_explained", "lan_declined",
        "lan_back_to_local", "lan_switch_failed", "run_toggle", "stop_all",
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


def test_share_push_success_names_peer_and_every_content_kind(cb):
    """成功那句要同时说清四件事：推给谁、推了什么、有没有要等确认、有没有被退回。

    只写「推送成功」的话，用户看到对方那边少了一支环境，会以为是对方删了。
    """
    st = _step(cb, "share_push_ok")
    tip = st["tip"]
    assert tip.startswith("已推送给「书房的台式机」："), tip
    assert "地铁刷视频卡顿" in tip, "没说是哪个环境：%r" % (tip,)
    assert "🔀 通勤路上" in tip, "组合没和普通场景区分开：%r" % (tip,)
    assert "等他确认" in tip, "对方有同名内容却没提要等确认：%r" % (tip,)
    assert "塞不下的那支" in tip, "对方收不下的那部分没列出来：%r" % (tip,)
    assert st["btn_text"] == "→ 推送所选内容", st["btn_text"]
    assert st["btn_state"] == "normal", "推送成功后按钮还停在禁用态"


def test_share_pin_refresh_changes_it_and_shows_the_new_one(cb):
    """「换一个」之后输入框里必须是**新**PIN：留着旧的，用户会照着念给对面。"""
    st = _step(cb, "share_pin_refresh")
    assert st["changed"] is True, "点了换新 PIN，值却没变"
    assert len(st["field"]) == 4 and st["field"].isdigit(), st["field"]
    assert st["field"] in st["tip"], \
        "输入框 %r 和提示里的 PIN 对不上：%r" % (st["field"], st["tip"])
    assert "已换新 PIN" in st["tip"], st["tip"]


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


# ---------------------------------------------------------------- USB 手机弱网
# gui_usb.py 同样一条用例都没执行过。这一块的难点不在逻辑而在**后果**：接管
# 手机会改系统代理，写坏了手机就上不了网，而用户只看得到一行状态文案。所以下面
# 每一步断言的都是「这行文案有没有把该说的事说清楚」——尤其是失败路径：只说
# 「失败」等于让用户自己去猜手机现在是不是还在断网。

def test_usb_without_adb_says_where_to_get_it(cb):
    """没 adb 不是「未知错误」：用户得知道去 Android SDK 的 platform-tools 找。"""
    st = _step(cb, "usb_refresh_no_adb")
    assert "未找到 adb.exe" in st["state"], st["state"]
    assert st["dialogs"][0][0] == "error", st["dialogs"]
    assert st["dialogs"][0][1] == "USB 手机弱网", st["dialogs"]
    assert "platform-tools" in _texts(st), _texts(st)


def test_usb_refresh_failure_shows_adb_reason_verbatim(cb):
    """adb server 起不来时要把原始报错带出来，否则用户没法搜。"""
    st = _step(cb, "usb_refresh_error")
    assert st["state"].startswith("读取设备失败："), st["state"]
    assert "adb server is out of date" in st["state"], \
        "状态栏把 adb 的原话吞了：%r" % (st["state"],)
    assert st["dialogs"][0][1] == "刷新设备", st["dialogs"]


def test_usb_pick_adb_rejects_missing_file_and_keeps_old_one(cb):
    """选了个不存在的路径：要拦下来，并且不能把原来能用的 adb 换掉。"""
    st = _step(cb, "usb_pick_adb_missing")
    assert st["adb"] and st["adb"].endswith("adb_fake.exe"), \
        "选失败却把已配置的 adb 改掉了：%r" % (st["adb"],)
    assert "文件不存在" in _texts(st), _texts(st)


def test_usb_pick_adb_saves_choice_and_labels_it(cb):
    """选好的路径要落盘（下次启动不用再选）并在面板上写出来。"""
    st = _step(cb, "usb_pick_adb_ok")
    assert st["adb"].endswith("adb.exe"), st["adb"]
    assert st["saved"] == st["adb"], \
        "选完没存进设置：saved=%r" % (st["saved"],)
    assert st["label"] == "adb：" + st["adb"], st["label"]


def test_usb_device_list_shows_model_and_picks_first(cb):
    """有型号就带上型号：两台同型号手机只显示序列号时根本分不清哪台是哪台。"""
    st = _step(cb, "usb_devices_one")
    assert st["values"] == ["Redmi  AAA", "BBB"], st["values"]
    assert st["serial"] == "AAA", "默认没选中第一台：%r" % (st["serial"],)
    assert st["index"] == 0, st["index"]
    assert st["state"] == "已发现 2 台设备，选一台点「连接手机」。", st["state"]


def test_usb_refresh_keeps_what_user_already_selected(cb):
    """刷新一次就把选择弹回第一台，插着三台手机的用户每次都要重选。"""
    st = _step(cb, "usb_devices_keep_selection")
    assert st["serial"] == "BBB", st["serial"]
    assert st["index"] == 1, "下拉框没跟着选中项走：%d" % st["index"]


def test_usb_unauthorized_device_is_named_with_the_fix(cb):
    """未授权是最常见的一种「插了但连不上」，必须点名是哪台、并说清怎么办。"""
    st = _step(cb, "usb_devices_blocked")
    assert "B2" in st["state"] and "unauthorized" in st["state"], st["state"]
    assert st["serial"] is None, "没有可用设备却留着选中态：%r" % (st["serial"],)
    assert st["dialogs"][0][1] == "设备未授权", st["dialogs"]
    assert "允许 USB 调试" in _texts(st), _texts(st)


def test_usb_empty_list_tells_user_what_to_check(cb):
    """「没有可用设备」后面必须跟具体动作，否则用户只会反复点刷新。"""
    st = _step(cb, "usb_devices_empty")
    body = _texts(st)
    assert "没有检测到手机" in st["state"], st["state"]
    assert st["dialogs"][0][1] == "没有可用设备", st["dialogs"]
    assert "USB 调试" in body and "传数据" in body, body
    assert "3." in body, "三件事没列全：%r" % (body,)


def test_usb_quiet_refresh_never_pops_dialog(cb):
    """选完 adb 会自动刷一次；那次是静默的，弹框会盖住用户刚点的按钮。"""
    st = _step(cb, "usb_devices_quiet_no_dialog")
    assert st["dialogs"] == [], st["dialogs"]


def test_usb_combo_selection_decides_which_phone_gets_taken_over(cb):
    st = _step(cb, "usb_pick_event")
    assert st["serial"] == "BBB", "下拉框选了第二台，实际要连的是 %r" % (st["serial"],)


def test_usb_connect_success_records_serial_and_local_port(cb):
    """接管成功要记住「哪台 + 本机哪个端口」：断开时全靠这两个值还原。"""
    st = _step(cb, "usb_connect_ok")
    assert st["on"] is True, "接管成功却没置位"
    assert st["conn"] == "AAA", st["conn"]
    assert st["port"] == 8888, \
        "记下的端口是 %r，应当是本机代理端口 8888（不是手机侧看到的那个）" % (st["port"],)
    assert st["state"] == "已接管 AAA → 127.0.0.1:18888", st["state"]
    assert st["btn"] == "重新连接", \
        "接管后按钮还写着 %r，用户会以为没连上" % (st["btn"],)


def test_usb_connect_without_limiting_says_it_is_plain_proxy(cb):
    """限速没开时流量只是过了一遍代理：不说清楚，用户会以为在测弱网。"""
    st = _step(cb, "usb_connect_ok_but_not_limiting")
    assert st["on"] is True, "接管本身是成功的"
    assert "限速未开启" in st["state"], st["state"]
    assert "等同直连" in st["state"], st["state"]


def test_usb_settings_rejection_explains_the_rom_limit(cb):
    """写不进全局代理是国产 ROM 的常态，不是用户操作错 —— 要给出替代途径。"""
    st = _step(cb, "usb_connect_rejected")
    assert st["on"] is False, "失败了却记成已接管，断开时会去清一台没接管的手机"
    assert st["state"] == "连接失败（settings）", st["state"]
    assert st["dialogs"][0][1] == "手机拒绝了代理设置", st["dialogs"]
    body = _texts(st)
    assert "WRITE_SECURE_SETTINGS" in body, body
    assert "VpnService" in body, "没给出「装 APK」这条退路：%r" % (body,)


def test_usb_connect_failure_is_titled_by_stage(cb):
    """每种失败给不同的标题：全写成「连接失败」的话，用户不知道该去查哪一环。

    三种失败写在同一个用例里而不是 parametrize：负对照脚本是直接拿观察结果调
    用例函数的，带参数的用例它调不动（会以「抛了非断言异常」记一笔），那三条
    断言就再也不会有变异去验证它们还在不在。
    """
    want = {
        "usb_connect_preflight": ("preflight", "读不到手机状态"),
        "usb_connect_reverse": ("reverse", "端口映射失败"),
        "usb_connect_unknown_stage": ("adb", "连接手机失败"),
    }
    for name, (stage, title) in want.items():
        st = _step(cb, name)
        assert st["on"] is False, "%s 失败却记成已接管" % name
        assert st["state"] == "连接失败（%s）" % stage, "%s: %s" % (name, st["state"])
        assert st["dialogs"][0][1] == title, "%s: %s" % (name, st["dialogs"])
        assert st["dialogs"][0][2], "%s 弹了个空框" % name


def test_usb_previous_phone_must_be_restored_before_taking_over_new_one(cb):
    """上一台没还原就接新机 = 两台手机同时指着本机，而界面只记得后一台。"""
    st = _step(cb, "usb_connect_prev_cleanup")
    assert st["on"] is False, "上一台没还原却继续接管了新机"
    assert st["state"] == "连接失败（prev-cleanup）", st["state"]
    assert st["dialogs"][0][1] == "上一台手机未还原", st["dialogs"]
    assert "OLD" in _texts(st), "没说清是哪一台没还原：%r" % (_texts(st),)


def test_usb_previous_phone_pending_does_not_block_new_connection(cb):
    """回读不了不等于没还原（手机多半已经拔了）：拦住新连接只会让人干着急。"""
    st = _step(cb, "usb_connect_prev_pending")
    assert st["on"] is True, "待确认状态被当成了失败"
    assert "已接管 AAA" in st["state"], st["state"]


def test_usb_connect_without_device_points_at_refresh(cb):
    st = _step(cb, "usb_connect_no_device")
    assert st["state"] == "还没选设备 —— 先点「🔄 刷新设备」。", st["state"]
    assert st["dialogs"][0][1] == "连接手机", st["dialogs"]
    assert "刷新设备" in _texts(st), _texts(st)


def test_usb_disconnect_restored_resets_the_button(cb):
    st = _step(cb, "usb_disconnect_restored")
    assert st["on"] is False, st["on"]
    assert st["state"] == "已断开，手机恢复直连", st["state"]
    assert st["btn"] == "连接手机", \
        "还原后按钮还写着 %r，用户不知道还能不能再连" % (st["btn"],)


def test_usb_disconnect_pending_says_reconnect_and_disconnect_again(cb):
    """命令下发但读不回来：既不能报成功也不能报失败，得告诉用户下一步做什么。"""
    st = _step(cb, "usb_disconnect_pending")
    assert st["on"] is False, "已经下发还原，界面不该还显示着「已接管」"
    assert "无法回读确认" in st["state"], st["state"]
    assert "再点一次「断开」" in st["state"], st["state"]


def test_usb_disconnect_failure_keeps_takeover_flag_and_manual_steps(cb):
    """还原失败必须留着「已接管」：清了标志界面就骗人「手机好了」，而它还断着网。"""
    st = _step(cb, "usb_disconnect_failed")
    assert st["on"] is True, "还原失败却把接管状态清了，用户会以为手机已经恢复"
    assert "还原手机失败" in st["state"], st["state"]
    assert "请手动检查手机代理" in st["state"], st["state"]
    assert st["dialogs"][0][1] == "还原手机失败", st["dialogs"]
    assert "http_proxy :0" in _texts(st), \
        "没给出能直接粘的命令：%r" % (_texts(st),)


def test_usb_disconnect_without_adb_tells_user_to_fix_it_by_hand(cb):
    """adb 没了就真的清不掉，这时候含糊其辞等于让手机一直上不了网。"""
    st = _step(cb, "usb_disconnect_no_adb")
    assert "无法自动还原" in st["state"], st["state"]
    assert st["dialogs"][0][1] == "无法还原手机", st["dialogs"]
    assert "手动" in _texts(st), _texts(st)


def test_usb_disconnect_wait_runs_synchronously(cb):
    """退出路径用 wait=True：没有事件循环可等，必须当场拿到结果。"""
    st = _step(cb, "usb_disconnect_wait_sync")
    assert st["on"] is False, st["on"]
    assert st["state"] == "已断开，手机恢复直连", st["state"]


def test_usb_close_restores_phone_before_exit(cb):
    """直接关窗也要还原：否则手机重启前一直指着一个已经关掉的端口。"""
    st = _step(cb, "usb_restore_on_close")
    assert st["on"] is False, "退出时没还原手机代理"
    assert st["state"] == "已断开，手机恢复直连", st["state"]


def test_usb_close_without_takeover_does_nothing(cb):
    st = _step(cb, "usb_restore_on_close_no_device")
    assert st["unchanged"] is True, "没接管过却改动了状态文案"


def test_usb_background_job_releases_busy_state(cb):
    """后台任务做完必须解锁按钮，否则整个 USB 面板会一直卡在「连接中…」。"""
    st = _step(cb, "usb_run_real_thread")
    assert st["done"] == 1, "后台结果没回到主线程：%r" % (st["done"],)
    assert st["busy_after"] is False, "跑完还标着忙"
    assert st["btn_state"] == "normal", st["btn_state"]


def test_usb_background_exception_becomes_readable_failure(cb):
    """后台线程抛异常不能悄悄消失：要变成一条能显示给用户的失败结果。"""
    st = _step(cb, "usb_run_wraps_exception")
    assert st["stage"] == "adb", st["stage"]
    assert st["msg"] == "RuntimeError: adb 炸了", st["msg"]


def test_usb_buttons_lock_while_busy_and_restore_after(cb):
    """忙时按钮置灰 + 文案改「连接中…」，闲时两个都要回来。"""
    st = _step(cb, "usb_run_busy_is_ignored")
    assert st["busy_state"] == "disabled", st["busy_state"]
    assert st["busy_text"] == "连接中…", st["busy_text"]
    assert st["scan_state"] == "disabled", "扫描按钮在忙时还能点，会并发起第二个 adb"
    assert st["still_busy"] is True, "忙时又起了一个后台任务"
    assert st["idle_text"] == "连接手机", st["idle_text"]
    assert st["idle_state"] == "normal", st["idle_state"]


def test_usb_stale_takeover_is_surfaced_and_preselected(cb):
    """上次进程被强杀留下的接管：要主动提示并选中那台，否则用户点「断开」清的是
    下拉框里那台正常手机，残留那台继续断网。"""
    st = _step(cb, "usb_stale_hint")
    assert st["loaded"] is True, \
        "没读回用户选过的 adb 路径 —— 「已指定」这条分支没走到"
    assert "上次未清理" in st["state"] and "STALE1" in st["state"], st["state"]
    assert st["hot"] == ["STALE1"], st["hot"]
    assert st["hot_hint"] is True, "在线残留没提示"
    assert st["cold_hint"] is True, "离线残留没提示「插回后点断开」"
    assert st["auto_selected"] == "STALE1", \
        "唯一一台在线残留没被自动选中，用户会去断开另一台：%r" % (st["auto_selected"],)


def test_usb_non_dict_result_is_reported_as_failure(cb):
    """adb 层返回了意料之外的东西：当成失败报出来，不能当成功往下走。"""
    st = _step(cb, "usb_run_non_dict_result")
    assert st["ok"] is False, st["ok"]
    assert "意外的结果" in st["msg"], st["msg"]


# ---------------------------------------------------------------- 接管范围
# gui_scope.py 的二级窗口此前一次都没被执行过。它决定「哪些程序进弱网」：
# 勾错或保存错都不会崩，但会把某些程序静默排除在测试之外 —— 报告里看不出来。
# 候选程序在探针里固定成 alpha/beta/gamma 三个，所以下面能写死名字与条数。

def test_scope_defaults_to_all_and_highlights_the_active_entry(cb):
    """默认全部接管；两个入口里生效的那个要有实心标记，否则看不出当前状态。"""
    st = _step(cb, "scope_initial")
    assert st["mode"] == "all", st["mode"]
    assert st["lab"] == "全部程序", st["lab"]
    assert st["all_btn"].startswith("✔"), \
        "生效中的「接管一切」没有实心标记：%r" % (st["all_btn"],)
    assert not st["open_btn"].startswith("✔"), st["open_btn"]


def test_scope_all_does_not_log_when_already_all(cb):
    """已经是全部接管时再点一次不该多写一条日志：长测里日志是给用户看的。"""
    st = _step(cb, "scope_all_noop")
    assert st["mode"] == "all", st["mode"]
    assert st["events"] == [], "重复点「接管一切」写了日志：%s" % (st["events"],)


def test_scope_window_lists_candidates_and_starts_clean(cb):
    st = _step(cb, "scope_open")
    assert st["is_toplevel"] is True, "接管范围应当是独立窗口"
    assert st["title"] == "接管范围", st["title"]
    assert st["view"] == ["alpha.exe", "beta.exe", "gamma.exe"], st["view"]
    assert st["count"] == "已选 0 项", st["count"]
    assert st["label"] == "共 3 项", st["label"]
    assert st["mode"] == "all", "打开时没回填引擎当前模式：%r" % (st["mode"],)
    assert st["dirty"] is False, "刚打开就被判成有未保存改动"


def test_scope_window_is_reused_not_duplicated(cb):
    """连点两次只提到前台：开两个窗口时用户会在旧窗口里勾半天再保存。"""
    st = _step(cb, "scope_open_again")
    assert st["same"] is True, "第二次点开了新窗口"
    assert st["after"] == st["before"], \
        "多出一个顶层窗口：%d → %d" % (st["before"], st["after"])


def test_scope_selecting_marks_unsaved(cb):
    st = _step(cb, "scope_select")
    assert st["sel"] == ["alpha.exe"], st["sel"]
    assert st["count"] == "已选 1 项 · 未保存", st["count"]
    assert st["dirty"] is True, "勾了却没标「未保存」"


def test_scope_search_filters_view_but_keeps_hidden_selection(cb):
    """搜索只是把列表筛短，不能顺手把被筛掉的那几项取消勾选。"""
    st = _step(cb, "scope_search")
    assert st["view"] == ["beta.exe"], st["view"]
    assert st["label"] == "筛出 1 / 共 3 项", st["label"]
    assert st["kept"] == ["alpha.exe"], \
        "搜索把已经勾上的项弄丢了：%s" % (st["kept"],)


def test_scope_select_all_only_touches_filtered_items(cb):
    """「全选」作用于当前筛选结果：否则用户搜一个词点全选，会把全部程序都选上。"""
    on = _step(cb, "scope_all_filtered")
    assert on["sel"] == ["alpha.exe", "beta.exe"], on["sel"]
    assert on["count"] == "已选 2 项 · 未保存", on["count"]
    off = _step(cb, "scope_clear_filtered")
    assert off["sel"] == ["alpha.exe"], \
        "「清空」把筛选外的勾选也清了：%s" % (off["sel"],)


def test_scope_clear_empties_everything(cb):
    st = _step(cb, "scope_clear_all")
    assert st["sel"] == [], st["sel"]
    assert st["view"] == 3, "清空勾选不该影响列表内容：%d" % (st["view"],)


def test_scope_close_with_unsaved_changes_asks_first(cb):
    """勾了半天点错关闭很恼人：必须先问一句，答「否」就留在窗口里。"""
    st = _step(cb, "scope_close_dirty_keep")
    assert st["returned"] is False, "用户选了「不放弃」，窗口却被关掉了"
    assert st["win"] is True, st["win"]
    assert [d[0] for d in st["dialogs"]] == ["askyesno"], st["dialogs"]
    assert "还没保存" in _texts(st), _texts(st)


def test_scope_close_discards_unsaved_changes(cb):
    """答「是」之后要把窗口里的临时勾选丢掉，回到引擎当前值。"""
    st = _step(cb, "scope_close_dirty_discard")
    assert st["returned"] is True, st["returned"]
    assert st["win"] is True, "窗口没被销毁"
    assert st["mode"] == "all", "关窗后模式没回滚：%r" % (st["mode"],)
    assert st["sel"] == [], "关窗后勾选没回滚：%s" % (st["sel"],)


def test_scope_close_without_changes_does_not_ask(cb):
    st = _step(cb, "scope_close_clean")
    assert st["returned"] is True, st["returned"]
    assert st["win"] is True, "窗口没被销毁"
    assert st["dialogs"] == [], "没有任何改动却弹了确认框：%s" % (st["dialogs"],)


def test_scope_close_when_not_open_returns_false(cb):
    st = _step(cb, "scope_close_when_closed")
    assert st["returned"] is False, "窗口没开却报「关掉了」"


def test_scope_count_sync_is_safe_after_window_closed(cb):
    """窗口关掉后计数标签已销毁：主界面每次刷新都会调到这里，抛异常就是刷不动。"""
    st = _step(cb, "scope_sync_count_no_win")
    assert st["win"] is True, "这一步应当在「窗口已关」的状态下跑"


def test_scope_apply_only_saves_and_relabels(cb):
    """保存「仅接管选定」后：引擎要变、主界面摘要要变、入口高亮要换到另一个。"""
    st = _step(cb, "scope_apply_only")
    assert st["mode"] == "only", st["mode"]
    assert st["list"] == ["alpha.exe", "beta.exe"], st["list"]
    assert st["win"] is True, "保存后窗口没关"
    assert st["lab"] == "仅接管 2 个程序（alpha.exe, beta.exe）", st["lab"]
    assert st["open_btn"].startswith("✔"), \
        "生效入口没换到「接管范围…」：%r" % (st["open_btn"],)
    assert not st["all_btn"].startswith("✔"), st["all_btn"]
    assert any("仅 alpha.exe, beta.exe" in m for m in st["events"]), st["events"]


def test_scope_apply_exclude_prefills_from_engine(cb):
    """打开窗口时以引擎当前名单为起点：改一次模式不该把上次勾的全清掉。"""
    st = _step(cb, "scope_apply_exclude")
    assert st["mode"] == "exclude", st["mode"]
    assert st["list"] == ["alpha.exe", "beta.exe", "gamma.exe"], \
        "引擎里原有的两项没被带进来：%s" % (st["list"],)
    assert st["lab"] == "排除 3 个程序（alpha.exe, beta.exe, gamma.exe）", st["lab"]


def test_scope_apply_empty_only_explains_it_blocks_everything(cb):
    """「仅接管」但一个都没勾 = 完全不接管。这行文案必须说破，否则用户以为在测。"""
    st = _step(cb, "scope_apply_empty_only")
    assert st["mode"] == "only", st["mode"]
    assert st["list"] == [], st["list"]
    assert st["lab"] == "仅接管 0 个程序（空名单 = 不接管任何程序）", st["lab"]
    assert any("不接管任何程序" in m for m in st["events"]), st["events"]


def test_scope_back_to_all_resets_list_and_highlight(cb):
    st = _step(cb, "scope_all_from_only")
    assert st["mode"] == "all", st["mode"]
    assert st["list"] == [], "回到「全部接管」后名单还留着：%s" % (st["list"],)
    assert st["lab"] == "全部程序", st["lab"]
    assert st["all_btn"].startswith("✔"), st["all_btn"]
    assert any("全部程序" in m for m in st["events"]), st["events"]


def test_scope_all_redraws_the_open_window(cb):
    """窗口开着时点「接管一切」：列表里的勾要跟着清掉，不然看到的和生效的不一致。"""
    st = _step(cb, "scope_all_with_win_open")
    assert st["mode"] == "all", st["mode"]
    assert st["sel"] == [], st["sel"]
    assert st["view"] == ["alpha.exe", "beta.exe", "gamma.exe"], st["view"]


def test_scope_reload_picks_up_newly_seen_processes(cb):
    """「刷新列表」要能捞到新出现的程序：不然用户得关掉窗口重开。"""
    st = _step(cb, "scope_reload_with_win")
    assert "delta.exe" in st["view"], st["view"]
    assert st["view"] == sorted(st["view"]), "列表没排序：%s" % (st["view"],)


# ---------------------------------------------------------------- 自定义参数
# 这一段测的是「填错了会怎样」。把非法输入当成 0 是最坏的退化：0 是合法参数，
# 界面上看不出改过，而用户配好的限速被悄悄改成「直连」。

def test_custom_field_error_keeps_previous_value_and_names_the_field(cb):
    """填错一项要：保留原值、把那一位回填、行内点名是哪一项。"""
    st = _step(cb, "custom_field_bad_keeps_old_value")
    assert st["bad"] == ["下行带宽"], st["bad"]
    assert st["kept"] == 0, "填错的值被当成 0 直接用了：%r" % (st["kept"],)
    assert st["field"] == st["before"], \
        "输入框没回填成实际生效值：%r != %r" % (st["field"], st["before"])
    assert st["err_visible"] is True, "填错了却没有任何行内提示"
    assert "保留原值" in st["err"], st["err"]
    assert "下行带宽" in st["err"], st["err"]


def test_custom_field_error_disappears_after_fixing(cb):
    st = _step(cb, "custom_field_fixed_hides_error")
    assert st["bad"] == [], st["bad"]
    assert st["down"] == 500, st["down"]
    assert st["err_visible"] is False, "改对之后错误提示还挂在那儿"


def test_custom_all_zero_is_named_direct_connection(cb):
    """九项全 0 等于不限速，名字要跟着变成「直连（不限制）」。"""
    st = _step(cb, "custom_apply_zero_means_direct")
    assert st["name"] == "直连（不限制）", st["name"]
    assert any("直连（不限制）" in m for m in st["events"]), st["events"]


def test_custom_apply_does_not_touch_live_params_while_stopped(cb):
    """没开限速时点「应用」只记下参数：替用户开始测试，流量会在他没点头时被限住。"""
    st = _step(cb, "custom_apply_values")
    assert st["down"] == 0 and st["lat"] == 0, \
        "未开启限速却改动了生效参数：down=%r lat=%r" % (st["down"], st["lat"])
    assert any("未开启限速，未生效" in m for m in st["events"]), st["events"]
    assert any("自定义" in m for m in st["events"]), st["events"]


# ---------------------------------------------------------------- 导出报告
# 报告会被转发给开发、贴进 issue：默认脱敏、事件里只记文件名，是两条硬约束。

def test_export_cancelled_writes_nothing(cb):
    st = _step(cb, "export_cancelled")
    assert st["written"] is False, "点了取消却还是写出了文件"
    assert st["save_asked"] == 0, "取消之后还弹了保存对话框"
    assert [d[0] for d in st["dialogs"]] == ["askyesnocancel"], st["dialogs"]


def test_export_saves_report_and_logs_only_the_filename(cb):
    """事件环会随下一份报告一起导出：记完整路径等于把本机用户名送给对方。"""
    st = _step(cb, "export_redacted")
    assert st["written"] is True, "报告没落盘"
    assert st["size"] > 500, "报告只有 %d 字节，像是空文件" % (st["size"],)
    assert st["event"] == ["已导出测试报告：report.md"], st["event"]
    assert st["full_path_in_event"] is False, \
        "事件里带了完整路径（含 Windows 用户名）：%s" % (st["event"],)


def test_export_write_failure_is_reported(cb):
    st = _step(cb, "export_write_fails")
    assert st["written"] is False, st["written"]
    assert any(d[0] == "error" for d in st["dialogs"]), \
        "写盘失败却一声不响，用户会以为功能不存在：%s" % (st["dialogs"],)
    assert "保存失败" in _texts(st), _texts(st)


def test_export_offers_to_open_the_saved_file(cb):
    st = _step(cb, "export_opens_after_save")
    assert st["written"] is True, st["written"]
    assert st["opened"] and st["opened"][0].endswith("open_me.md"), st["opened"]


# ---------------------------------------------------------------- 系统代理 / 局域网
# 这两处会改本机真实状态，探针里一律换成桩：验的是「失败时会不会谎报成功」。

def test_sysproxy_on_unsupported_platform_explains(cb):
    st = _step(cb, "sysproxy_unsupported_platform")
    assert [d[0] for d in st["dialogs"]] == ["info"], st["dialogs"]
    assert "仅支持 Windows" in _texts(st), _texts(st)


def test_sysproxy_toggle_takes_over_and_releases(cb):
    """判断依据是「本实例有没有接管」，不是「系统代理开没开」："""
    st = _step(cb, "sysproxy_on_then_off")
    assert st["on"] is True, "点「接管」没开起来"
    assert st["off"] is False, "点「解除」没关掉"
    assert any("已开启本机流量接管" in m for m in st["events"]), st["events"]
    assert any("已解除本机流量接管" in m for m in st["events"]), st["events"]


def test_sysproxy_failure_gives_actionable_causes(cb):
    st = _step(cb, "sysproxy_failure_explained")
    assert any(d[0] == "error" for d in st["dialogs"]), st["dialogs"]
    body = _texts(st)
    assert "管理员" in body and "组策略" in body, body


def test_lan_requires_confirmation_before_opening_to_the_lan(cb):
    """绑 0.0.0.0 等于把代理端口交给整个网段：必须先说清楚再问一句。"""
    st = _step(cb, "lan_declined")
    assert st["host"] == "127.0.0.1", "用户点了「否」却还是切到了 %r" % (st["host"],)
    assert [d[0] for d in st["dialogs"]] == ["askyesno"], st["dialogs"]
    body = _texts(st)
    assert "同一网段" in body and "可信任" in body, body
    assert "127.0.0.1:8888" in body, "没告诉用户设备端该填什么：%r" % (body,)


def test_lan_switch_back_to_local_is_logged(cb):
    st = _step(cb, "lan_back_to_local")
    assert any("仅本机" in m for m in st["events"]), st["events"]


def test_lan_switch_failure_does_not_claim_success(cb):
    """回读地址没变就是没切成功：这时候打一条「已切回本机」等于骗人。"""
    st = _step(cb, "lan_switch_failed")
    assert st["events"] == [], "切失败却写了成功日志：%s" % (st["events"],)
    assert st["dialogs"] == [], st["dialogs"]


# ---------------------------------------------------------------- 限速总开关

def test_run_toggle_updates_button_and_logs(cb):
    """开关要能一眼看出当前是「开」还是「关」，日志也要能对上。"""
    st = _step(cb, "run_toggle")
    assert st["on"]["limit"] is True, "点了开启但引擎没开"
    assert st["on"]["btn"] == "⏹ 停止限速（恢复直连）", st["on"]["btn"]
    assert st["off"]["limit"] is False, "点了停止但引擎还开着"
    assert st["off"]["btn"] == "▶ 开启限速", st["off"]["btn"]
    assert st["events"][:2] == ["开启限速", "停止限速，恢复直连"], st["events"]


def test_stop_all_is_the_same_as_turning_the_switch_off(cb):
    """两个入口干同一件事：文案和行为都不能分叉。"""
    st = _step(cb, "stop_all")
    assert st["after"]["limit"] is False, st["after"]
    assert st["after"]["btn"] == "▶ 开启限速", st["after"]["btn"]
    assert any("停止限速，恢复直连" in m for m in st["events"]), st["events"]


# ---------------------------------------------------------------- 关窗
# 关窗时漏掉任何一项清理（手机代理、系统代理），用户都要在关掉程序之后才发现。

def test_close_restores_phone_and_releases_system_proxy(cb):
    close = cb["close"]
    assert "crashed" not in close, close.get("crashed")
    assert close["usb_on"] is False, "退出时没还原手机代理"
    assert close["sysproxy_released"] is True, "退出时没解除自己接管的系统代理"
    assert close["closing"] is True, "没置 _closing，在途回调还会往已销毁的窗口里写"
    assert close["window_alive"] is False, "窗口没销毁，进程会挂在那儿"
    assert any("退出：已解除本机流量接管" in m for m in close["events"]), close["events"]


def test_close_is_idempotent(cb):
    """关两次不能崩：WM_DELETE_WINDOW 与 atexit 可能各触发一次。"""
    assert cb["close"]["second_call_ok"] is True, cb["close"]
