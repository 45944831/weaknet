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

拆分说明
--------
181 条用例按「用户在做哪件事」拆成 9 个兄弟文件（场景 / 组合编辑器 /
说明窗与共享 / 手机弱网 / 接管范围 / 参数与开关 / 启动 / 窗口交互 / 兜底
分支），见 `tests/test_gui_cb_*.py`。本文件只留**探针自身的契约**：步骤
清单没漏、没有步骤吞异常、上限是产品定的 5 段 —— 这三条一红，别的文件
的断言就都在读一份不可信的数据。
夹具与判读函数在 `tests/_cb_probe.py`。
"""
import pytest

pytestmark = pytest.mark.integration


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
        "custom_apply_zero_means_direct", "custom_apply_only_loss_down", "custom_apply_values",
        "export_cancelled", "export_redacted", "export_write_fails",
        "export_opens_after_save", "sysproxy_unsupported_platform",
        "sysproxy_on_then_off", "sysproxy_failure_explained", "lan_declined",
        "lan_back_to_local", "lan_switch_failed", "run_toggle", "stop_all",
        "run_takeover_prompt_accept", "run_takeover_prompt_once",
        "run_takeover_prompt_decline", "run_takeover_prompt_already_owned",
        # 快捷键守卫 / 左栏滚动 / 折叠卡片
        "shortcut_runs_action", "shortcut_blocked_in_text", "shortcut_focus_error",
        "shortcut_unknown_action", "shortcut_blocked_when_closing",
        "dialog_open_blocks_shortcut", "shortcut_window_reentry",
        "shortcut_window_rebuild", "shortcut_window_close_edges",
        "left_hit", "left_wheel", "left_scrollbar_toggle",
        "left_scrollbar_defensive", "left_ensure_visible", "fold_toggle",
        "goto_new_scene",
        # 自定义场景增删
        "save_mine_rejects_empty_name", "save_mine_ok",
        "sync_mine_del_without_button", "sync_mine_del_selected",
        "del_mine_not_custom", "del_mine_missing", "del_mine_cancel",
        "del_mine_ok", "apply_missing_user_scene", "apply_combo_with_dead_step",
        # 组合编辑器边界
        "combo_editor_reentry_new", "combo_editor_switch_to_edit",
        "combo_editor_notes", "combo_save_rejects", "combo_save_bad_numbers",
        "combo_save_placeholder_and_dirty", "combo_save_then_reset",
        "combo_reset_to_new_defensive", "combo_entry_points_ignore_plain_scene",
        "combo_delete_from_main", "combo_delete_missing",
        "combo_delete_with_share_open", "combo_editor_close",
        # 局域网 / 刷新兜底 / 启动路径
        "toggle_lan_on", "toggle_lan_on_failed", "toggle_lan_cancel",
        "run_reports_error", "refresh_closing_returns",
        "refresh_tab_follows_user_scene", "refresh_notes_follows_scene",
        "refresh_inbox_broken", "refresh_scope_tip_broken",
        "refresh_presets_broken", "refresh_combos_broken",
        "refresh_picks_up_new_scene", "pick_ports_all_free",
        "pick_ports_ctrl_taken_by_us", "pick_ports_both_shifted",
        "pick_ports_excludes_other_port",
        "announce_writes_ready_file", "headless_ready_reports",
        "headless_ready_times_out", "headless_ready_waits_for_engine",
        "main_reports_already_running",
        # 各处兜底分支
        "announce_survives_io_failure", "tone_none_keeps_color",
        "build_stats_is_noop", "switch_tab_edges", "left_resize_errors",
        "left_wheel_unmapped_error", "left_ensure_visible_edges",
        "shortcut_window_geometry_error", "fold_card_variants",
        "focus_mine_name_edges", "sync_combo_bar_without_bar",
        "sync_run_btn_without_button", "run_survives_dialog_failure",
        "refresh_header_defensive", "refresh_notes_error",
        "combo_edit_from_main", "combo_editor_reopen_same_combo_keeps_form",
        "combo_editor_reset_failure_still_raises_window",
        "combo_editor_geometry_errors", "combo_editor_with_nested_steps",
        "combo_row_without_scenes", "combo_del_row_edges",
        "combo_delete_in_editor_without_target",
        "combo_editor_close_notes_error",
        "update_check_and_pump", "version_click_opens_page",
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
