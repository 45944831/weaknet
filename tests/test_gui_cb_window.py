# -*- coding: utf-8 -*-
"""窗口交互：快捷键守卫、左栏滚动条、关窗清理。

从 `test_gui_callbacks.py` 拆出（原「快捷键守卫」「左栏滚动」「关窗」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step  # noqa: F401

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- 快捷键守卫
# 这几条测的都是「不该发生的事有没有发生」：打字时按 Ctrl+R 会不会把限速打开、
# 说明窗开着时主窗动作会不会被触发。坏掉不崩，只会在用户手里悄悄改状态。

def test_shortcut_runs_the_action(cb):
    st = _step(cb, "shortcut_runs_action")
    # 用相对状态：Ctrl+D 每次都翻转，连按两次回到起手状态。
    # 不写死 True/False，默认展开/收起都成立，测的是「切换」本身。
    assert st["mid"] != st["before"], "按了 Ctrl+D 但诊断区状态没翻转"
    assert st["restored"] == st["before"], "再按一次没回到起手状态"


def test_shortcut_is_not_hijacked_while_typing(cb):
    """焦点在输入框时 Ctrl+A/C/V 是输入本能，不能被全局快捷键抢走。"""
    st = _step(cb, "shortcut_blocked_in_text")
    assert st["focused_class"] == "Entry", st["focused_class"]
    assert st["after"] == st["before"], "焦点在输入框里，快捷键还是翻转了状态"


def test_shortcut_still_works_when_focus_cannot_be_read(cb):
    """问不到焦点是常态（窗口没激活），不能因此把快捷键整个关掉。"""
    st = _step(cb, "shortcut_focus_error")
    assert st["after"] != st["before"], "读焦点抛异常后动作没执行"


def test_shortcut_ignores_unknown_action(cb):
    assert _step(cb, "shortcut_unknown_action")["ok"] is True


def test_shortcut_ignores_while_closing(cb):
    """正在关窗时按快捷键不能再去碰控件，否则会往已销毁的窗口里写。"""
    st = _step(cb, "shortcut_blocked_when_closing")
    assert st["after"] == st["before"], "关窗时快捷键还是翻转了诊断区状态"


def test_shortcut_gives_way_to_secondary_window(cb):
    st = _step(cb, "dialog_open_blocks_shortcut")
    assert st["base"] is False, "起手就有窗口开着：后面判不出守卫有没有生效"
    assert st["with_keys"] is True, "快捷键说明窗开着却没被认出来"
    assert st["blocked"] == st["before"], "二级窗口开着，主窗动作还是被触发了"
    assert st["broken"] is False, "窗口状态读不出来时应按「没开」处理"
    assert st["after"] is False, "说明窗关了以后还认为有窗口开着"


def test_shortcut_window_is_a_singleton(cb):
    st = _step(cb, "shortcut_window_reentry")
    assert st["same"] is True, "连按两次 F1 开了两个说明窗"
    assert st["before"] == 1 and st["after"] == 1, (st["before"], st["after"])
    assert st["title"] == "键盘快捷键", st["title"]


def test_shortcut_window_rebuilds_when_reference_is_dead(cb):
    """引用还在但窗口已经没了：应当重建，而不是把异常抛给用户。"""
    st = _step(cb, "shortcut_window_rebuild")
    assert st["before"] == 0
    assert st["after"] == 1, "没重建出说明窗"
    assert st["is_toplevel"] is True


def test_shortcut_window_close_clears_reference(cb):
    st = _step(cb, "shortcut_window_close_edges")
    assert st["no_win"] is True, "没开过时关窗就崩了"
    assert st["cleared"] is True, "窗口销毁后引用没清掉，下次 F1 会去提一个空窗"


# ---------------------------------------------------------------- 左栏滚动
# 左栏是自己画的滚动区。命中判断错了，滚右栏日志时左栏会跟着跑；按需显隐错了，
# 小屏上滚动条会一直压着卡片，或者内容装不下却翻不动。

def test_left_hit_matches_only_left_column(cb):
    st = _step(cb, "left_hit")
    assert st["inner"] is True and st["col"] is True
    assert st["canvas"] is True and st["canvas_strict"] is False
    assert st["none"] is False and st["broken"] is False
    assert st["in_left"] is True
    assert st["logbox"] is False, "右栏日志被判成左栏，滚轮会被抢"


def test_left_wheel_scrolls_only_when_pointer_is_in_left_column(cb):
    st = _step(cb, "left_wheel")
    assert st["down"] > st["before"], "指针在左栏却没翻动"
    assert st["after_other"] == st["down"], "滚右栏日志时左栏跟着跑了"
    assert st["after_zero"] == st["down"], "delta 为 0 也翻了"
    assert st["hidden"] == st["down"], "左栏没显示出来时还在翻"
    assert st["broken_ok"] is True, "画布翻不动时抛出去了"
    assert st["break_ret"] == "break", "数字框上的滚轮没被吃掉，会顺手改参数"


def test_left_scrollbar_shows_only_when_needed(cb):
    st = _step(cb, "left_scrollbar_toggle")
    assert st["shown"] is True, "内容装不下却没出滚动条"
    assert st["hidden"] is True, "内容装得下滚动条还留着"
    assert st["still_hidden"] is True


def test_left_scrollbar_survives_broken_widgets(cb):
    st = _step(cb, "left_scrollbar_defensive")
    assert st["broken_set"] is True, "滚动条坏了把回调带崩了"
    assert st["blocked"] is True, "重入标记没挡住自己调自己"
    assert st["broken_hide"] is True, "收不起滚动条时抛出去了"


def test_left_ensure_visible_scrolls_the_widget_into_view(cb):
    st = _step(cb, "left_ensure_visible")
    assert st["total"] > st["view"], "窗口没压矮，这一步没测到滚动"
    assert st["moved"] > st["before"], "点开贴底的卡片后没滚进视野"
    assert st["again"] == st["moved"], "已经整块可见还在滚"
    assert st["top"] == 0.0, "比可视区还高的内容没有对齐顶部"


def test_fold_card_toggles_and_closes_param_note(cb):
    st = _step(cb, "fold_toggle")
    assert st["expanded"] is True, "点折叠条没展开"
    assert st["collapsed"] is True, "再点一次没收起"
    assert st["after_err"] is True, "关说明窗出错就展开不了了"
    assert st["restored"] is True


def test_goto_new_scene_expands_card_and_focuses_name(cb):
    st = _step(cb, "goto_new_scene")
    assert st["before"] is False, "起手就是展开的，测不到「点新建会自己展开」"
    assert st["after"] is True, "点「新建场景」没把自定义参数展开"
    assert st["focus_calls"] == 1, "没把光标送到名称输入框"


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


def test_close_survives_every_cleanup_failing(cb):
    """退出路径上的每一环都可能自己出错（adb 断了、注册表读不了、定时器没了）。

    任何一环抛异常都不能把「关窗」这件事卡住 —— 卡住的表现是窗口关不掉，
    用户只能去任务管理器杀进程，而那时候手机上的代理还挂着。
    """
    d = cb["close_defensive"]
    assert "crashed" not in d, d.get("crashed")
    assert d["closing"] is True, "没置 _closing"
    assert d["destroyed"] is True, "窗口没销毁"
    assert d["phases"] == ["close_share", "close_preset_notes", "close_param_note",
                           "close_combo_editor", "close_shortcuts"], d["phases"]
