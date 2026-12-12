# -*- coding: utf-8 -*-
"""共享协议的数据规则：PIN 退避（S3）/ 畸形输入。

连续输错 PIN 要退避，畸形包不能把接收端打崩。鉴权 / 入库 / 收件箱在
`test_unit_share.py`，局域网发现在 `test_unit_share_discovery.py`。
"""

import pytest

import weaknet as W
from _share_unit_support import payload  # noqa: F401,E402

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------- PIN 退避（S3）

def test_pin_failures_lock_source_after_threshold(tmp_store):
    """4 位 PIN 只有 1 万种组合，没有退避等于可以穷举。"""
    W.G.share_pin = "1234"
    W.G.share_fail.clear()
    ip = "192.168.1.50"
    for _ in range(W.SHARE_FAIL_FREE - 1):
        err = W.share_auth_error({"ver": 2, "pin": "0000"}, peer_ip=ip)
        assert err is not None and err[0] == 403

    err = W.share_auth_error({"ver": 2, "pin": "0000"}, peer_ip=ip)
    assert err is not None and err[0] == 429 and "锁定" in err[1]

    # 锁定期内即使 PIN 正确也拒绝——否则先锁再猜对就能绕过退避
    err = W.share_auth_error({"ver": 2, "pin": "1234"}, peer_ip=ip)
    assert err is not None and err[0] == 429

    # 退避只针对来源，别把正常设备一起关在门外
    assert W.share_auth_error({"ver": 2, "pin": "1234"},
                              peer_ip="192.168.1.51") is None


def test_pin_success_clears_failure_counter(tmp_store):
    W.G.share_pin = "1234"
    W.G.share_fail.clear()
    ip = "10.0.0.9"
    for _ in range(3):
        assert W.share_auth_error({"ver": 2, "pin": "0000"}, peer_ip=ip)[0] == 403
    assert W.share_auth_error({"ver": 2, "pin": "1234"}, peer_ip=ip) is None
    assert W.share_throttle_left(ip) == 0
    assert ip not in W.G.share_fail


def test_pin_backoff_does_not_break_loopback_without_ip(tmp_store):
    """没有来源 IP（单测/嵌入式调用）时不能误锁，行为保持原样。"""
    W.G.share_pin = "1234"
    W.G.share_fail.clear()
    for _ in range(10):
        assert W.share_auth_error({"ver": 2, "pin": "0000"})[0] == 403

# ---------------------------------------------------------------- 畸形输入

def test_unknown_inbox_action_is_rejected_not_treated_as_overwrite(tmp_store):
    """动作拼错不能默认按「覆盖」处理：那等于一个错参数就改掉本地场景。"""
    W.G.share_pin = "1234"
    W.G.allow_legacy = False
    W.receive_share(payload(items=[{"name": "甲", "profile": {}}]), only_inbox=True)
    iid = next(iter(W.G.inbox))
    res = W.resolve_inbox(iid, "overwrit")          # 少一个 e
    assert res["ok"] is False and "未知操作" in res["error"]
    assert iid in W.G.inbox                          # 条目还在，用户可以重试


def test_malformed_combo_minutes_does_not_lose_inbox_item(tmp_store):
    """对端把 minutes 写成字符串时，不能先 pop 再抛异常 —— 条目会凭空消失。"""
    W.G.share_pin = "1234"
    W.G.allow_legacy = False
    W.receive_share(payload(combos=[{
        "name": "坏段组合",
        "steps": [{"key": "5g", "minutes": "1", "seconds": None},
                  {"key": "5g", "minutes": "abc", "seconds": []}],
    }]), only_inbox=True)
    iid = next(iter(W.G.inbox))
    res = W.resolve_inbox(iid, "overwrite")
    # 畸形时长按 0 处理（第二段 0 秒被引擎丢弃），组合仍能落库
    assert res["ok"] is True, res
    assert iid not in W.G.inbox


def test_resolve_shared_steps_clamps_and_survives_garbage():
    steps, dropped = W._resolve_shared_steps([
        {"key": "5g", "minutes": "7", "seconds": "30.9"},
        {"key": "5g", "minutes": None, "seconds": []},
        {"key": "no_such_scene", "minutes": 1, "seconds": 0},
        "not a dict",
    ])
    assert len(steps) == 2
    assert steps[0]["minutes"] == 7 and steps[0]["seconds"] == 30
    assert steps[1]["minutes"] == 0 and steps[1]["seconds"] == 0
    assert len(dropped) == 1


def test_safe_int_handles_common_garbage():
    assert W._safe_int("5") == 5
    assert W._safe_int("5.9") == 5
    assert W._safe_int(None) == 0
    assert W._safe_int([]) == 0
    assert W._safe_int("abc", 9) == 9
    assert W._safe_int(float("inf"), 3) == 3


def test_clean_name_strips_control_chars():
    """设备名会进日志/事件环/报告：ANSI 转义能伪造终端输出，NUL 会截断下游。"""
    assert W.clean_name("\x1b[31m红\x1b[0m") == "[31m红[0m"
    assert W.clean_name("a\x00b") == "ab"
    assert W.clean_name("正常 设备") == "正常 设备"
    assert W.clean_name("   ") == "WeakNet"
    assert len(W.clean_name("超" * 50)) == 24
