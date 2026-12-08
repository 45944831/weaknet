# -*- coding: utf-8 -*-
"""GUI 回调断言的负对照：把观察结果逐项改坏，要求每一条都被断言抓住。

为什么需要它
------------
`test_gui_callbacks.py` 里的断言全是「某个字段等于某个值」。这种写法最容易在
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

import test_gui_callbacks as T  # noqa: E402


def _step(d, name):
    return d["steps"][name]


# 每条：(说明, 变异函数, 期望抓住它的用例名)
MUTATIONS = [
    ("未开启限速却改动了生效参数",
     lambda d: _step(d, "apply_builtin").__setitem__("profile", "4G LTE"),
     "test_applying_preset_while_stopped_only_records_selection"),
    ("没记下「未生效」这件事",
     lambda d: _step(d, "apply_builtin").__setitem__("events", []),
     "test_applying_preset_while_stopped_only_records_selection"),
    ("组合不存在却留下选中态",
     lambda d: _step(d, "apply_missing_combo").__setitem__("combo_id", "ghost"),
     "test_applying_missing_combo_reports_and_selects_nothing"),
    ("组合不存在却不告诉用户",
     lambda d: _step(d, "apply_missing_combo").__setitem__("dialogs", []),
     "test_applying_missing_combo_reports_and_selects_nothing"),
    ("选中了一支播不了的组合",
     lambda d: _step(d, "apply_dead_combo").__setitem__("combo_id", "dead"),
     "test_applying_combo_with_all_scenes_deleted_refuses"),
    ("可播组合没被记下",
     lambda d: _step(d, "apply_good_combo").__setitem__("combo_id", None),
     "test_applying_playable_combo_records_it"),

    ("新建编辑器没预置一段",
     lambda d: _step(d, "editor_new").__setitem__("rows", 0),
     "test_new_editor_starts_empty_with_one_row"),
    ("新建模式出现删除入口",
     lambda d: _step(d, "editor_new").__setitem__("del_btn_visible", True),
     "test_new_editor_starts_empty_with_one_row"),
    ("没名字也存进去了",
     lambda d: _step(d, "save_no_name").__setitem__("combos", 8),
     "test_saving_without_name_is_rejected"),
    ("没填时间也存进去了",
     lambda d: _step(d, "save_no_time").__setitem__("combos", 8),
     "test_saving_without_time_is_rejected_and_names_the_row"),
    ("拦截时不说清是第几段",
     lambda d: _step(d, "save_no_time")["dialogs"].__setitem__(
         0, ["info", "弱网组合", "时间不能为空。"]),
     "test_saving_without_time_is_rejected_and_names_the_row"),
    ("存完标题还写着「编辑」",
     lambda d: _step(d, "save_ok").__setitem__("title", "编辑弱网组合"),
     "test_saving_valid_combo_persists_and_resets_editor"),
    ("存完没清空名字",
     lambda d: _step(d, "save_ok").__setitem__("editor_reset_name", "通勤"),
     "test_saving_valid_combo_persists_and_resets_editor"),
    ("存了却没进存档",
     lambda d: _step(d, "save_ok").__setitem__("names", []),
     "test_saving_valid_combo_persists_and_resets_editor"),

    ("段数超过上限",
     lambda d: _step(d, "add_rows_to_cap").__setitem__("rows", 6),
     "test_add_row_stops_at_limit_and_says_so"),
    ("到上限按钮还能点",
     lambda d: _step(d, "add_rows_to_cap").__setitem__("add_state", "normal"),
     "test_add_row_stops_at_limit_and_says_so"),
    ("删了一行按钮没解禁",
     lambda d: _step(d, "del_row").__setitem__("add_state", "disabled"),
     "test_deleting_a_row_re_enables_add_button"),

    ("编辑已有组合不给删除入口",
     lambda d: _step(d, "editor_existing").__setitem__("del_btn_visible", False),
     "test_editing_existing_combo_prefills_and_offers_delete"),
    ("编辑时名字没带出来",
     lambda d: _step(d, "editor_existing").__setitem__("name", ""),
     "test_editing_existing_combo_prefills_and_offers_delete"),
    ("删完还在列表里",
     lambda d: _step(d, "delete_in_editor")["names"].append("三连"),
     "test_delete_from_editor_removes_combo_and_closes"),
    ("删完没关窗",
     lambda d: _step(d, "delete_in_editor").__setitem__("win", False),
     "test_delete_from_editor_removes_combo_and_closes"),
    ("删除不问一句",
     lambda d: _step(d, "delete_in_editor").__setitem__("dialogs", []),
     "test_delete_from_editor_removes_combo_and_closes"),

    ("快捷键窗叠了两个",
     lambda d: _step(d, "shortcuts_twice").__setitem__("same_window", False),
     "test_shortcuts_window_is_reused_not_duplicated"),
    ("参数说明再点收不起来",
     lambda d: _step(d, "param_note_toggle").__setitem__("closed_by_second_click", False),
     "test_param_note_toggles_on_same_key"),
    ("换参数时叠了第二个窗",
     lambda d: _step(d, "param_note_switch").__setitem__("replaced", False),
     "test_param_note_switches_to_new_key_without_stacking"),
    ("未知参数把已有窗弄没了",
     lambda d: _step(d, "param_note_unknown_key").__setitem__("unchanged", False),
     "test_param_note_ignores_unknown_key"),
    ("组合说明窗是空的",
     lambda d: _step(d, "combo_notes").__setitem__("children", 0),
     "test_combo_notes_window_opens"),

    ("探针少跑了一步",
     lambda d: d["steps"].pop("combo_notes"),
     "test_probe_ran_every_step"),
    ("某一步抛了异常却被吞掉",
     lambda d: _step(d, "save_ok").__setitem__("crashed", "RuntimeError: boom"),
     "test_no_step_crashed"),
]


MUTATIONS += [
    # ---- 环境共享面板
    ("共享面板少建了一个列表",
     lambda d: _step(d, "share_open").__setitem__("lists", ["share_peers"]),
     "test_share_panel_opens_and_is_reused"),
    ("连点两次叠了两个共享窗",
     lambda d: _step(d, "share_reopen").__setitem__("same_window", False),
     "test_share_panel_opens_and_is_reused"),
    ("过期设备没被过滤",
     lambda d: _step(d, "share_peers").__setitem__("count", 2),
     "test_share_peer_list_drops_stale_devices"),
    ("过期设备仍显示在列表里",
     lambda d: _step(d, "share_peers")["names"].append(
         "早就关机的机器   127.0.0.1  - · 99s前"),
     "test_share_peer_list_drops_stale_devices"),
    ("改的名字没生效",
     lambda d: _step(d, "share_name").__setitem__("user_name", "我的电脑"),
     "test_share_name_is_saved"),
    ("3 位 PIN 也放过了",
     lambda d: _step(d, "share_pin").__setitem__("bad_tip", "PIN 已保存：12"),
     "test_share_pin_rejects_short_and_accepts_four_digits"),
    ("PIN 没回填生效值",
     lambda d: _step(d, "share_pin").__setitem__("pin", "12"),
     "test_share_pin_rejects_short_and_accepts_four_digits"),
    ("允许旧版却不说明后果",
     lambda d: _step(d, "share_legacy").__setitem__("on_tip", "已允许旧版设备推送"),
     "test_share_legacy_toggle_explains_consequence"),
    ("关掉旧版后引擎状态没关",
     lambda d: _step(d, "share_legacy").__setitem__("allow", True),
     "test_share_legacy_toggle_explains_consequence"),
    ("选中了设备和内容按钮仍置灰",
     lambda d: _step(d, "share_sync_buttons").__setitem__("with_selection", "disabled"),
     "test_share_push_button_disabled_until_peer_and_content_selected"),
    ("推送失败却报成功",
     lambda d: _step(d, "share_push_unreachable").__setitem__(
         "tip", "已推送给「书房的台式机」：地铁刷视频卡顿"),
     "test_share_push_failure_is_reported_and_button_restored"),
    ("推送失败后按钮卡在推送中",
     lambda d: _step(d, "share_push_unreachable").__setitem__("btn_text", "推送中…"),
     "test_share_push_failure_is_reported_and_button_restored"),
    ("保留本地却改了本地参数",
     lambda d: _step(d, "share_inbox_keep").__setitem__("local_down", 777),
     "test_share_inbox_keep_discards_pushed_copy"),
    ("处理后条目没移出收件箱",
     lambda d: _step(d, "share_inbox_keep").__setitem__("inbox_after", 1),
     "test_share_inbox_keep_discards_pushed_copy"),
    ("覆盖了却没生效",
     lambda d: _step(d, "share_inbox_overwrite").__setitem__("local_down", 100),
     "test_share_inbox_overwrite_replaces_local"),
    ("另存把本地也改掉了",
     lambda d: _step(d, "share_inbox_rename").__setitem__("local_down", 777),
     "test_share_inbox_rename_creates_new_and_keeps_local"),
    ("另存没建出新场景",
     lambda d: _step(d, "share_inbox_rename").__setitem__("names", []),
     "test_share_inbox_rename_creates_new_and_keeps_local"),
    ("没选中也动了收件箱",
     lambda d: _step(d, "share_inbox_nothing_selected").__setitem__("unchanged", False),
     "test_share_inbox_actions_do_nothing_without_selection"),
    ("关窗没清状态",
     lambda d: _step(d, "share_close").__setitem__("win", False),
     "test_share_close_returns_and_clears_state"),
    ("推送成功却报成失败",
     lambda d: _step(d, "share_push_ok").__setitem__("tip", "推送失败：未知错误"),
     "test_share_push_success_names_peer_and_every_content_kind"),
    ("成功提示里没把组合和场景分开",
     lambda d: _step(d, "share_push_ok").__setitem__(
         "tip", "已推送给「书房的台式机」：地铁刷视频卡顿、通勤路上"),
     "test_share_push_success_names_peer_and_every_content_kind"),
    ("对方有同名内容却没提要等确认",
     lambda d: _step(d, "share_push_ok").__setitem__(
         "tip", "已推送给「书房的台式机」：地铁刷视频卡顿、🔀 通勤路上"),
     "test_share_push_success_names_peer_and_every_content_kind"),
    ("对方收不下的那部分没列出来",
     lambda d: _step(d, "share_push_ok").__setitem__(
         "tip", "已推送给「书房的台式机」：地铁刷视频卡顿、🔀 通勤路上（对方有同名内容，等他确认）"),
     "test_share_push_success_names_peer_and_every_content_kind"),
    ("推送成功后按钮没复位",
     lambda d: _step(d, "share_push_ok").__setitem__("btn_text", "推送中…"),
     "test_share_push_success_names_peer_and_every_content_kind"),
    ("点换新 PIN 却没换",
     lambda d: _step(d, "share_pin_refresh").__setitem__("changed", False),
     "test_share_pin_refresh_changes_it_and_shows_the_new_one"),
    ("输入框里留着旧 PIN",
     lambda d: _step(d, "share_pin_refresh").__setitem__("field", "0000"),
     "test_share_pin_refresh_changes_it_and_shows_the_new_one"),
]


MUTATIONS += [
    # ---- USB 手机弱网。这些变异都对应「用户真的会被坑」的那种退化：
    # 失败被当成成功、手机还原不了却显示已还原、两台手机分不清。
    ("没 adb 只报个含糊的状态",
     lambda d: _step(d, "usb_refresh_no_adb").__setitem__(
         "state", "adb 不可用，请重试。"),
     "test_usb_without_adb_says_where_to_get_it"),
    ("找不到 adb 时不告诉用户去哪找",
     lambda d: _step(d, "usb_refresh_no_adb")["dialogs"][0].__setitem__(
         2, "找不到 adb.exe。"),
     "test_usb_without_adb_says_where_to_get_it"),
    ("状态栏把 adb 的原话吞了",
     lambda d: _step(d, "usb_refresh_error").__setitem__(
         "state", "读取设备失败：未知错误"),
     "test_usb_refresh_failure_shows_adb_reason_verbatim"),
    ("选了个不存在的 adb 也换掉了",
     lambda d: _step(d, "usb_pick_adb_missing").__setitem__("adb", "C:/nope/adb.exe"),
     "test_usb_pick_adb_rejects_missing_file_and_keeps_old_one"),
    ("选完 adb 没落盘",
     lambda d: _step(d, "usb_pick_adb_ok").__setitem__("saved", None),
     "test_usb_pick_adb_saves_choice_and_labels_it"),
    ("两台同型号手机分不清",
     lambda d: _step(d, "usb_devices_one").__setitem__("values", ["AAA", "BBB"]),
     "test_usb_device_list_shows_model_and_picks_first"),
    ("刷新把用户已选的设备弹回第一台",
     lambda d: (_step(d, "usb_devices_keep_selection").__setitem__("serial", "AAA"),
                _step(d, "usb_devices_keep_selection").__setitem__("index", 0)),
     "test_usb_refresh_keeps_what_user_already_selected"),
    ("未授权设备不点名",
     lambda d: _step(d, "usb_devices_blocked").__setitem__(
         "state", "有 1 台设备不可用"),
     "test_usb_unauthorized_device_is_named_with_the_fix"),
    ("没有可用设备却留着选中态",
     lambda d: _step(d, "usb_devices_blocked").__setitem__("serial", "B2"),
     "test_usb_unauthorized_device_is_named_with_the_fix"),
    ("未授权时不告诉用户去手机上允许调试",
     lambda d: _step(d, "usb_devices_blocked")["dialogs"][0].__setitem__(
         2, "检测到一台设备不可用。"),
     "test_usb_unauthorized_device_is_named_with_the_fix"),
    ("空列表不告诉用户查什么",
     lambda d: _step(d, "usb_devices_empty")["dialogs"][0].__setitem__(
         2, "adb 没列出可用设备。"),
     "test_usb_empty_list_tells_user_what_to_check"),
    ("静默刷新也弹框",
     lambda d: _step(d, "usb_devices_quiet_no_dialog").__setitem__(
         "dialogs", [["info", "没有可用设备", "adb 没列出可用设备。"]]),
     "test_usb_quiet_refresh_never_pops_dialog"),
    ("下拉框选的不是真正要连的那台",
     lambda d: _step(d, "usb_pick_event").__setitem__("serial", "AAA"),
     "test_usb_combo_selection_decides_which_phone_gets_taken_over"),
    ("记下的端口是手机侧看到的那个",
     lambda d: _step(d, "usb_connect_ok").__setitem__("port", 18888),
     "test_usb_connect_success_records_serial_and_local_port"),
    ("接管成功却没置位",
     lambda d: _step(d, "usb_connect_ok").__setitem__("on", False),
     "test_usb_connect_success_records_serial_and_local_port"),
    ("接管后按钮还写着「连接手机」",
     lambda d: _step(d, "usb_connect_ok").__setitem__("btn", "连接手机"),
     "test_usb_connect_success_records_serial_and_local_port"),
    ("没开限速却说成已生效",
     lambda d: _step(d, "usb_connect_ok_but_not_limiting").__setitem__(
         "state", "已接管 AAA → 127.0.0.1:18888"),
     "test_usb_connect_without_limiting_says_it_is_plain_proxy"),
    ("写不进设置却报成功",
     lambda d: _step(d, "usb_connect_rejected").__setitem__("on", True),
     "test_usb_settings_rejection_explains_the_rom_limit"),
    ("ROM 拒绝后不给替代途径",
     lambda d: _step(d, "usb_connect_rejected")["dialogs"][0].__setitem__(
         2, "写入失败：\n\n写入全局代理被拒绝：SecurityException\n\n"
            "这是 Android 的 ROM 限制（需要 WRITE_SECURE_SETTINGS 权限）。"),
     "test_usb_settings_rejection_explains_the_rom_limit"),
    ("所有失败都叫「连接手机失败」",
     lambda d: _step(d, "usb_connect_reverse")["dialogs"][0].__setitem__(
         1, "连接手机失败"),
     "test_usb_connect_failure_is_titled_by_stage"),
    ("失败后状态栏写成已连接",
     lambda d: _step(d, "usb_connect_preflight").__setitem__(
         "state", "已连接 AAA"),
     "test_usb_connect_failure_is_titled_by_stage"),
    ("上一台没还原也继续接管新机",
     lambda d: _step(d, "usb_connect_prev_cleanup").__setitem__("on", True),
     "test_usb_previous_phone_must_be_restored_before_taking_over_new_one"),
    ("不说清是哪一台没还原",
     lambda d: _step(d, "usb_connect_prev_cleanup")["dialogs"][0].__setitem__(
         2, "上一台手机没能还原：还原被拒"),
     "test_usb_previous_phone_must_be_restored_before_taking_over_new_one"),
    ("回读不了就当成失败、拦住新连接",
     lambda d: _step(d, "usb_connect_prev_pending").__setitem__("on", False),
     "test_usb_previous_phone_pending_does_not_block_new_connection"),
    ("没选设备却直接去连",
     lambda d: _step(d, "usb_connect_no_device").__setitem__("state", ""),
     "test_usb_connect_without_device_points_at_refresh"),
    ("断开后按钮没复位",
     lambda d: _step(d, "usb_disconnect_restored").__setitem__("btn", "重新连接"),
     "test_usb_disconnect_restored_resets_the_button"),
    ("回读不了却报成已恢复",
     lambda d: _step(d, "usb_disconnect_pending").__setitem__(
         "state", "已断开，手机恢复直连"),
     "test_usb_disconnect_pending_says_reconnect_and_disconnect_again"),
    ("还原失败却把接管状态清了",
     lambda d: _step(d, "usb_disconnect_failed").__setitem__("on", False),
     "test_usb_disconnect_failure_keeps_takeover_flag_and_manual_steps"),
    ("还原失败不给能直接粘的命令",
     lambda d: _step(d, "usb_disconnect_failed")["dialogs"][0].__setitem__(
         2, "没能自动清除手机上的代理：\n\n代理字段仍残留\n\n请手动处理。"),
     "test_usb_disconnect_failure_keeps_takeover_flag_and_manual_steps"),
    ("adb 没了却说已经还原",
     lambda d: _step(d, "usb_disconnect_no_adb").__setitem__(
         "state", "已断开，手机恢复直连"),
     "test_usb_disconnect_without_adb_tells_user_to_fix_it_by_hand"),
    ("退出时没还原手机",
     lambda d: _step(d, "usb_restore_on_close").__setitem__("on", True),
     "test_usb_close_restores_phone_before_exit"),
    ("没接管过也去还原、改动了状态",
     lambda d: _step(d, "usb_restore_on_close_no_device").__setitem__("unchanged", False),
     "test_usb_close_without_takeover_does_nothing"),
    ("后台跑完没解锁按钮",
     lambda d: _step(d, "usb_run_real_thread").__setitem__("busy_after", True),
     "test_usb_background_job_releases_busy_state"),
    ("后台异常被悄悄吞掉",
     lambda d: _step(d, "usb_run_wraps_exception").__setitem__("stage", None),
     "test_usb_background_exception_becomes_readable_failure"),
    ("忙时按钮还能点",
     lambda d: _step(d, "usb_run_busy_is_ignored").__setitem__("busy_state", "normal"),
     "test_usb_buttons_lock_while_busy_and_restore_after"),
    ("忙时又起了第二个后台任务",
     lambda d: _step(d, "usb_run_busy_is_ignored").__setitem__("still_busy", False),
     "test_usb_buttons_lock_while_busy_and_restore_after"),
    ("上次的残留接管没提示",
     lambda d: _step(d, "usb_stale_hint").__setitem__("hot_hint", False),
     "test_usb_stale_takeover_is_surfaced_and_preselected"),
    ("唯一一台在线残留没被自动选中",
     lambda d: _step(d, "usb_stale_hint").__setitem__("auto_selected", "OTHER"),
     "test_usb_stale_takeover_is_surfaced_and_preselected"),
    ("离线残留没提示插回后清理",
     lambda d: _step(d, "usb_stale_hint").__setitem__("cold_hint", False),
     "test_usb_stale_takeover_is_surfaced_and_preselected"),
    ("意外的 adb 返回值被当成成功",
     lambda d: _step(d, "usb_run_non_dict_result").__setitem__("ok", True),
     "test_usb_non_dict_result_is_reported_as_failure"),
]


MUTATIONS += [
    # ---- 接管范围：勾错/保存错都不会崩，但会把程序静默排除在测试之外
    ("默认不是全部接管",
     lambda d: _step(d, "scope_initial").__setitem__("mode", "only"),
     "test_scope_defaults_to_all_and_highlights_the_active_entry"),
    ("生效中的入口没有实心标记",
     lambda d: _step(d, "scope_initial").__setitem__("all_btn", "接管一切"),
     "test_scope_defaults_to_all_and_highlights_the_active_entry"),
    ("重复点「接管一切」也写日志",
     lambda d: _step(d, "scope_all_noop").__setitem__(
         "events", ["接管范围：全部程序"]),
     "test_scope_all_does_not_log_when_already_all"),
    ("窗口没列出候选程序",
     lambda d: _step(d, "scope_open").__setitem__("view", ["alpha.exe"]),
     "test_scope_window_lists_candidates_and_starts_clean"),
    ("打开窗口没回填引擎当前模式",
     lambda d: _step(d, "scope_open").__setitem__("mode", "only"),
     "test_scope_window_lists_candidates_and_starts_clean"),
    ("刚打开就被判成有未保存改动",
     lambda d: _step(d, "scope_open").__setitem__("dirty", True),
     "test_scope_window_lists_candidates_and_starts_clean"),
    ("连点两次叠了两个范围窗",
     lambda d: _step(d, "scope_open_again").__setitem__("same", False),
     "test_scope_window_is_reused_not_duplicated"),
    ("范围窗被建了两遍",
     lambda d: _step(d, "scope_open_again").__setitem__(
         "after", _step(d, "scope_open_again")["before"] + 1),
     "test_scope_window_is_reused_not_duplicated"),
    ("勾了却没标「未保存」",
     lambda d: _step(d, "scope_select").__setitem__("count", "已选 1 项"),
     "test_scope_selecting_marks_unsaved"),
    ("搜索把已勾上的项弄丢了",
     lambda d: _step(d, "scope_search").__setitem__("kept", []),
     "test_scope_search_filters_view_but_keeps_hidden_selection"),
    ("「全选」把筛选外的也选上了",
     lambda d: _step(d, "scope_all_filtered").__setitem__(
         "sel", ["alpha.exe", "beta.exe", "gamma.exe"]),
     "test_scope_select_all_only_touches_filtered_items"),
    ("「清空」把筛选外的也清了",
     lambda d: _step(d, "scope_clear_filtered").__setitem__("sel", []),
     "test_scope_select_all_only_touches_filtered_items"),
    ("有未保存改动却不问就关",
     lambda d: _step(d, "scope_close_dirty_keep").__setitem__("returned", True),
     "test_scope_close_with_unsaved_changes_asks_first"),
    ("确认框没说清会丢什么",
     lambda d: _step(d, "scope_close_dirty_keep")["dialogs"][0].__setitem__(
         2, "确定返回吗？"),
     "test_scope_close_with_unsaved_changes_asks_first"),
    ("关窗后模式没回滚",
     lambda d: _step(d, "scope_close_dirty_discard").__setitem__("mode", "only"),
     "test_scope_close_discards_unsaved_changes"),
    ("没有任何改动也弹确认框",
     lambda d: _step(d, "scope_close_clean").__setitem__(
         "dialogs", [["askyesno", "放弃改动？", "勾选还没保存，返回将丢弃这些改动。"]]),
     "test_scope_close_without_changes_does_not_ask"),
    ("窗口没开却报「关掉了」",
     lambda d: _step(d, "scope_close_when_closed").__setitem__("returned", True),
     "test_scope_close_when_not_open_returns_false"),
    ("保存后窗口没关",
     lambda d: _step(d, "scope_apply_only").__setitem__("win", False),
     "test_scope_apply_only_saves_and_relabels"),
    ("保存后主界面摘要没变",
     lambda d: _step(d, "scope_apply_only").__setitem__("lab", "全部程序"),
     "test_scope_apply_only_saves_and_relabels"),
    ("保存后入口高亮没换",
     lambda d: _step(d, "scope_apply_only").__setitem__("open_btn", "接管范围…"),
     "test_scope_apply_only_saves_and_relabels"),
    ("打开窗口没带上引擎已有名单",
     lambda d: _step(d, "scope_apply_exclude").__setitem__("list", ["gamma.exe"]),
     "test_scope_apply_exclude_prefills_from_engine"),
    ("空名单不说明「等于不接管任何程序」",
     lambda d: _step(d, "scope_apply_empty_only").__setitem__(
         "lab", "仅接管 0 个程序"),
     "test_scope_apply_empty_only_explains_it_blocks_everything"),
    ("回到「全部接管」后名单还留着",
     lambda d: _step(d, "scope_all_from_only").__setitem__("list", ["alpha.exe"]),
     "test_scope_back_to_all_resets_list_and_highlight"),
    ("窗口开着时没重画列表",
     lambda d: _step(d, "scope_all_with_win_open").__setitem__("sel", ["alpha.exe"]),
     "test_scope_all_redraws_the_open_window"),
    ("刷新列表捞不到新程序",
     lambda d: _step(d, "scope_reload_with_win").__setitem__(
         "view", ["alpha.exe", "beta.exe", "gamma.exe"]),
     "test_scope_reload_picks_up_newly_seen_processes"),
]


MUTATIONS += [
    # ---- 自定义参数：填错当成 0 会把用户配好的限速悄悄改成「直连」
    ("填错的值被当成 0 直接用了",
     lambda d: _step(d, "custom_field_bad_keeps_old_value").__setitem__("kept", 999),
     "test_custom_field_error_keeps_previous_value_and_names_the_field"),
    ("填错了却不说是哪一项",
     lambda d: _step(d, "custom_field_bad_keeps_old_value").__setitem__(
         "bad", ["某个参数"]),
     "test_custom_field_error_keeps_previous_value_and_names_the_field"),
    ("输入框没回填成实际生效值",
     lambda d: _step(d, "custom_field_bad_keeps_old_value").__setitem__("field", "abc"),
     "test_custom_field_error_keeps_previous_value_and_names_the_field"),
    ("填错了没有任何行内提示",
     lambda d: _step(d, "custom_field_bad_keeps_old_value").__setitem__(
         "err_visible", False),
     "test_custom_field_error_keeps_previous_value_and_names_the_field"),
    ("改对之后错误提示还挂着",
     lambda d: _step(d, "custom_field_fixed_hides_error").__setitem__(
         "err_visible", True),
     "test_custom_field_error_disappears_after_fixing"),
    ("九项全 0 却没改成「直连」",
     lambda d: _step(d, "custom_apply_zero_means_direct").__setitem__("name", "自定义"),
     "test_custom_all_zero_is_named_direct_connection"),
    ("未开启限速却改了生效参数",
     lambda d: _step(d, "custom_apply_values").__setitem__("down", 1234),
     "test_custom_apply_does_not_touch_live_params_while_stopped"),

    # ---- 导出报告：脱敏与「只记文件名」是隐私约束
    ("点了取消却还是写出了文件",
     lambda d: _step(d, "export_cancelled").__setitem__("written", True),
     "test_export_cancelled_writes_nothing"),
    ("取消之后还弹了保存对话框",
     lambda d: _step(d, "export_cancelled").__setitem__("save_asked", 1),
     "test_export_cancelled_writes_nothing"),
    ("报告没落盘",
     lambda d: _step(d, "export_redacted").__setitem__("written", False),
     "test_export_saves_report_and_logs_only_the_filename"),
    ("导出的是空文件",
     lambda d: _step(d, "export_redacted").__setitem__("size", 12),
     "test_export_saves_report_and_logs_only_the_filename"),
    ("事件里带了完整路径（含用户名）",
     lambda d: (_step(d, "export_redacted").__setitem__(
         "event", ["已导出测试报告：C:/Users/someone/report.md"]),
         _step(d, "export_redacted").__setitem__("full_path_in_event", True)),
     "test_export_saves_report_and_logs_only_the_filename"),
    ("写盘失败却一声不响",
     lambda d: _step(d, "export_write_fails").__setitem__("dialogs", []),
     "test_export_write_failure_is_reported"),
    ("保存后没打开文件",
     lambda d: _step(d, "export_opens_after_save").__setitem__("opened", []),
     "test_export_offers_to_open_the_saved_file"),

    # ---- 系统代理 / 局域网
    ("非 Windows 上不解释为什么不能接管",
     lambda d: _step(d, "sysproxy_unsupported_platform").__setitem__("dialogs", []),
     "test_sysproxy_on_unsupported_platform_explains"),
    ("点「接管」没开起来",
     lambda d: _step(d, "sysproxy_on_then_off").__setitem__("on", False),
     "test_sysproxy_toggle_takes_over_and_releases"),
    ("点「解除」没关掉",
     lambda d: _step(d, "sysproxy_on_then_off").__setitem__("off", True),
     "test_sysproxy_toggle_takes_over_and_releases"),
    ("改系统代理失败却不给原因",
     lambda d: _step(d, "sysproxy_failure_explained")["dialogs"][0].__setitem__(
         2, "修改系统代理失败。"),
     "test_sysproxy_failure_gives_actionable_causes"),
    ("局域网不确认就直接开放",
     lambda d: _step(d, "lan_declined").__setitem__("host", "0.0.0.0"),
     "test_lan_requires_confirmation_before_opening_to_the_lan"),
    ("确认框没说清风险",
     lambda d: _step(d, "lan_declined")["dialogs"][0].__setitem__(
         2, "是否开启局域网访问？"),
     "test_lan_requires_confirmation_before_opening_to_the_lan"),
    ("切回本机没写日志",
     lambda d: _step(d, "lan_back_to_local").__setitem__("events", []),
     "test_lan_switch_back_to_local_is_logged"),
    ("切失败却写了成功日志",
     lambda d: _step(d, "lan_switch_failed").__setitem__(
         "events", ["代理监听切换为 127.0.0.1（仅本机）"]),
     "test_lan_switch_failure_does_not_claim_success"),

    # ---- 限速总开关
    ("开启后按钮没变",
     lambda d: _step(d, "run_toggle")["on"].__setitem__("btn", "▶ 开启限速"),
     "test_run_toggle_updates_button_and_logs"),
    ("点了停止但引擎还开着",
     lambda d: _step(d, "run_toggle")["off"].__setitem__("limit", True),
     "test_run_toggle_updates_button_and_logs"),
    ("「全部停止」和总开关行为分叉",
     lambda d: _step(d, "stop_all")["after"].__setitem__("limit", True),
     "test_stop_all_is_the_same_as_turning_the_switch_off"),

    # ---- 关窗清理
    ("退出时没还原手机代理",
     lambda d: d["close"].__setitem__("usb_on", True),
     "test_close_restores_phone_and_releases_system_proxy"),
    ("退出时没解除自己接管的系统代理",
     lambda d: d["close"].__setitem__("sysproxy_released", False),
     "test_close_restores_phone_and_releases_system_proxy"),
    ("窗口没销毁",
     lambda d: d["close"].__setitem__("window_alive", True),
     "test_close_restores_phone_and_releases_system_proxy"),
    ("关第二次崩了",
     lambda d: d["close"].__setitem__("second_call_ok", False),
     "test_close_is_idempotent"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--json", default=str(ROOT / "_tmp" / "gui_callbacks.json"))
    a = ap.parse_args()

    src = Path(a.json)
    if not src.exists():
        print("缺少观察结果：%s\n先跑 `py -3 -m pytest tests/test_gui_callbacks.py`" % src)
        return 2
    base = json.loads(src.read_text(encoding="utf-8"))

    missed = []
    for desc, mutate, case in MUTATIONS:
        d = copy.deepcopy(base)
        mutate(d)
        fn = getattr(T, case, None)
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
