# -*- coding: utf-8 -*-
"""report_gen 回调用例共享的 payload 构造器与常量。

从 `tests/test_report_gen.py` 原样搬出，函数体未改。
"""
import report_gen as R


def base_payload(**over):
    p = {
        "version": "1.1.19", "build": 129, "spec_hash": "9990e03d",
        "profile": {"name": "直连（不限制）"}, "preset_key": "direct",
        "limit_on": False, "gate_open": True, "sysproxy": False,
        "listen": {"host": "127.0.0.1", "port": 8888},
        "scope": {"mode": "all", "list": []},
        "stats": {"total": 0, "active": 0, "up": 0, "down": 0,
                  "bypass": 0, "uptime": 0},
        "events": [],
    }
    p.update(over)
    return p

SPECS = [
    {"key": "latency_down_ms", "label": "下行延迟", "unit": "ms", "default": 0},
    {"key": "down_kbps", "label": "下行带宽", "unit": "kbps", "default": 0},
    {"key": "loss_pct", "label": "丢包率", "unit": "%", "default": 0},
]

NOTES = {
    "latency_down_ms": "给服务器 → 本机方向每块数据加的固定延迟。",
    "down_kbps": "下行带宽上限。",
}

ALL_TYPES = ("disconnect", "dns", "timeout", "reject", "flap",
             "config", "connect", "error", "idle", "share")

def _summary_section(text):
    return text.split("## 事件汇总", 1)[1].split("\n## ", 1)[0]

def _payload_with_session(total, faults=None):
    """构造一份带会话基线的快照：stats 是引擎累计，session 是本次增量。"""
    return {
        "version": "1.1.20",
        "build": 130,
        "stats": {"total": 12, "active": 0, "up": 1000, "down": 2000,
                  "bypass": 0, "uptime": 900},
        "session": {"seq": 3, "started_at": 1700000000, "elapsed": 20,
                    "total": total, "up": 300, "down": 400, "bypass": 0,
                    "faults": faults or dict.fromkeys(R.FAULT_TYPES, 0)},
        "limit_on": True,
        "profile": {"name": "4G LTE"},
        "last_profile": {"name": "4G LTE"},
        "events": [],
    }
