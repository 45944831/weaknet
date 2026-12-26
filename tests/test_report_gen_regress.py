# -*- coding: utf-8 -*-
"""report_gen.py 回归测试：审查回归与事件汇总。

从 `tests/test_report_gen.py` 按分节拆出。用例体与原文件逐字一致；共享的
payload 构造器与常量在 `tests/_report_gen_support.py`。

改断言前先确认期望来源：结构/措辞是「产品决策 + 文案快照」，脱敏规则由
`docs/precision.md` 与已评审的样本列表锚定。全量门禁见 `tests/_t_expect.py`。
"""
import pytest

import report_gen as R

pytestmark = pytest.mark.unit

from _report_gen_support import base_payload, SPECS, NOTES, ALL_TYPES, _summary_section  # noqa: E402


def test_fault_counts_full_recovers_early_faults():
    """前 240 条有故障、后 60 条只有连接事件：全量计数不能漏报早期故障。"""
    full = ([{"type": "disconnect", "msg": "模拟断连：早期"} for _ in range(3)] +
            [{"type": "connect", "msg": "建连"} for _ in range(240)])
    recent = list(full[-60:])               # status_payload 给事件时间窗口的口径
    recent.reverse()
    p = base_payload(
        limit_on=True,
        profile={"name": "4G 弱网", "down_kbps": 8000},
        events=recent,
        fault_counts_full={"disconnect": 3, "dns": 2, "timeout": 0,
                           "reject": 0, "flap": 1},
        stats={"total": 20, "active": 0, "up": 100, "down": 200,
               "bypass": 0, "uptime": 60})
    counts = R.merge_fault_counts(p, R.summarize_events(p["events"]))
    assert counts["disconnect"] == 3
    assert counts["dns"] == 2 and counts["flap"] == 1
    assert "模拟断连" in R.conclusion(p, counts)
    lines = "\n".join(R.interpretation(p, counts))
    assert "模拟断连×3" in lines and "DNS 故障×2" in lines
    text = R.build(p, SPECS, NOTES, generated_at="t")
    assert "| 模拟断连 | 3 |" in text       # 事件汇总也用全量故障计数


def test_fault_counts_falls_back_when_field_missing():
    """老版本 payload 没有 fault_counts_full：行为必须与改动前一致。"""
    p = base_payload(events=[{"type": "dns", "msg": "模拟 DNS 故障"}])
    counts = R.summarize_events(p["events"])
    assert R.merge_fault_counts(p, counts) == counts
    assert R.merge_fault_counts({}, counts) == counts


def test_selection_prefix_is_not_a_tested_scene():
    """API 未开限速时记「选择场景：X」，报告不能把它当成已落地场景。"""
    assert R.scene_name("选择场景：4G LTE") == ""
    assert R.scene_sequence([{"msg": "选择场景：4G LTE"}]) == []
    text = R.build(base_payload(events=[{"type": "config", "msg": "选择场景：4G LTE"}]),
                   SPECS, NOTES, generated_at="t")
    assert "(仅直连，未施加弱网)" in text


@pytest.mark.parametrize("raw, want", [
    ("10.0.0.1.2", "10.0.x.x.2"),              # 五段数字串：前四段必须脱敏
    ("10.0.0.1.5.6", "10.0.x.x.5.6"),          # 六段数字串：同样不能整串漏过
    ("host 10.0.0.1.", "host 10.0.x.x."),      # 句尾句号不是 IP 的一部分
    ("192.168.1.100", "192.168.x.x"),          # 正常 IP 口径不变
    ("v 1.2.3.4", "v 1.2.3.4"),                # 版本号不受影响
    ("version 1.2.3.4.5.6", "version 1.2.3.4.5.6"),
])
def test_redact_long_number_chains_without_leaking_host(raw, want):
    assert R.redact_text(raw) == want


def test_redact_literal_sentinel_is_not_restored():
    """原文自带旧哨兵串时不得被误当成占位符改写（随机 token 消除碰撞）。"""
    raw = "v 1.2.3.4 \x00VER_0\x00"
    assert R.redact_text(raw) == raw
    raw2 = "v 1.2.3.4 \x00VER_0\x00 version 5.6.7.8 \x00VER_1\x00"
    assert R.redact_text(raw2) == raw2


