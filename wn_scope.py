# -*- coding: utf-8 -*-
"""接管范围判定 + 事件环（原 `weaknet.py` 的 L1 块）。

**依赖方向**：`wn_base`（`_sink_write` 日志统一入口）+ `wn_state`（`G`），
不 import `weaknet`。任何模块都能直接调 `log_event` / `nap`，既不会形成反向
import，也不会把门面拖进循环依赖：

    wn_base → wn_state → wn_scope → weaknet

**为什么这三件事在同一块**：`nap` 的唤醒条件（`G.gen` 递增）与 `log_event` 的
事件序号（`G.event_seq`）同属「一次参数切换」这同一个事件环 —— 切场景时
`select_scene` 递增 `gen` 唤醒挂起的连接，紧接着由调用方记一条 event；而
`scope_hit` 读的 `G.scope_mode/scope_list` 正是 `set_scope` 写的同一组状态。

**打桩注意**：测试里 `setattr(W, "log_event", ...)` 打的是**门面**名字。原先
在 `weaknet.py` 内部发起的调用查的是模块全局，改门面仍生效；但本模块内部
发起的调用只认本模块的全局 —— 以后要拦本模块自身的调用，`weaknet` 与
`wn_scope` 两边都得打（`_t_split_ready` 的 S6/S8 只管 `setattr` 形式）。
"""
import asyncio
import time

from wn_base import _sink_write
from wn_state import G

__all__ = ["scope_hit", "set_scope", "_CUM_FAULT_TYPES", "log_event", "nap"]


def scope_hit(pname):
    """判断某个进程是否在接管范围内。
    pname 为 None（反查不到进程名）时的策略：
      - only 模式：不接管（用户明确指定了名单，查不到就不该算进去）
      - exclude 模式：接管（只排除明确列出的，查不到的一律照常接管）"""
    mode = G.scope_mode
    if mode == "all":
        return True
    if pname is None:
        return mode == "exclude"
    in_list = pname in G.scope_list
    return in_list if mode == "only" else (not in_list)


def set_scope(mode, names):
    """更新接管范围。返回规范化后的 (mode, list)。"""
    if mode not in ("all", "only", "exclude"):
        mode = "all"
    lst = []
    for n in (names or []):
        n = str(n).strip().lower()
        if n and n not in lst:
            lst.append(n)
    G.scope_mode = mode
    G.scope_list = lst
    return G.scope_mode, G.scope_list


# 会被累计计数的故障类型（与 report_gen.FAULT_TYPES 对齐）。
# 放在 log_event 之前定义：它要在每条事件落库时就累加，不能等报告阶段
# 再从 300 条环形缓冲重算——长测时早期故障会被后来的连接事件挤掉。
_CUM_FAULT_TYPES = ("disconnect", "dns", "timeout", "reject", "flap")


def log_event(etype, msg):
    """记一条事件：进内存 deque（GUI/接口实时看）+ 缓冲日志（落盘，事后排查用）"""
    G.event_seq += 1
    G.events.append({"seq": G.event_seq, "t": time.strftime("%H:%M:%S"),
                     "session_id": G.test_seq if G.test_open else None,
                     "type": etype, "msg": msg})
    if etype in _CUM_FAULT_TYPES:
        G.fault_cum[etype] = G.fault_cum.get(etype, 0) + 1
    try:
        # 走 wn_base 的统一入口：日志层下沉后，这里若自己读写 weaknet 的
        # _LOG_SINK，就会与 log() 的 sink 变成两个缓冲区写同一文件。
        _sink_write("[" + etype + "] " + msg)
    except Exception:
        pass


async def nap(seconds, gen):
    """可被「切换场景 / 停止模拟」立即打断的 sleep。
    返回 True 表示被参数切换打断（调用方应立即按新参数继续）。

    这里等满 remain 而不是每 0.25s 轮询一次：唯一的 gen 递增点
    （select_scene）紧接着就会 G.wake.set()，事件本身就把挂起的连接唤醒了，
    轮询帽纯属空转 —— 100 个黑洞连接挂 600s 时，它每秒白醒 400 次。
    """
    if G.gen != gen:
        return True
    end = time.monotonic() + max(0.0, seconds)
    while True:
        if G.gen != gen:
            return True
        remain = end - time.monotonic()
        if remain <= 0:
            return False
        w = G.wake
        if w is None:                       # 服务尚未初始化，退化为普通 sleep
            await asyncio.sleep(remain)
            continue
        try:
            await asyncio.wait_for(w.wait(), timeout=remain)
        except (asyncio.TimeoutError, TimeoutError):
            continue
        except Exception:
            await asyncio.sleep(remain)
