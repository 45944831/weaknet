# -*- coding: utf-8 -*-
"""接管范围窗（gui_scope）：只接管 / 排除、搜索、全选、未保存提示。

从 `test_gui_callbacks.py` 拆出（原「接管范围」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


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
