# -*- coding: utf-8 -*-
"""选场景 / 播组合，以及自己存的场景怎么增删。

从 `test_gui_callbacks.py` 拆出（原「应用场景」「自定义场景增删」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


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


# ---------------------------------------------------------------- 自定义场景增删

def test_save_mine_rejects_blank_name(cb):
    st = _step(cb, "save_mine_rejects_empty_name")
    assert st["count"] == st["before"], "名字为空却存进去了"
    assert [d[0] for d in st["dialogs"]] == ["info"], st["dialogs"]
    assert "起个名字" in _texts(st)


def test_save_mine_persists_scene_and_clears_input(cb):
    st = _step(cb, "save_mine_ok")
    assert "自动化场景" in st["names"], st["names"]
    assert st["name_cleared"] is True, "存完输入框没清空，容易连点存成两支"
    assert any("保存自定义场景" in m for m in st["events"]), st["events"]


def test_sync_mine_del_without_button_returns(cb):
    """按钮还没建出来时调用：直接返回，不能 AttributeError。"""
    assert _step(cb, "sync_mine_del_without_button")["ok"] is True


def test_sync_mine_del_shows_button_for_selected_scene(cb):
    st = _step(cb, "sync_mine_del_selected")
    assert "待删除场景" in st["btn"], st["btn"]
    assert st["packed"] is True, "选中自定义场景后删除按钮没出现"
    assert st["lab"], "提示行是空的"


def test_del_mine_ignores_builtin_scene(cb):
    st = _step(cb, "del_mine_not_custom")
    assert st["dialogs"] == [], st["dialogs"]
    assert st["events"] == [], st["events"]


def test_del_mine_refreshes_when_scene_already_gone(cb):
    st = _step(cb, "del_mine_missing")
    assert st["dialogs"] == [], "场景已不存在还在问「确定删除吗」"


def test_del_mine_cancel_keeps_scene(cb):
    st = _step(cb, "del_mine_cancel")
    assert [d[0] for d in st["dialogs"]] == ["askyesno"], st["dialogs"]
    assert st["events"] == [], "点了取消却删了"
    assert "不可撤销" in _texts(st)


def test_del_mine_removes_scene_and_falls_back_to_direct(cb):
    st = _step(cb, "del_mine_ok")
    assert st["preset_key"] == "direct", "删掉的正是当前场景，却没切回直连"
    assert st["profile"] == "直连（不限制）", st["profile"]
    assert any("删除自定义场景" in m for m in st["events"]), st["events"]
    assert any("删除后切回直连" in m for m in st["events"]), st["events"]


def test_apply_missing_user_scene_warns_and_refreshes(cb):
    st = _step(cb, "apply_missing_user_scene")
    assert [d[0] for d in st["dialogs"]] == ["error"], st["dialogs"]
    assert "已不存在" in _texts(st)


def test_combo_with_dead_step_warns_but_still_plays(cb):
    """部分段失效照播，但必须说清楚有几段会被跳过 —— 否则用户以为全程都测了。"""
    st = _step(cb, "apply_combo_with_dead_step")
    assert st["steps"] == 2 and st["playable"] == 1, st
    assert any("播放时会跳过" in m for m in st["events"]), st["events"]
