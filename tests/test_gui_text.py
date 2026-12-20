# -*- coding: utf-8 -*-
"""gui_text.py 的回归：纯文本层不需要 Tk 窗口也能验证。

这些断言以前只能靠 `_t_gui_notes.py` / `_t_gui_params.py` 这类需要 EXE 或
Tk 的脚本覆盖，拆分后进了默认 pytest 套件。任何格式化/文案改动都会立刻
被 148 项常规回归挡住，而不是等真机 UI 才发现。
"""
import pytest

import weaknet as W
import weaknet_gui as G
from gui.text import (NOTE_PAD, NOTE_TEXT_W, NOTE_TIP_INDENT, NOTE_WIN_W,
                      SHORT, FIELDS, fmt_rate, fmt_bytes, summarize, detail,
                      loss_text, parse_custom_fields, _cap_name_var)

pytestmark = pytest.mark.unit


def test_main_module_still_reexports_text_layer():
    """存量脚本用 `G.detail(...)`，抽走实现后必须仍然可用。"""
    assert G.detail is detail
    assert G.summarize is summarize
    assert G.fmt_rate is fmt_rate
    assert G.FIELDS is FIELDS
    assert G.SHORT is SHORT


def test_spec_constants_stay_single_source():
    """短名 / 参数表来自 spec，不允许 GUI 自己抄一份。"""
    assert SHORT == W.PRESET_SHORT
    assert FIELDS == [(p["key"], p["label"], p["unit"], p["max"])
                      for p in W.PARAM_SPECS]


def test_note_layout_constants_are_consistent():
    assert NOTE_WIN_W > NOTE_TEXT_W + 2 * NOTE_PAD
    assert NOTE_TIP_INDENT > 0


def test_fmt_rate_and_bytes_boundaries():
    assert fmt_rate(0) == "0 B/s"
    assert fmt_rate(1023) == "1023 B/s"
    assert fmt_rate(1024) == "1.0 KB/s"
    assert fmt_rate(1024 * 1024) == "1.00 MB/s"
    assert fmt_bytes(0) == "0 B"
    assert fmt_bytes(1023) == "1023 B"
    assert fmt_bytes(1024) == "1 KB"
    assert fmt_bytes(1024 ** 2) == "1.0 MB"
    assert fmt_bytes(1024 ** 3) == "1.00 GB"


def test_summarize_empty_and_mixed():
    assert summarize({}) == "（不限制）"
    s = summarize({"down_kbps": 8000, "up_kbps": 0,
                   "latency_down_ms": 200, "latency_up_ms": 200,
                   "loss_pct": 5})
    assert "↓8000/↑∞ kbps" in s
    assert "延迟 200/200 ms" in s
    assert "丢包 5%" in s


def test_detail_stall_only_after_loss():
    """卡顿时长只在丢包后生效，单独给出不该出现在摘要里。"""
    assert detail({}) == "（不限制：所有流量原样直通）"
    assert "丢包后停顿" not in detail({"stall_ms": 800})
    d = detail({"loss_pct": 5, "stall_ms": 800, "jitter_ms": 30,
                "flap_sec": 10, "flap_blackout_sec": 3})
    assert "丢包后停顿 800 ms" in d
    assert "抖动 ±30 ms" in d
    assert "每 10s 断网 3s" in d


class _FakeVar:
    """只实现 _cap_name_var 用到的三个方法，不创建 Tk root。"""

    def __init__(self, value=""):
        self.value = value
        self.traces = []

    def get(self):
        return self.value

    def set(self, v):
        self.value = v

    def trace_add(self, mode, cb):
        self.traces.append((mode, cb))
        return "id"


def test_cap_name_var_truncates_on_write():
    v = _FakeVar()
    _cap_name_var(v)
    assert v.traces and v.traces[0][0] == "write"
    cb = v.traces[0][1]
    v.set("x" * (W.NAME_MAX + 5))
    cb()
    assert len(v.get()) == W.NAME_MAX
    v.set("短名")
    cb()
    assert v.get() == "短名"


