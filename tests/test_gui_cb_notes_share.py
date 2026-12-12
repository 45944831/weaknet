# -*- coding: utf-8 -*-
"""两个二级窗：快捷键与参数说明窗（gui_notes），环境共享面板（gui_share）。

从 `test_gui_callbacks.py` 拆出（原「说明窗」「环境共享面板」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step  # noqa: F401

pytestmark = pytest.mark.integration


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
