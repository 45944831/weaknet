# -*- coding: utf-8 -*-
"""report_gen.py 回归测试：脱敏（S2 / N1 / 全角）。

从 `tests/test_report_gen.py` 按分节拆出。用例体与原文件逐字一致；共享的
payload 构造器与常量在 `tests/_report_gen_support.py`。

改断言前先确认期望来源：结构/措辞是「产品决策 + 文案快照」，脱敏规则由
`docs/precision.md` 与已评审的样本列表锚定。全量门禁见 `tests/_t_expect.py`。
"""
import pytest

import report_gen as R

pytestmark = pytest.mark.unit

from _report_gen_support import base_payload, SPECS, NOTES, _payload_with_session  # noqa: E402


def test_redact_masks_last_two_octets_and_keeps_prefix():
    """保留前两段：还能看出网段/服务商，但还原不到具体主机。"""
    assert R.redact_text("10.8.0.2 → 64.233.188.188:5228") == \
        "10.8.x.x → 64.233.x.x:5228"


def test_redact_does_not_touch_versions_or_times():
    """误伤版本号/时间比不脱敏更糟——开发会以为报告被改坏了。"""
    assert R.redact_text("v1.1.20 build 130 at 14:44:18") == "v1.1.20 build 130 at 14:44:18"


def test_redact_handles_ipv6():
    got = R.redact_text("隧道 [2001:db8::1]:443")
    assert "2001:****" in got and "db8::1" not in got


def test_build_redacts_by_default_and_marks_raw_when_off():
    ev = [{"type": "connect", "msg": "建立隧道 64.233.188.188:443"}]
    masked = R.build(base_payload(events=ev), SPECS, NOTES, generated_at="t")
    assert "64.233.x.x" in masked and "64.233.188.188" not in masked
    assert "报告已脱敏" in masked

    raw = R.build(base_payload(events=ev), SPECS, NOTES,
                  generated_at="t", redact=False)
    assert "64.233.188.188" in raw
    assert "未脱敏" in raw


def test_redact_keeps_listen_and_loopback_addresses():
    """0.0.0.0 / 127.0.0.1 不是隐私，掩码后反而像数据坏了。"""
    assert R.redact_text("监听地址 0.0.0.0:8888 → 127.0.0.1:8899") == \
        "监听地址 0.0.0.0:8888 → 127.0.0.1:8899"


@pytest.mark.parametrize("raw, want", [
    # 第三轮审查实测的两处绕过 + 版本号误伤
    ("host 10.0.0.1.", "host 10.0.x.x."),
    ("ip 1111:2222:3333:4444:5555:6666:7777:8888", "ip 1111:****"),
    ("v 1.2.3.4", "v 1.2.3.4"),
    # 正常地址 / 非地址串不得误伤
    ("192.168.1.100", "192.168.x.x"),
    ("127.0.0.1", "127.0.0.1"),
    ("0.0.0.0", "0.0.0.0"),
    ("14:44:18", "14:44:18"),
    ("mirrors.tuna.tsinghua.edu.cn", "mirrors.tuna.tsinghua.edu.cn"),
    ("v1.1.20 build 130 at 14:44:18", "v1.1.20 build 130 at 14:44:18"),
    ("10.8.0.2 → 64.233.188.188:5228", "10.8.x.x → 64.233.x.x:5228"),
])
def test_redact_text_ten_reviewed_samples(raw, want):
    """脱敏是外发报告的隐私红线：审查列出的 10 个样例逐个实测。"""
    assert R.redact_text(raw) == want


def test_redact_version_prefix_forms():
    """版本前缀的三种写法都要原样保留，且不能顺手放过真实 IP。"""
    assert R.redact_text("version 1.2.3.4") == "version 1.2.3.4"
    assert R.redact_text("版本1.2.3.4") == "版本1.2.3.4"
    assert R.redact_text("版本：1.2.3.4") == "版本：1.2.3.4"
    assert R.redact_text("V1.2.3.4.") == "V1.2.3.4."
    assert R.redact_text("v1.2.3.4.5") == "v1.2.3.4.5"  # 版本号占位保护，不被 IPv4 规则误伤


def test_redact_fullwidth_period_and_digits():
    """全角句点 / 全角数字写法的地址也必须脱敏（实测曾原样外发）。"""
    assert R.redact_text("host 10．0．0．1") == "host 10.0.x.x"
    assert R.redact_text("host １０．０．０．１") == "host 10.0.x.x"
    assert R.redact_text("host １０.0．0.1:8080") == "host 10.0.x.x:8080"


def test_redact_fullwidth_normal_text_untouched():
    assert R.redact_text("正常文本，没有地址") == "正常文本，没有地址"
    assert R.redact_text("v1.2.3.4 与 14:44:18") == "v1.2.3.4 与 14:44:18"


def test_report_flags_history_only_traffic_as_invalid():
    """有历史连接、但本次零流量：不能判有效，还要点明历史不计入。"""
    payload = _payload_with_session(0)
    payload["session"].update(up=0, down=0)
    text = "\n".join(R.interpretation(payload, {}, None, []))
    assert "**不能用于评估弱网效果**" in text
    assert "本次测试开始后没有新流量" in text
    assert "12 条历史连接" in text
    # 一句话结论同样不能用累计值
    assert "本次尚未捕获到经过代理的连接" in R.conclusion(payload, {})


def test_report_counts_only_session_delta():
    payload = _payload_with_session(7, {"timeout": 2})
    counts = R.merge_fault_counts(payload, {})
    text = "\n".join(R.interpretation(payload, counts, None, []))
    assert "捕获 7 条连接" in text
    assert "超时×2" in text
    assert "12 条连接" not in text
    assert "计数 12" not in R.conclusion(payload, counts)


def test_fault_counts_prefer_session_delta_over_lifetime():
    payload = {
        "fault_counts_full": {"timeout": 99, "error": 5},
        "session": {"seq": 2, "faults": {"timeout": 2}},
    }
    counts = R.merge_fault_counts(payload, {})
    assert counts["timeout"] == 2, counts       # 本次增量
    assert counts["error"] == 5, counts         # 其余类型仍取引擎快照


def test_md_text_escapes_link_and_image_syntax():
    """设备名对端可控：不转义就能在报告里注入图片，打开即外连。"""
    assert R._md_text("![](//evil.example/x)") == "\\!\\[\\](//evil.example/x)"
    assert R._md_text("[点我](https://evil.example)") == "\\[点我\\](https://evil.example)"
    assert R._md_text("<img src=x>") == "\\<img src=x\\>"
    # 参数名里的下划线不转义：转义后代码块里会出现反斜杠
    assert R._md_text("loss_pct") == "loss_pct"


def test_event_message_is_escaped_in_report():
    p = base_payload(events=[
        {"t": "share", "msg": "收到 ![](//evil.example/x) 推送的环境：甲"},
    ])
    text = R.build(p, SPECS, NOTES, generated_at="t")
    assert "![](//evil.example/x)" not in text
    assert "\\!\\[\\](//evil.example/x)" in text