def test_full_fault_counts_replace_all_types_not_only_five():
    """全量快照整体覆盖最近 60 条：connect/config/error 也用全量值（对齐 Android）。"""
    p = base_payload(
        events=([{"type": "connect"} for _ in range(4)] +
                [{"type": "config"}]),
        fault_counts_full={
            "connect": 41, "config": 7, "error": 2,
            "disconnect": 3, "dns": 1, "timeout": 0, "reject": 2, "flap": 0,
        })
    counts = R.merge_fault_counts(p, R.summarize_events(p["events"]))
    assert counts == {"connect": 41, "config": 7, "error": 2,
                      "disconnect": 3, "dns": 1, "timeout": 0,
                      "reject": 2, "flap": 0}
    text = R.build(p, SPECS, NOTES, generated_at="t")
    assert "| 建连 | 41 |" in text
    assert "| 配置变更 | 7 |" in text
    assert "| 错误 | 2 |" in text
    assert "| 模拟断连 | 3 |" in text
    assert "| 建连 | 4 |" not in text


@pytest.mark.parametrize("raw, want", [
    # 版本前缀紧贴真实 IP：一律脱敏，不能因「前缀保护」整串放过
    ("v 10.0.0.1", "v 10.0.x.x"),
    ("V 10.0.0.1", "V 10.0.x.x"),
    ("version 10.0.0.1", "version 10.0.x.x"),
    ("版本 10.0.0.1", "版本 10.0.x.x"),
    ("版本：10.0.0.1", "版本：10.0.x.x"),
    ("v 192.168.1.100", "v 192.168.x.x"),
    ("version 172.16.0.1", "version 172.16.x.x"),
    ("version 10.0.0.1.2", "version 10.0.x.x.2"),  # 五段串也要脱敏前四段
    # 首段 1~9 的小数字是版本号，不是主机地址：原样保留
    ("v 1.2.3.4", "v 1.2.3.4"),
    ("v1.2.3.4", "v1.2.3.4"),
    ("version 2.3.4.5", "version 2.3.4.5"),
    ("V1.2.3.4.", "V1.2.3.4."),
    ("v1.1.20", "v1.1.20"),                       # 三段版本号
    # 非合法 IP 形态（五段 / 某段 >255）占位保护，不产出半截掩码
    ("v 10.0.0.1234", "v 10.0.0.1234"),
    ("version 65535.65535.65535.65535", "version 65535.65535.65535.65535"),
    # host. 点号紧贴：后顾只排数字，点号不能挡住 IP
    ("host.10.0.0.1", "host.10.0.x.x"),
    ("host.10.0.0.1.", "host.10.0.x.x."),
    # 长数字串 / 尾随句点 / 正常地址 / 监听 / 回环 / 全数字 IPv6 / 时间
    ("10.0.0.1.2", "10.0.x.x.2"),
    ("1.2.3.4.5", "1.2.x.x.5"),
    ("10.0.0.1", "10.0.x.x"),
    ("host 10.0.0.1.", "host 10.0.x.x."),
    ("0.0.0.0", "0.0.0.0"),
    ("127.0.0.1", "127.0.0.1"),
    ("监听地址 0.0.0.0:8888 → 127.0.0.1:8899",
     "监听地址 0.0.0.0:8888 → 127.0.0.1:8899"),
    ("ip 1111:2222:3333:4444:5555:6666:7777:8888", "ip 1111:****"),
    ("14:44:18", "14:44:18"),
])
def test_redact_n1_version_prefix_does_not_leak_real_ip(raw, want):
    assert R.redact_text(raw) == want


def test_redact_n1_leak_samples_never_contain_full_host():
    """隐私断言独立于掩码格式：完整末两段不得出现在外发文本里。"""
    for raw in ("v 10.0.0.1", "V 10.0.0.1", "version 10.0.0.1.2",
                "版本 10.0.0.1", "v 192.168.1.100", "version 172.16.0.1",
                "host.10.0.0.1", "host 10.0.0.1."):
        out = R.redact_text(raw)
        assert ".0.1" not in out and ".1.100" not in out and ".0.0.1" not in out, (raw, out)


