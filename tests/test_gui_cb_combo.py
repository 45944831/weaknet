# -*- coding: utf-8 -*-
"""组合编辑器：新建 / 编辑 / 存盘 / 行增删，以及它的各种边界。

从 `test_gui_callbacks.py` 拆出（原「组合编辑器」「组合编辑器边界」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import MAX_STEPS, _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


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
    # 8 支出厂默认组合 + 探针预置的 2 支；被拒绝的保存不该再落一支。
    assert st["combos"] == 10, "被拒绝的保存不该落盘，实际组合数 %d" % st["combos"]


def test_saving_without_time_is_rejected_and_names_the_row(cb):
    """只说「时间不能为空」没用 —— 用户得知道是第几段。"""
    st = _step(cb, "save_no_time")
    assert "第 1 段没有填时间" in _texts(st), _texts(st)
    assert st["combos"] == 10, "被拒绝的保存不该落盘，实际组合数 %d" % st["combos"]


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


# ---------------------------------------------------------------- 组合编辑器边界

def test_combo_editor_reentry_resets_half_filled_form(cb):
    st = _step(cb, "combo_editor_reentry_new")
    assert st["same"] is True, "再点「＋ 新建组合」又建了一个窗口"
    assert st["rows_before"] == 2 and st["rows_after"] == 1, st
    assert st["name"] == "", "填了一半的名字没清掉"
    assert st["title"] == "新建弱网组合", st["title"]


def test_combo_editor_rebuilds_when_switching_combo(cb):
    st = _step(cb, "combo_editor_switch_to_edit")
    assert st["rebuilt"] is True, "换看另一支组合时没重建编辑器"
    assert st["editing"] is True
    assert st["title"] == "编辑弱网组合", st["title"]


def test_combo_editor_notes_falls_back_without_parent(cb):
    st = _step(cb, "combo_editor_notes")
    assert st["notes_open"] is True, "编辑器里的「！」没打开说明窗"
    assert st["closed"] is True
    assert st["fallback"] is True, "带 parent 打不开时没退回无 parent"


def test_save_combo_rejects_name_scene_and_empty(cb):
    st = _step(cb, "combo_save_rejects")
    assert st["no_name"] is True, "没名字却存进去了"
    assert st["no_scene"] is True, "没选场景却存进去了"
    assert st["no_steps"] is True, "一段都没排却存进去了"
    body = _texts(st)
    assert "起个名字" in body, body
    assert "还没选场景" in body, body
    assert "至少要排一段" in body, body


def test_save_combo_treats_bad_numbers_as_zero(cb):
    """填了非数字按 0 处理，但另一项还有时长就照存；两项都 0 才拦。"""
    st = _step(cb, "combo_save_bad_numbers")
    assert st["min_bad_saved"] == ["测试组合-分坏"], st["min_bad_saved"]
    assert st["sec_bad_saved"] == ["测试组合-秒坏"], st["sec_bad_saved"]
    assert st["zero_saved"] == [], "分秒都是 0 的组合被存下来了"


def test_save_combo_skips_placeholder_and_rejects_dirty_steps(cb):
    st = _step(cb, "combo_save_placeholder_and_dirty")
    assert st["placeholder_saved"] == ["测试组合-占位"], "「暂无可用场景」的占位行没被跳过"
    assert st["nested_saved"] == [], "嵌套组合被存进去了"
    assert st["empty_saved"] == [], "一段都用不了却存了个空壳组合"


def test_save_combo_switches_to_new_mode(cb):
    st = _step(cb, "combo_save_then_reset")
    assert st["name"] == "" and st["loop"] is False, st
    assert st["editing"] is None, "存完还挂在「编辑」状态，下一支会覆盖上一支"
    assert st["title"] == "新建弱网组合", st["title"]
    assert st["lab"] == "新建弱网组合", "窗口标题改了，里面的大字没改"
    assert st["del_btn"] is False, "新建模式下还留着「删除这支组合」"
    assert "已保存" in st["tip"], st["tip"]


def test_combo_reset_survives_dead_widgets(cb):
    """控件都销毁了也得把编辑器清干净，不能把异常抛给用户。"""
    assert _step(cb, "combo_reset_to_new_defensive")["ok"] is True


def test_combo_entry_points_ignore_plain_scene(cb):
    st = _step(cb, "combo_entry_points_ignore_plain_scene")
    assert st["preset_key"] == "4g", "选中的是普通场景，编辑/删除组合不该动它"


def test_combo_delete_from_main_asks_first(cb):
    st = _step(cb, "combo_delete_from_main")
    assert st["cancelled"] is True, "点了取消却删了"
    assert st["gone"] is True, "点了确定却没删"


def test_combo_delete_missing_only_reloads(cb):
    st = _step(cb, "combo_delete_missing")
    assert st["ok"] is False
    assert st["combos"] == st["before"]


def test_combo_delete_refreshes_share_window(cb):
    """共享窗口也列着组合，删完不同步就会多一行点不动的。"""
    st = _step(cb, "combo_delete_with_share_open")
    assert st["ok"] is True and st["gone"] is True
    assert st["share_open"] is True, "共享窗没开着，这一步没测到同步"


def test_combo_editor_close_clears_state(cb):
    st = _step(cb, "combo_editor_close")
    assert st["win"] is None and st["editing"] is None and st["rows"] == 0
