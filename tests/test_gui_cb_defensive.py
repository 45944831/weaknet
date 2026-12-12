# -*- coding: utf-8 -*-
"""兜底分支：控件被销毁、Tk 抛错、存档损坏时不能连带把窗口弄崩。

从 `test_gui_callbacks.py` 拆出（原「各处兜底分支」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- 各处兜底分支

def test_announce_survives_io_failure(cb):
    """--windowed 没有控制台，写文件又可能失败：两条通道都不能把启动带崩。"""
    st = _step(cb, "announce_survives_io_failure")
    assert st["print_ok"] is True and st["file_ok"] is True


def test_tone_none_means_leave_the_colour_alone(cb):
    st = _step(cb, "tone_none_keeps_color")
    assert st["none"] is None, "tone 为 None 时不该下发颜色"
    assert st["accent"], st["accent"]


def test_switch_tab_edges(cb):
    st = _step(cb, "switch_tab_edges")
    assert st["no_pages"] is True, "标签页还没建出来时就崩了"
    assert st["tab"] == "scene"
    assert st["last"] == "wifi", "手动切页后没记住这一页，下一轮刷新会被拉回去"


def test_left_resize_errors(cb):
    st = _step(cb, "left_resize_errors")
    assert st["inner"] is True and st["canvas"] is True


def test_left_wheel_unmapped_error(cb):
    assert _step(cb, "left_wheel_unmapped_error")["ok"] is True


def test_left_ensure_visible_edges(cb):
    st = _step(cb, "left_ensure_visible_edges")
    assert st["fits"] is True, "内容装得下时还在动视图"
    assert st["broken"] is True, "画布出错时把调用方带崩了"


def test_shortcut_window_geometry_error(cb):
    assert _step(cb, "shortcut_window_geometry_error")["ok"] is True


def test_fold_card_can_start_expanded(cb):
    """默认展开的卡片 + on_toggle 抛异常：折叠条都不能失灵。"""
    st = _step(cb, "fold_card_variants")
    assert st["expanded"] is True, "collapsed=False 的卡片建出来却是收起的"
    assert st["collapsed"] is True, "on_toggle 抛异常后收不起来"
    assert st["reexpanded"] is True, "收起后再展开失灵"


def test_focus_mine_name_edges(cb):
    st = _step(cb, "focus_mine_name_edges")
    assert st["missing"] is True, "输入框还没建出来时就崩了"
    assert st["broken"] is True, "滚不动时把异常抛出去了"


def test_sync_combo_bar_without_bar(cb):
    assert _step(cb, "sync_combo_bar_without_bar")["ok"] is True


def test_sync_run_btn_without_button(cb):
    assert _step(cb, "sync_run_btn_without_button")["ok"] is True


def test_run_survives_dialog_failure(cb):
    """连弹窗都弹不出来时，_run 也不能再抛一次 —— 那会让 Tk 回调栈跟着断。"""
    assert _step(cb, "run_survives_dialog_failure")["ok"] is True


def test_refresh_header_defensive(cb):
    st = _step(cb, "refresh_header_defensive")
    assert st["ok"] is True, "读不到接管状态就把顶栏刷崩了"
    assert st["text"], st["text"]


def test_refresh_notes_error(cb):
    assert _step(cb, "refresh_notes_error")["ok"] is True


def test_combo_edit_from_main_opens_that_combo(cb):
    st = _step(cb, "combo_edit_from_main")
    assert st["opened"] is True, "点「编辑」没打开编辑器"
    assert st["editing"] is True
    assert st["title"] == "编辑弱网组合", st["title"]


def test_combo_editor_reopen_same_combo_keeps_form(cb):
    """同一支组合再点一次「编辑」：只提前台，不能把已经改了一半的内容清掉。"""
    st = _step(cb, "combo_editor_reopen_same_combo_keeps_form")
    assert st["same"] is True, "又建了一个编辑器窗口"
    assert st["name"] == "改了一半", "重开同一支把表单清空了"


def test_combo_editor_reset_failure_still_raises_window(cb):
    assert _step(cb, "combo_editor_reset_failure_still_raises_window")["ok"] is True


def test_combo_editor_geometry_errors(cb):
    assert _step(cb, "combo_editor_geometry_errors")["ok"] is True


def test_combo_editor_drops_nested_steps_with_a_notice(cb):
    """旧存档带着嵌套段：打开时要告诉用户去掉了第几段，而不是静默少一段。"""
    st = _step(cb, "combo_editor_with_nested_steps")
    assert st["rows"] == 1, st["rows"]
    assert [d[0] for d in st["dialogs"]] == ["info"], st["dialogs"]
    assert "不能嵌套" in _texts(st), _texts(st)


def test_combo_row_without_scenes_shows_a_hint(cb):
    st = _step(cb, "combo_row_without_scenes")
    assert st["cb"] is None, "没有可选场景却建了个下拉框"
    assert st["texts"] == ["（暂无可用场景）"], st["texts"]


def test_combo_del_row_edges(cb):
    st = _step(cb, "combo_del_row_edges")
    assert st["gone"] is True, "行已经销毁，删的时候却抛了"
    assert st["rows"] == 1, st["rows"]


def test_combo_delete_in_editor_without_target(cb):
    st = _step(cb, "combo_delete_in_editor_without_target")
    assert st["win"] is True, "新建模式下点删除把编辑器关掉了"


def test_combo_editor_close_notes_error(cb):
    assert _step(cb, "combo_editor_close_notes_error")["ok"] is True


def test_update_check_lands_on_the_version_label(cb):
    """查一次 → 队列 → 主线程落到标签：断了任何一环，用户都永远看不到新版本提示。"""
    st = _step(cb, "update_check_and_pump")
    assert st["state"] and st["state"]["has_new"] is True, st["state"]
    assert "9.9.9" in st["label"], "标签没换成新版本号：%r" % (st["label"],)
    assert st["done"] is True
    assert st["fg"], st["fg"]


def test_version_click_opens_the_right_page(cb):
    """有新版本跳那一版，没有就跳最新发布页；浏览器起不来要把链接摆出来。"""
    st = _step(cb, "version_click_opens_page")
    # 发布页写死字面量：仓库地址换了是「用户点了跳 404」的严重问题，
    # 不该跟着常量一起变绿。
    assert st["opened"] == [
        "https://example.invalid/new",
        "https://github.com/45944831/weaknet/releases/latest"], st["opened"]
    assert [d[0] for d in st["dialogs"]] == ["info"], st["dialogs"]
    assert "releases/latest" in _texts(st), _texts(st)