def test_redact_n1_sentinel_with_real_ip_prefix():
    """原文自带旧哨兵串时既要防碰撞，也不能顺手放过前缀后面的真实 IP。"""
    raw = "v 10.0.0.1 \x00VER_0\x00"
    assert R.redact_text(raw) == "v 10.0.x.x \x00VER_0\x00"


def test_empty_run_summary_has_no_zero_rows():
    """引擎给的是稠密快照（10 类全 0），报告不能把十行 0 值印出来。"""
    p = base_payload(fault_counts_full=dict.fromkeys(ALL_TYPES, 0))
    text = R.build(p, SPECS, NOTES, generated_at="t")
    section = _summary_section(text)
    assert "本次运行没有记录到事件" in section
    assert "| 0 |" not in section


def test_summary_only_lists_types_that_happened():
    full = dict.fromkeys(ALL_TYPES, 0)
    full["disconnect"] = 3
    p = base_payload(fault_counts_full=full)
    section = _summary_section(R.build(p, SPECS, NOTES, generated_at="t"))
    assert "| 模拟断连 | 3 |" in section
    assert "DNS 故障" not in section
    assert "| 0 |" not in section


def test_closed_loop_timeline_not_truncated_by_recent_30():
    """闭环触发单独成节、按发生顺序呈现，不受「最近事件 30 条」上限截断。"""
    import report_gen as RG
    evs = [{"t": "10:00:0%d" % i, "type": "config", "msg": "配置变更 %d" % i}
           for i in range(40)]
    evs.append({"t": "10:01:00", "type": "config",
                "msg": "闭环触发：rtt_ms >= 300（实测 412）→ next"})
    # payload 的 events 是「最新在前」；这里手动倒序模拟 status_payload 输出
    evs = list(reversed(evs))
    cl = RG.closed_loop_events(evs)
    assert len(cl) == 1 and "rtt_ms" in cl[0]["msg"]
    payload = {"events": evs, "stats": {"total": 0}}
    text = RG.build(payload)
    assert "### 闭环触发时间线" in text
    assert "闭环触发：rtt_ms \\>= 300（实测 412）→ next" in text
    # 这条闭环触发在 events 里排第 41 位（最新在前），不会出现在「最近事件（最多 30 条）」
    recent = text.split("最近事件（最多 30 条，最新在上）：", 1)[1].split("### 闭环触发时间线", 1)[0]
    assert "rtt_ms >= 300" not in recent


def test_closed_loop_timeline_prefers_structured_records_and_session_filter():
    """报告优先用快照 closed_loop_events 结构化字段（不靠中文文案），且按会话过滤。"""
    import report_gen as RG
    recs = [
        {"t": "10:00:01", "session_id": 7, "metric": "jitter_ms", "op": ">=",
         "threshold": 50, "value": 88.5, "action": "next", "samples": 4},
        {"t": "10:00:05", "session_id": 99, "metric": "rtt_ms", "op": ">=",
         "threshold": 300, "value": 500, "action": "stop", "samples": 6},
        {"t": "10:00:09", "session_id": 7, "metric": "throughput_kbps", "op": "<=",
         "threshold": 100, "value": 42, "action": "stop", "samples": 8},
    ]
    # 文案改掉也不影响结构化时间线（记录自带字段而非 msg）
    payload = {"events": [], "closed_loop_events": recs, "stats": {"total": 0}}
    text = RG.build(payload)
    sec = text.split("### 闭环触发时间线", 1)[1]
    assert "共 3 次" in sec and "jitter_ms" in sec and "42" in sec

    # 带会话 event_base 的快照只展示本次会话触发
    payload2 = dict(payload, session={"seq": 7, "event_base": True})
    text2 = RG.build(payload2)
    sec2 = text2.split("### 闭环触发时间线", 1)[1]
    assert "jitter_ms" in sec2 and "共 2 次" in sec2 and "rtt_ms" not in sec2
