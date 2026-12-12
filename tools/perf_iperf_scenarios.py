# -*- coding: utf-8 -*-
"""perf_iperf 的场景表与偏差曲线表（纯数据，无逻辑）。

从 `perf_iperf.py` 外提出来的原因：这三张表 + 一段 UDP 口径说明占了原文件
开头附近近 50 行，而它们只在 `main()` 里被消费，与测量逻辑（`_Engine` /
`_Tunnel` / `_quality` / `_extract`）没有耦合。分开后改场景表不必翻 900 行。

**改这里的任何一行都会改变 `perf_iperf` 的测量覆盖面**，属于产品口径变更，
不只是代码风格调整 —— 归档数据（`tests/perf/archive/`）里的场景名要能对上。
"""
# 场景表：key -> (是否经代理, 并发数, UDP, 设定带宽 kbps)
SCENARIOS = {
    "direct_p1":        (False, 1, False, 0),
    "direct_p4":        (False, 4, False, 0),
    "direct_p8":        (False, 8, False, 0),
    "direct_udp":       (False, 1, True, 10000),
    "weaknet_p1":       (True, 1, False, 8000),
    "weaknet_p4":       (True, 4, False, 8000),
    "weaknet_p8":       (True, 8, False, 8000),
    "weaknet_p1_rev":   (True, 1, False, 8000),     # -R：反向（下行）也过闸
}

# UDP 数据报不会走 HTTP CONNECT 隧道：隧道只转发裸 TCP 字节流，而 iperf3
# 的 -u 是在控制连接之外另发 UDP 流。这不是脚本缺陷，是产品架构边界 ——
# Windows 侧是「应用层 TCP 代理」，UDP 承载只在 Android VpnService 的 TUN 里
# （见 docs/precision.md §1/§3）。因此 UDP 抖动/丢包真值只能做直连对照，
# 不能声称测到了「经 WeakNet 的 UDP」。自检时实测 weaknet_udp 两轮全 timeout。
UDP_VIA_PROXY = "不支持：Windows 侧为 TCP 应用层代理，UDP 数据报不经 CONNECT 隧道"

CURVE_KBPS = [500, 1000, 4000, 8000, 20000, 50000]

# 偏差曲线覆盖「延迟 / 丢包 / 带宽」三个维度，而不只是带宽。
# 下面两张表分别是「高延迟 + 低带宽」组合与丢包（停顿）组合。
# 每项 = (标签, 剖面增量, 设定带宽 kbps)；剖面增量会并入 up/down 双向。
CURVE_LATENCY = [
    ("lat200_kbps500",   {"latency_ms": 200}, 500),
    ("lat200_kbps1000",  {"latency_ms": 200}, 1000),
    ("lat200_kbps4000",  {"latency_ms": 200}, 4000),
    ("lat400_kbps1000",  {"latency_ms": 400}, 1000),
]
CURVE_LOSS = [
    ("loss5_stall100_kbps8000",  {"loss_pct": 5,  "stall_ms": 100}, 8000),
    ("loss10_stall200_kbps8000", {"loss_pct": 10, "stall_ms": 200}, 8000),
    ("loss5_stall100_kbps1000",  {"loss_pct": 5,  "stall_ms": 100}, 1000),
]
