# -*- coding: utf-8 -*-
"""参数与开关：自定义参数、导出报告、系统代理、局域网开关、限速总开关。

从 `test_gui_callbacks.py` 拆出（原「自定义参数」「导出报告」「系统代理 / 局域网」「限速总开关」），断言与注释一字未改。
探针夹具 `cb` 在 `tests/conftest.py`（实现见 `tests/_cb_probe.py`）；为什么在
子进程里测量、为什么期望写成字面量，见 `tests/test_gui_callbacks.py` 的文件头。
"""
import pytest

from _cb_probe import _step, _texts  # noqa: F401

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- 自定义参数
# 这一段测的是「填错了会怎样」。把非法输入当成 0 是最坏的退化：0 是合法参数，
# 界面上看不出改过，而用户配好的限速被悄悄改成「直连」。

def test_custom_field_error_keeps_previous_value_and_names_the_field(cb):
    """填错一项要：保留原值、把那一位回填、行内点名是哪一项。"""
    st = _step(cb, "custom_field_bad_keeps_old_value")
    assert st["bad"] == ["下行带宽"], st["bad"]
    assert st["kept"] == 0, "填错的值被当成 0 直接用了：%r" % (st["kept"],)
    assert st["field"] == st["before"], \
        "输入框没回填成实际生效值：%r != %r" % (st["field"], st["before"])
    assert st["err_visible"] is True, "填错了却没有任何行内提示"
    assert "保留原值" in st["err"], st["err"]
    assert "下行带宽" in st["err"], st["err"]


def test_custom_field_error_disappears_after_fixing(cb):
    st = _step(cb, "custom_field_fixed_hides_error")
    assert st["bad"] == [], st["bad"]
    assert st["down"] == 500, st["down"]
    assert st["err_visible"] is False, "改对之后错误提示还挂在那儿"


def test_custom_all_zero_is_named_direct_connection(cb):
    """九项全 0 等于不限速，名字要跟着变成「直连（不限制）」。"""
    st = _step(cb, "custom_apply_zero_means_direct")
    assert st["name"] == "直连（不限制）", st["name"]
    assert any("直连（不限制）" in m for m in st["events"]), st["events"]


def test_custom_apply_only_loss_down_is_not_named_direct(cb):
    """只填下行丢包也必须有弱网名，不能漏判成「直连（不限制）」。

    回归审计② M5：`apply_custom` 原用手写字段列表判直连，漏了
    `loss_down_pct` / `loss_up_pct` / `jitter_ms` / `reorder_pct`。改用
    `W.has_limits` 统一口径后，这四项任一非 0 都算真的在限流。
    """
    st = _step(cb, "custom_apply_only_loss_down")
    assert "自定义" in st["name"], st
    assert "直连（不限制）" not in st["name"], \
        "只设了 loss_down_pct=15 却被标成直连：%r" % st["name"]


def test_custom_apply_does_not_touch_live_params_while_stopped(cb):
    """没开限速时点「应用」只记下参数：替用户开始测试，流量会在他没点头时被限住。"""
    st = _step(cb, "custom_apply_values")
    assert st["down"] == 0 and st["lat"] == 0, \
        "未开启限速却改动了生效参数：down=%r lat=%r" % (st["down"], st["lat"])
    assert any("未开启限速，未生效" in m for m in st["events"]), st["events"]
    assert any("自定义" in m for m in st["events"]), st["events"]


# ---------------------------------------------------------------- 导出报告
# 报告会被转发给开发、贴进 issue：默认脱敏、事件里只记文件名，是两条硬约束。

def test_export_cancelled_writes_nothing(cb):
    st = _step(cb, "export_cancelled")
    assert st["written"] is False, "点了取消却还是写出了文件"
    assert st["save_asked"] == 0, "取消之后还弹了保存对话框"
    assert [d[0] for d in st["dialogs"]] == ["askyesnocancel"], st["dialogs"]


def test_export_saves_report_and_logs_only_the_filename(cb):
    """事件环会随下一份报告一起导出：记完整路径等于把本机用户名送给对方。"""
    st = _step(cb, "export_redacted")
    assert st["written"] is True, "报告没落盘"
    assert st["size"] > 500, "报告只有 %d 字节，像是空文件" % (st["size"],)
    assert st["event"] == ["已导出测试报告：report.md"], st["event"]
    assert st["full_path_in_event"] is False, \
        "事件里带了完整路径（含 Windows 用户名）：%s" % (st["event"],)


def test_export_write_failure_is_reported(cb):
    st = _step(cb, "export_write_fails")
    assert st["written"] is False, st["written"]
    assert any(d[0] == "error" for d in st["dialogs"]), \
        "写盘失败却一声不响，用户会以为功能不存在：%s" % (st["dialogs"],)
    assert "保存失败" in _texts(st), _texts(st)


def test_export_offers_to_open_the_saved_file(cb):
    st = _step(cb, "export_opens_after_save")
    assert st["written"] is True, st["written"]
    assert st["opened"] and st["opened"][0].endswith("open_me.md"), st["opened"]


