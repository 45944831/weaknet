# -*- coding: utf-8 -*-
"""局域网开放、刷新、端口顺延、ready 文件与启动分支。

从 `test_gui_callbacks.py` 拆出（原「局域网 / 刷新 / 启动」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- 局域网 / 刷新 / 启动

def test_lan_open_to_lan_after_confirm(cb):
    st = _step(cb, "toggle_lan_on")
    assert any("0.0.0.0" in m for m in st["events"]), st["events"]
    assert [d[0] for d in st["dialogs"]] == ["askyesno", "info"], st["dialogs"]
    assert "8888" in _texts(st), "没告诉用户设备端该填哪个端口"


def test_lan_open_failure_does_not_claim_success(cb):
    """回读地址没变成 0.0.0.0 就是没绑上，这时候提示「已开启」等于骗人。"""
    st = _step(cb, "toggle_lan_on_failed")
    assert st["events"] == [], "绑失败却写了成功日志：%s" % (st["events"],)
    assert [d[0] for d in st["dialogs"]] == ["askyesno"], st["dialogs"]


def test_lan_cancel_changes_nothing(cb):
    st = _step(cb, "toggle_lan_cancel")
    assert st["events"] == [] and st["host_after"] == "127.0.0.1"


def test_run_reports_engine_error(cb):
    """窗口版没有控制台，异常必须弹窗，否则用户只会觉得「点了没反应」。"""
    st = _step(cb, "run_reports_error")
    assert st["ret"] is None
    assert [d[0] for d in st["dialogs"]] == ["error"], st["dialogs"]
    assert "ValueError" in _texts(st), _texts(st)


def test_refresh_returns_early_while_closing(cb):
    st = _step(cb, "refresh_closing_returns")
    assert st["same"] is True, "关窗过程中还在排下一轮刷新"


def test_refresh_switches_tab_for_user_scene(cb):
    st = _step(cb, "refresh_tab_follows_user_scene")
    assert st["key"].startswith("u:"), st["key"]
    assert st["tab"] == "scene", "选中的自定义场景在另一页，界面没翻过去"


def test_refresh_keeps_notes_window_in_sync(cb):
    st = _step(cb, "refresh_notes_follows_scene")
    assert st["notes_key"] == "wifi", "说明窗里的「当前选中」没跟着换"


def test_refresh_survives_broken_stores(cb):
    """收件箱 / 范围提示 / 场景存档 / 组合存档任何一处读不出来，都不能拖垮整轮刷新。"""
    for name in ("refresh_inbox_broken", "refresh_scope_tip_broken",
                 "refresh_presets_broken", "refresh_combos_broken"):
        assert _step(cb, name)["ok"] is True, name


def test_refresh_picks_up_scene_added_elsewhere(cb):
    st = _step(cb, "refresh_picks_up_new_scene")
    assert st["after"] == st["before"] + 1, st


def test_pick_ports_shifts_only_when_taken(cb):
    assert _step(cb, "pick_ports_all_free")["ports"] == [8888, 8899]
    assert _step(cb, "pick_ports_ctrl_taken_by_us")["ports"] == [None, None], \
        "控制口被另一个 WeakNet 占着时不该再起一个实例"
    assert _step(cb, "pick_ports_both_shifted")["ports"] == [8988, 8999]


def test_pick_ports_excludes_other_port(cb):
    # 产物回归：EXE 走 GUI 的 pick_ports，控制口顺延必须排除代理口，
    # 否则两者绑同一端口 → EADDRINUSE（用户看到「双击没反应」）。
    st = _step(cb, "pick_ports_excludes_other_port")
    assert st["ports"] == [8988, 8999], st
    seen = st["seen"]
    assert len(seen) == 2, st
    # 控制口(8899)顺延时排除了代理口(8888)；代理口(8888)顺延时排除了控制口
    assert seen[0][0] == 8899 and 8888 in seen[0][1], st
    assert seen[1][0] == 8888 and 8999 in seen[1][1], st


def test_announce_writes_ready_file(cb):
    st = _step(cb, "announce_writes_ready_file")
    assert st["file"]["status"] == "ready", st["file"]


def test_headless_ready_reports_actual_ports(cb):
    st = _step(cb, "headless_ready_reports")
    assert st["ok"] is True and st["status"] == "ready", st
    assert st["ctrl"] == 8899, "报告的控制口不是实际监听的那个"


def test_headless_ready_reports_failure(cb):
    st = _step(cb, "headless_ready_times_out")
    assert st["ok"] is False and st["status"] == "failed", st
    assert "未在" in st["reason"], st["reason"]


def test_headless_ready_waits_before_giving_up(cb):
    """引擎比宿主慢半拍是常态：第一轮没就绪就判失败，宿主会以为启动挂了。"""
    st = _step(cb, "headless_ready_waits_for_engine")
    assert st["ok"] is True, "等了一轮就放弃了"
    assert st["calls"] == 2, st["calls"]


def test_main_reports_already_running(cb):
    """已经有实例在跑时，第二个进程要报 already 并退出，不能再去绑一次端口。"""
    st = _step(cb, "main_reports_already_running")
    assert st["status"] == "already", st
    assert st["ctrl"] == 8899, "报的控制口不是被占用的那个"
