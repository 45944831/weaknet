# -*- coding: utf-8 -*-
"""L4 后台循环：抖动（flap_loop）与空闲连接回收（idle_reap_loop）。

从 weaknet.py 拆出，调用点全在门面循环装配处。跨模块符号用
`import wn_x as X` + `X.name`，保证 setattr 打到归属模块时生效。

打桩：`TUNNEL_IDLE_SEC` / `IDLE_REAP_INTERVAL` 的调用点在本模块内，
测试必须 `setattr(wn_loops, ...)` 而不是打门面 —— 后者只改副本，
`idle_reap_loop` 读的是本模块全局，补丁完全无效。
"""
import asyncio
import time

import wn_state as S
from wn_scope import log_event

G = S.G

async def flap_loop():
    try:
        while G.profile["flap_sec"] > 0:
            await asyncio.sleep(G.profile["flap_sec"])
            if G.profile["flap_sec"] <= 0:
                break
            G.gate_open = False
            log_event("flap", f"网络切换：全部连接中断 {G.profile['flap_blackout_sec']}s")
            # 未接管（bypass）连接虽然也登记进 G.active，但承诺是「不受弱网影响」。
            # 按 ConnCtx 逐个筛，只掐真正被我们接管的那批。
            for ctx in list(G.contexts):
                # 未判定完的（卡在进程名反查的 await 上）先放过，
                # 它可能是直通连接；真被接管的话后面的黑窗入口检查会拒掉它。
                if ctx.bypass_pending or ctx.bypassed:
                    continue
                ctx.abort_all()
            await asyncio.sleep(G.profile["flap_blackout_sec"])
            G.gate_open = True
            log_event("flap", "网络恢复")
    except asyncio.CancelledError:
        G.gate_open = True
        raise


# --------------------------------------------------------------------------
# 空闲连接回收
# --------------------------------------------------------------------------

# 超过这么久没有任何数据流动的连接就拆掉。要远大于正常 keep-alive 空闲
# （浏览器一般 <60s），免得误杀长轮询 / WebSocket / 挂起下载。
TUNNEL_IDLE_SEC = 600
# 多久扫一次。和 TUNNEL_IDLE_SEC 分开：扫描本身很便宜（遍历一个 dict），
# 但真拆连接的时机精度由它决定，测试里把它压到 1s 才能快速观测回收行为。
IDLE_REAP_INTERVAL = 60


async def idle_reap_loop():
    """定期回收「双方都不说话」的连接。

    没有这个机制时：客户端发个请求行就晾着（请求头读取无超时），或 CONNECT 隧道
    建好后双方都不发数据 —— 这些连接会一直挂着，占 ctx/writer/G.active 条目，
    Android 端有 300s cleanup，Windows 端原来没有对应物。
    """
    while True:
        await asyncio.sleep(IDLE_REAP_INTERVAL)
        now = time.monotonic()
        for ctx in list(G.contexts):
            try:
                if now - ctx.last_active > TUNNEL_IDLE_SEC:
                    log_event("idle", f"空闲超时，断开：{ctx.label}")
                    ctx.abort_all()
            except Exception:
                pass