# ---------------------------------------------------------------- 系统代理 / 局域网
# 这两处会改本机真实状态，探针里一律换成桩：验的是「失败时会不会谎报成功」。

def test_sysproxy_on_unsupported_platform_explains(cb):
    st = _step(cb, "sysproxy_unsupported_platform")
    assert [d[0] for d in st["dialogs"]] == ["info"], st["dialogs"]
    assert "仅支持 Windows" in _texts(st), _texts(st)


def test_sysproxy_toggle_takes_over_and_releases(cb):
    """判断依据是「本实例有没有接管」，不是「系统代理开没开」："""
    st = _step(cb, "sysproxy_on_then_off")
    assert st["on"] is True, "点「接管」没开起来"
    assert st["off"] is False, "点「解除」没关掉"
    assert any("已开启本机流量接管" in m for m in st["events"]), st["events"]
    assert any("已解除本机流量接管" in m for m in st["events"]), st["events"]


def test_sysproxy_failure_gives_actionable_causes(cb):
    st = _step(cb, "sysproxy_failure_explained")
    assert any(d[0] == "error" for d in st["dialogs"]), st["dialogs"]
    body = _texts(st)
    assert "管理员" in body and "组策略" in body, body


def test_lan_requires_confirmation_before_opening_to_the_lan(cb):
    """绑 0.0.0.0 等于把代理端口交给整个网段：必须先说清楚再问一句。"""
    st = _step(cb, "lan_declined")
    assert st["host"] == "127.0.0.1", "用户点了「否」却还是切到了 %r" % (st["host"],)
    assert [d[0] for d in st["dialogs"]] == ["askyesno"], st["dialogs"]
    body = _texts(st)
    assert "同一网段" in body and "可信任" in body, body
    assert "127.0.0.1:8888" in body, "没告诉用户设备端该填什么：%r" % (body,)


def test_lan_switch_back_to_local_is_logged(cb):
    st = _step(cb, "lan_back_to_local")
    assert any("仅本机" in m for m in st["events"]), st["events"]


def test_lan_switch_failure_does_not_claim_success(cb):
    """回读地址没变就是没切成功：这时候打一条「已切回本机」等于骗人。"""
    st = _step(cb, "lan_switch_failed")
    assert st["events"] == [], "切失败却写了成功日志：%s" % (st["events"],)
    assert st["dialogs"] == [], st["dialogs"]


# ---------------------------------------------------------------- 限速总开关

def test_run_toggle_updates_button_and_logs(cb):
    """开关要能一眼看出当前是「开」还是「关」，日志也要能对上。"""
    st = _step(cb, "run_toggle")
    assert st["on"]["limit"] is True, "点了开启但引擎没开"
    assert st["on"]["btn"] == "⏹ 停止限速（恢复直连）", st["on"]["btn"]
    assert st["off"]["limit"] is False, "点了停止但引擎还开着"
    assert st["off"]["btn"] == "▶ 开启限速", st["off"]["btn"]
    assert st["events"][:2] == ["开启限速", "停止限速，恢复直连"], st["events"]


def test_stop_all_is_the_same_as_turning_the_switch_off(cb):
    """两个入口干同一件事：文案和行为都不能分叉。"""
    st = _step(cb, "stop_all")
    assert st["after"]["limit"] is False, st["after"]
    assert st["after"]["btn"] == "▶ 开启限速", st["after"]["btn"]
    assert any("停止限速，恢复直连" in m for m in st["events"]), st["events"]


def test_run_toggle_prompts_takeover_when_not_owned(cb):
    """未接管时点限速要问一句，且用户点头才走接管 —— 不擅自改系统代理。"""
    st = _step(cb, "run_takeover_prompt_accept")
    assert st["takeover"] == 1, "答「是」后没有走一键接管：%r" % (st["takeover"],)


def test_run_toggle_takeover_prompt_asks_only_once_per_round(cb):
    """同一轮重复点开只问一次，别把用户烦走。"""
    st = _step(cb, "run_takeover_prompt_once")
    assert st["confirm"].count("askyesno") == 1, st["confirm"]
    assert st["takeover"] == 1, st["takeover"]


def test_run_toggle_takeover_decline_keeps_limit_on(cb):
    """选「否」不接管，但限速照常开 —— 只测手机/局域网的人不该被打断。"""
    st = _step(cb, "run_takeover_prompt_decline")
    assert st["takeover"] == 0, "用户点了「否」却还是接管了：%r" % (st["takeover"],)
    assert st["limit_on"] is True, "选「否」后限速被关掉了"


def test_run_toggle_no_prompt_when_already_owned(cb):
    """系统代理已是本实例在接管 → 不再多问一句。"""
    st = _step(cb, "run_takeover_prompt_already_owned")
    assert st["confirm"] == [], "已接管还弹了确认框：%r" % (st["confirm"],)
    assert st["takeover"] == 0, st["takeover"]
