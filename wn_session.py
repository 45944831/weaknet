"""Session lifecycle and immutable stop snapshots; engine-loop owned."""
import time
from wn_state import G
from wn_scope import _CUM_FAULT_TYPES, log_event

FAULT_EVENT_TYPES = _CUM_FAULT_TYPES
# Android ReportGen.summarizeEvents 拿到 fault_counts_full 后是「全量整体替换」，
# 不是只取关心的五类。这里也按全类型出快照（至少含 config/connect/error），
# 否则 Android 报告里的其他事件计数会被这份五类快照抹成 0。
ALL_EVENT_TYPES = FAULT_EVENT_TYPES + ("config", "connect", "error", "idle", "share")


def full_fault_counts():
    """按类型汇总事件计数，供报告使用。

    故障类（disconnect/dns/timeout/reject/flap）取**累计计数**：事件环形缓冲
    只有 300 条，长测时早期的故障会被后续连接/错误事件挤出去，从环形缓冲重算
    会漏报。其余类型（config/connect/error…）没有独立累计器，仍按环形缓冲算。
    """
    counts = dict.fromkeys(ALL_EVENT_TYPES, 0)
    for e in G.events:
        t = e.get("type") if isinstance(e, dict) else None
        if t is None:              # 与 report_gen.summarize_events 的 '?' 口径一致
            t = "?"
        counts[t] = counts.get(t, 0) + 1
    for k in _CUM_FAULT_TYPES:
        counts[k] = G.fault_cum.get(k, 0)
    return counts


def ensure_test_session():
    """确保当前有一次测试会话：没有就开一次，已在测试中则保持原基线。

    两个调用点（set_profile 与 set_limit）都可能先看到「开启」，用 test_open
    去重，避免同一次开启被记成两个会话、把基线打成刚开的那一瞬间。
    """
    if G.test_open:
        return
    G.test_open = True
    begin_test_session()


def begin_test_session():
    """开启一次测试会话：给累计计数打基线，报告只统「本次」的增量。

    调用点只有一处（set_profile 里从「未开启」变为「开启」），所以同一次测试
    中途切场景不会重置基线 —— 切场景仍属于同一次测试。
    """
    G.test_seq += 1
    G.test_open = True
    G.test_final = None
    G.test_scenes = []
    G.test_participants = set()
    G.test_event_base = G.event_seq
    G.test_started_at = time.time()
    G.test_started_mono = time.monotonic()
    G.test_base = {"total": G.conns_total, "up": G.bytes_up,
                   "down": G.bytes_down, "bypass": G.bytes_bypass}
    G.test_fault_base = dict(G.fault_cum)
    G.test_metrics_base = {k: dict(v) for k, v in G.metrics.items()}
    log_event("config", "测试会话 #%d 开始（报告只统计本次增量）" % G.test_seq)


def record_test_scene(prof, key):
    if not G.test_open:
        return
    row = {"key": key, "name": prof.get("name", key), "profile": dict(prof),
           "elapsed_ms": int((time.monotonic() - G.test_started_mono) * 1000)}
    if not G.test_scenes or G.test_scenes[-1]["profile"] != row["profile"]:
        G.test_scenes.append(row)


def end_test_session():
    """按停止时刻封账；尚未完成的本地写出属于截止时刻之后。"""
    if G.test_open:
        G.test_final = test_session_payload()
        G.test_final.update(state="closed", ended_at=int(time.time()))
        G.test_open = False


def test_session_payload():
    """本次测试的增量快照；还没开始过测试时返回 None（老报告逻辑兜底）。"""
    if G.test_seq <= 0:
        return None
    from copy import deepcopy
    if not G.test_open and G.test_final is not None:
        return deepcopy(G.test_final)
    base = G.test_base if isinstance(G.test_base, dict) else {}
    fbase = G.test_fault_base if isinstance(G.test_fault_base, dict) else {}

    def _delta(cur, key):
        try:
            return max(0, int(cur) - int(base.get(key, 0) or 0))
        except (TypeError, ValueError):
            return 0

    faults = {}
    for k in _CUM_FAULT_TYPES:
        try:
            faults[k] = max(0, int(G.fault_cum.get(k, 0)) - int(fbase.get(k, 0) or 0))
        except (TypeError, ValueError):
            faults[k] = 0
    started = float(G.test_started_at or 0)
    return {
        "seq": G.test_seq,
        "started_at": int(started),
        "elapsed": max(0, int(time.monotonic() - G.test_started_mono)) if started else 0,
        "state": "running" if G.test_open else "closed",
        "cutoff_policy": "stop_instant",
        "participants": len(G.test_participants),
        "scenes": deepcopy(G.test_scenes),
        "event_base": G.test_event_base,
        "metrics": {stage: {d: max(0, n - G.test_metrics_base.get(stage, {}).get(d, 0))
                            for d, n in counts.items()}
                    for stage, counts in G.metrics.items()},
        "total": _delta(G.conns_total, "total"),
        "active": G.conns_active,
        "up": _delta(G.bytes_up, "up"),
        "down": _delta(G.bytes_down, "down"),
        "bypass": _delta(G.bytes_bypass, "bypass"),
        "faults": faults,
    }