def test_parse_custom_fields_bad_value_keeps_current_not_zero():
    """填错一项不能静默归零——0 是合法值，等于悄悄把限速改成直连。"""
    cur = W.default_profile("当前场景")
    cur["down_kbps"] = 500
    cur["latency_down_ms"] = 120
    # 基准值取每个参数自己的下限：「丢包突发」的下限是 1，填 0 属于越界，
    # 用它当「合法基准」会把一条正常的越界用例变成三条失败
    raw = {key: str(W.PARAM_MINS.get(key, 0)) for key, _l, _u, _t in FIELDS}
    raw["down_kbps"] = "abc"
    raw["latency_down_ms"] = "99999999"  # 越界
    prof, bad = parse_custom_fields(raw, cur)

    assert prof["down_kbps"] == 500, "非法输入保留当前生效值，不归零"
    assert prof["latency_down_ms"] == 120, "越界同样保留当前值"
    assert prof["up_kbps"] == 0, "正确填写的 0 照常生效"
    assert "下行带宽" in "".join(bad) or len(bad) == 2, "填错的项要能报出来"
    assert len(bad) == 2


def test_parse_custom_fields_all_valid_reports_no_bad():
    cur = W.default_profile()
    raw = {key: "1" for key, _l, _u, _t in FIELDS}
    prof, bad = parse_custom_fields(raw, cur)
    assert bad == []
    assert all(prof[k] == 1 for k in raw)


# ---------------------------------------------------------------- 丢包文案
# 丢包有「双向 / 仅上行 / 仅下行 / 上下不同」四种情形。写错的后果不是排版
# 难看，而是用户按「丢包 5%」去对照，实际只有上行丢了 5%，测出来对不上。


def test_loss_text_direction_variants():
    assert loss_text({}) == ""
    assert loss_text({"loss_pct": 5}) == "丢包 5%"
    # 单向丢包：要写清是哪个方向，不能笼统说「丢包」
    assert loss_text({"loss_up_pct": 5, "loss_down_pct": 0}) == "仅上行丢包 5%"
    assert loss_text({"loss_up_pct": 0, "loss_down_pct": 7}) == "仅下行丢包 7%"
    # 上下不同：两个数都要给
    assert loss_text({"loss_up_pct": 3, "loss_down_pct": 8}) == "丢包 上 3% / 下 8%"


def test_loss_text_respects_custom_format():
    """详情页用千分位/一位小数等格式时，方向文案要跟着变。"""
    assert loss_text({"loss_up_pct": 2.5}, fmt="%.1f%%") == "仅上行丢包 2.5%"


def test_summarize_covers_every_fault_field():
    """每种故障都要在简述里露面，否则列表里两条场景看起来一模一样。"""
    s = summarize({
        "reorder_pct": 2, "disconnect_pct": 1, "timeout_pct": 3,
        "dns_fail_pct": 4, "reject_pct": 5, "flap_sec": 30,
    })
    for want in ("乱序 2%", "断连 1%", "黑洞 3%", "DNS 4%", "拒连 5%", "周期断网 30s"):
        assert want in s, (want, s)


def test_detail_lists_jitter_and_burst_only_with_loss():
    """抖动、连丢块数、丢包后停顿：都是「丢包时才有意义」的参数。"""
    d = detail({"jitter_ms": 15, "reorder_pct": 1,
                "loss_pct": 4, "loss_burst_len": 3, "stall_ms": 200})
    assert "抖动 ±15 ms" in d
    assert "乱序 1%" in d
    assert "每次连续 3 块" in d
    assert "丢包后停顿 200 ms" in d

    # 没有丢包时不该冒出「每次连续 N 块」
    no_loss = detail({"jitter_ms": 5})
    assert "抖动 ±5 ms" in no_loss
    assert "每次连续" not in no_loss


def test_detail_shows_distribution_params_like_android():
    """新增的三项只改分布不改总量，但用户在详情里必须看得见。

    Android Profile.detail 已逐项列出；桌面端漏掉会让同一份参数在两端
    的「场景说明」长得不一样，配了却看不见。文案与 Android 对齐。
    """
    d = detail({
        "jitter_tail_pct": 8, "reorder_pct": 2, "reorder_depth": 3,
        "loss_pct": 4, "loss_burst_len": 2, "loss_gap_len": 6,
    })
    assert "长尾抖动 8%" in d
    assert "乱序 2%（深度 3）" in d
    assert "突发间隔 ≥6 块" in d

    # 深度/间隔是修饰项：没有乱序/丢包时不能凭空出现
    plain = detail({"jitter_ms": 5})
    assert "深度" not in plain
    assert "突发间隔" not in plain

