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
