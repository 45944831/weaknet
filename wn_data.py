# -*- coding: utf-8 -*-
"""L3 数据面：限速令牌桶、连接上下文、延迟线、双向管道与隧道。

职责
----
* `Bucket`      —— 令牌桶限速（速率随场景实时变化，桶容量 = 0.25 秒配额）
* `ConnCtx`     —— 单连接上下文（当前参数档、已转发字节、延迟线、存活时间）
* `DelayLine`   —— 延迟注入队列（按方向排队，支持中途 abort）
* `pipe` / `run_tunnel` —— 双向转发与 CONNECT 隧道
* `_count_bytes` / `_latency_delay` —— 计量与延迟取样

边界
----
本模块**只有数据面**，不含协议解析（在 `wn_http`）与路由（在门面）。
依赖方向：`wn_conf / wn_spec / wn_state / wn_scope → wn_data`，反向没有边。
本文件不 import `weaknet`。

搬出前的打桩语义（重要）
----------------------
`DelayLine` / `pipe` / `task_failed` 三个符号在测试里被 `monkeypatch.setattr`
替换过。搬到这里之后，**补丁必须打到本模块**（`import wn_data as D`），
打门面 `W` 只改门面的副本，`pipe()` 内部读的是本模块全局 → 测试假绿。
见 `tests/_engine_modules.PATCHED`。
"""
import asyncio
import itertools
import math
import random
import time

from wn_conf import BITS_PER_KBPS
from wn_scope import log_event, nap
from wn_spec import LossState, loss_rate, reorder_extra_delay
from wn_state import G


# --------------------------------------------------------------------------
# 限速令牌桶
# --------------------------------------------------------------------------

class Bucket:
    """令牌桶。速率随当前场景实时变化（切场景/停止后已在途的连接也会立即跟上）

    桶容量（允许的最大突发）取 BURST_SEC 秒的配额。不能给到 1 秒：桶是全局共享的，
    空闲一段时间后会攒满，一个 4MB 的下载能一口气吃掉整秒配额冲出去，
    测出来的速率就变成设定值的两倍多 —— 看着像限速失效。真实链路也不会这样，
    TCP 自己的初始突发也就几十 KB。
    """
    __slots__ = ("rate", "tokens", "last", "lock", "kbps")
    BURST_SEC = 0.25

    def __init__(self, kbps=0):
        self.rate = 0.0
        self.tokens = 0.0
        self.last = time.monotonic()
        self.lock = asyncio.Lock()
        self.kbps = -1
        self.sync(kbps)

    def sync(self, kbps):
        """按当前场景带宽更新速率（0 = 不限）"""
        if kbps == self.kbps:
            return
        self.kbps = kbps
        self.rate = kbps * BITS_PER_KBPS / 8.0 if kbps else 0.0   # kbps → B/s
        self.tokens = min(self.tokens, self.cap()) if self.rate else 0.0

    def cap(self):
        return self.rate * self.BURST_SEC if self.rate else 0.0

    async def consume(self, n):
        """按字节消耗令牌。注意：单次数据量可能远大于 1 秒的配额（例如 2G 下读取
        64KB），必须分多次扣减，否则 'tokens >= n' 永不成立会死循环。

        睡眠必须在锁外：asyncio.Lock 不像 Java 监视器那样在等待时释放，
        在锁里 sleep 会让其他连接的 consume 全部堵住（慢档位下尤其明显），
        用户点「停止」时排队的连接也要等当前睡眠者醒来才能看到 rate == 0。
        锁内只做「补 token + 预扣」，预扣语义保留 —— 并发总速率不超标靠的就是它。
        """
        if not self.rate:
            return
        remain = n
        while remain > 0:
            async with self.lock:
                if not self.rate:
                    # 限速被取消（切换直连 / 停止模拟）：立刻放行
                    self.tokens = 0.0
                    return
                now = time.monotonic()
                # 令牌上限 = 桶容量（短暂突发可以，攒到整秒不行）
                self.tokens = min(self.tokens + (now - self.last) * self.rate, self.cap())
                self.last = now
                take = min(remain, self.tokens)
                if take > 0:
                    self.tokens -= take
                    remain -= take
                    if remain <= 0:
                        return
                # 还要等剩下的字节补齐，单次最多等 0.25s，避免长时间独占
                wait_s = remain / self.rate
            await asyncio.sleep(min(max(wait_s, 0.001), 0.25))


# --------------------------------------------------------------------------
# 连接上下文
# --------------------------------------------------------------------------

class Abort(Exception):
    """连接被主动掐断"""


def abort_writer(w):
    try:
        w.transport.abort()
    except Exception:
        pass
    try:
        w.close()
    except Exception:
        pass


class ConnCtx:
    _ids = itertools.count(1)

    def __init__(self, label="?"):
        self.metric_id = next(self._ids)
        self.label = label
        self.writers = []
        self.fixed = False     # True = 直通连接：参数固定，不随场景切换变化
        self.bypassed = False  # True = 未接管（直通）：flap 断网不掐它
        # 出生时还没做完进程名反查（那里有 await），此时既不能算「接管」
        # 也不能算「直通」。flap 黑窗必须跳过未判定的 ctx，否则会把马上要被
        # 判为直通的连接误掐掉。handle_proxy 判定完成后置 False。
        self.bypass_pending = True
        self.prof = None       # fixed 时使用的固定 profile（BYPASS_PROFILE）
        # 按目标主机/端口匹配的规则 profile（P1-5）。只在本连接出生时选定，
        # 不追杀在途连接；None 表示跟随全局 G.profile。
        self.prof_override = None
        self.last_active = time.monotonic()   # 最后一次有数据流动，供空闲回收
        # 一出生就登记：否则「请求头读到一半就晾着」的连接在 register() 之前
        # 不存在于 G.contexts，空闲回收看不见它，30s 头超时到了也不会被关掉。
        G.contexts.add(self)

    def touch(self):
        self.last_active = time.monotonic()

    def register(self, w):
        if w not in self.writers:      # 同一 writer 可能被客户端侧/上游侧各登记一次
            self.writers.append(w)
        G.active.add(w)
        G.contexts.add(self)

    def unregister(self, w):
        """重连时摘除旧的上游 writer。

        keep-alive 会多次重连，只 register 不摘除的话 ctx.writers / G.active
        会一直累积已死的 writer，直到连接结束才 cleanup —— 长时间打开的
        浏览器页面能让这个列表涨到几十项。
        """
        if w in self.writers:
            self.writers.remove(w)
        G.active.discard(w)

    def abort_all(self):
        for w in self.writers:
            G.active.discard(w)
            abort_writer(w)
        # 已经拆了就别再占着回收集合：否则空闲回收会每 60s 反复 abort 同一批死连接
        G.contexts.discard(self)

    def cleanup(self):
        for w in self.writers:
            G.active.discard(w)
            try:
                w.close()
            except Exception:
                pass
        G.contexts.discard(self)


def _latency_delay(prof, direction):
    base = prof["latency_up_ms"] if direction == "up" else prof["latency_down_ms"]
    jit = prof["jitter_ms"]
    # 长尾抖动：默认 0%，走下面的均匀分布，与旧行为逐位一致。
    # 大于 0 时按概率用指数分布再追加一段正向延迟 —— 真实链路的抖动是重尾的，
    # 均匀模型只能产生「有界的小幅忽快忽慢」，做不出偶发的超大延迟尖峰。
    try:
        tail = min(1.0, max(0.0, float(prof.get("jitter_tail_pct") or 0) / 100.0))
    except (TypeError, ValueError):
        tail = 0.0
    if tail > 0 and random.random() < tail:
        extra = -math.log(1.0 - random.random()) * (max(jit, 1.0) if jit > 0 else 1.0)
        return (base + extra) / 1000.0
    if base <= 0:
        # 没有基础延迟时，「抖动」只能表现为 0~jit 的正向离散（不存在负延迟）
        return (random.uniform(0, jit) / 1000.0) if jit > 0 else 0.0
    # 抖动幅度不能超过基础延迟：base + (-jit) 会算出负延迟，而物理上不存在「比 0 还快」。
    # 旧实现直接 max(0, ...) 压成 0，于是 jitter > base 时会有一批包变成零延迟
    # （比直连还快，实测占 10%），同时把均值抬高（160ms 的场景均值到 198ms）。
    # 把幅度夹到 base 后：分布落在 [0, 2·base]，均值仍等于 base，零延迟只剩测度 0 的端点。
    jit = min(jit, base)
    return max(0.0, (base + random.uniform(-jit, jit)) / 1000.0)


class DelayLine:
    """延迟投递队列：把「延迟」和「带宽」解耦。

    最省事的写法是在转发每块数据前 sleep 一下，但那样同一时刻只有一块数据在途，
    吞吐会退化成「1 块 / RTT」——64KB 的块配 700ms 延迟只剩 0.7Mbps，而真实弱网
    是靠拥塞窗口让多个包同时在途的。所以这里改成：数据块按到期时间入队，由独立的
    投递协程按期写出，读端立刻回去读下一块。

    队列有上限，积压满了就卡住读端，压力沿 TCP 窗口传回发送方，不会把内存撑爆。
    投递等待用的是可打断的 nap()：点了停止 / 切场景，积压的数据立刻放行。
    """

    MAX_BLOCKS = 64             # 在途块数上限（64KB × 64 ≈ 4MB），兼作背压阈值

    # 被「乱序」押住的块最多等这么久。没有这个上限，一段数据的最后一块如果
    # 正好命中乱序，就再也等不到「下一块」来把它放出去 —— 表现为响应尾部
    # 永远不返回（连接挂着、界面转圈），是比乱序本身严重得多的问题。
    HOLD_SEC = 0.04

    __slots__ = ("writer", "q", "task", "pending", "label", "dead",
                 "_held", "_held_task", "failure")

    def __init__(self, writer, label=""):
        self.writer = writer
        self.q = asyncio.Queue(maxsize=self.MAX_BLOCKS)
        self.task = None
        self.pending = 0
        self.label = label
        self.dead = False       # 投递协程已退出：此后 submit 直接丢弃，绝不再阻塞
        self.failure = None     # 后台失败必须传给收尾方，不能伪装成正常 EOF
        self._held = None       # 被乱序押住的一块：(data, delay, gen)
        self._held_task = None  # 押住超时的兜底定时器

    def start(self):
        self.task = asyncio.create_task(self._run())
        return self

    def _idle(self):
        """没有「排在自己前面、但还没真正写出」的数据 —— 此时才配走零延迟快路径"""
        return self.pending == 0 and self.q.empty() and self._held is None

    def _peer_alive(self):
        """写目标是否已经不可写。

        asyncio 的 transport 在连接丢失后并不禁止 `write()`：它把数据静默丢掉，
        并在累计超过 LOG_THRESHOLD_FOR_CONNLOST_WRITES 后每调用一次就打一条
        `socket.send() raised exception.` 警告。iperf3 / 下载客户端提前断开时，
        投递协程若不管，会对着死连接把整个积压队列空转完 —— 实测一轮 20s 的
        测量能刷出上百条警告，同时白占限速桶和 CPU。

        `write_eof()`（半关闭）在 Windows proactor / selector 上都只做
        `shutdown(SHUT_WR)`，不会置 `_closing`，所以这里不会误伤「一端发完
        FIN、另一端还要继续回数据」的正常场景；只有 close()/abort()/连接被
        RST 触发的 _force_close() 才会置 _closing 并累加 _conn_lost。

        测试替身（tests/test_unit_delayline.py 的 _Writer）没有这两个属性，
        此时按「可写」处理，保持原有单测语义。
        """
        w = self.writer
        closing = getattr(w, "is_closing", None)
        if closing is not None:
            try:
                if closing():
                    return False
            except Exception:
                return False
        t = getattr(w, "transport", None)
        if t is not None and getattr(t, "_conn_lost", 0):
            return False
        return True

    async def _flush(self, data):
        """写出一块，然后等 drain。

        这里曾经改成「写缓冲超过 DRAIN_HIGH 才 drain」，理由是每块 drain() 会多
        一次协程调度。受控 A/B 实测没有收益（8000 / 50000 kbps 两档交替顺序：
        −1.52% / +0.43%，64MB 环回 B/A=1.000×），而 drain() 在缓冲没堆积时本来就
        立即返回 —— 省下的调度开销小到测不出来，反而多了一次
        get_write_buffer_size() 与一个分支。证据不支持就退回无条件 drain：
        语义更简单，背压行为也和 asyncio 文档一致。
        """
        if not self._peer_alive():
            self._discard(len(data))
            raise ConnectionError("writer already closed")
        self.writer.write(data)
        await self.writer.drain()

    def _discard(self, n):
        callback = getattr(self.writer, "discard", None)
        if callback is not None:
            callback(n)

    def _drain(self):
        """丢弃排队中的数据并把 pending 归零计数。

        队列满时生产者阻塞在 q.put 上；get_nowait 会唤醒等待中的 putter，
        所以「消费者退出后生产者永久挂起」这条路在这里被拆掉。
        """
        self._drop_held()
        while True:
            try:
                item = self.q.get_nowait()
            except asyncio.QueueEmpty:
                return
            if item is not None:
                self.pending = max(0, self.pending - len(item[0]))
                self._discard(len(item[0]))

    # ------------------------------------------------------------------ 乱序
    #
    # 乱序为什么不复用抖动：抖动只改「到期时间」，而本队列是 FIFO，写出顺序
    # 永远等于入队顺序 —— 抖动再大也只会让所有块一起晚，产生不了乱序。
    # 真正要换顺序，只能在入队顺序上动手：把这一块先押住，等下一块入队之后
    # 再把它放出去，于是它排到了下一块后面（相邻交换，深度 1）。
    #
    # 为什么只押一块：TCP 对乱序的容忍是有限度的，深度 1 已经足以触发
    # 重复 ACK / 快速重传；押得越多，越接近「丢包」，反而分不清是哪个问题。

    def _hold(self, data, delay, gen):
        """把这一块押住，等下一块入队时再放行（乱序深度 1）"""
        self.pending += len(data)
        self._held = (data, delay, gen)
        if self._held_task is None or self._held_task.done():
            self._held_task = asyncio.create_task(self._flush_held_later())

    async def _flush_held_later(self):
        """押太久了就自己放出去。

        一段数据只有一块、或后面紧跟 EOF 时，「下一块」永远不会来。没有这条
        兜底，被押住的那块就只能等到连接关闭被丢弃 —— 用户看到的是响应尾部
        丢了，却查不出任何报错。
        """
        try:
            await asyncio.sleep(self.HOLD_SEC)
        except asyncio.CancelledError:
            return
        if self.dead or self._held is None:
            return
        await self._flush_held()

    async def _flush_held(self):
        """把押住的块按原延迟入队（调用方保证「下一块已经排在它前面」）。

        必须 `await q.put` 而不是 `put_nowait`：调用方通常刚把队列填满
        （submit 里的 put 返回时队列正好是满的），此时 put_nowait 必然
        QueueFull。旧实现据此判定「重排块入不了队」，把一条健康连接标死、
        丢掉全部在途数据 —— 队列满只说明要等，不说明出错。
        """
        item = self._held
        if item is None:
            return
        self._held = None
        data, delay, gen = item
        try:
            await self.q.put((data, time.monotonic() + delay, gen))
        except BaseException:
            self.pending = max(0, self.pending - len(data))
            self._discard(len(data))
            raise
        if self.dead:
            # 等待空位期间消费者退出了：这块不会再有人投递，回收计数
            self._drain()

    async def _release_held(self):
        """下一块已入队，把押住的那块放到它后面"""
        if self._held is None:
            return
        t = self._held_task
        self._held_task = None
        if t is not None and not t.done():
            t.cancel()
            self._schedule_reap(t)
        await self._flush_held()

    def _drop_held(self):
        item = self._held
        self._held = None
        t = self._held_task
        self._held_task = None
        if t is not None and not t.done():
            t.cancel()
            self._schedule_reap(t)
        if item is not None:
            self.pending = max(0, self.pending - len(item[0]))
            self._discard(len(item[0]))

    @staticmethod
    def _schedule_reap(t):
        """同步上下文里取消任务后，排队一个独立协程把它「等完」。

        `_mark_dead()` 是同步方法，没法 await；只 cancel 不 await 会留下
        pending Task，事件循环一关就打 `Task was destroyed but it is pending!`。
        这里用 create_task 补上收尸，且不吞掉调用方自己的取消语义。
        """
        if t is None or t.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _swallow():
            try:
                await DelayLine._reap(t)
            except BaseException:
                pass

        loop.create_task(_swallow())

    def _mark_dead(self):
        """所有退出路径的唯一出口：置位、清队列、唤醒生产者、取消投递协程"""
        if self.dead:
            return
        self.dead = True
        self._drain()
        t = self.task
        if t is not None and not t.done() and t is not asyncio.current_task():
            t.cancel()
            self._schedule_reap(t)

    def abort(self):
        """连接已被掐断，积压数据不必再投递。

        必须先 mark_dead 再 cancel：只 cancel 的话，正卡在 q.put 上的生产者
        不会被唤醒，aclose 里那句 put 也就永远等不到空位。
        """
        self._mark_dead()

    async def submit(self, data, delay, gen, reorder=False):
        # 生产端也要检查：消费者死掉后若只靠「submit 直接丢弃」，pipe 仍会
        # 一直从上游读、一路丢到 EOF，限速桶被无意义占用。这里收敛成一次
        # ConnectionError，让 run_tunnel 走 hard_stop 把整条连接拆掉。
        # abort() 必须在 raise 之前，确保卡在满队列 q.put 上的生产者被唤醒。
        # 检查放在 dead 之前：消费者因对端断开而退出时 dead 已置位，也必须
        # 让生产者停下来，而不是继续静默丢弃。
        if not self._peer_alive():
            self._discard(len(data))
            self.abort()
            raise ConnectionError("writer already closed")
        if self.dead:
            self._discard(len(data))
            if self.failure is not None:
                raise self.failure
            return
        if reorder and self._held is None:
            # 押住这一块，等下一块入队后再放出去 —— 于是它排到了下一块后面。
            # 已经在押着的时候不再押第二块：一个槽位就够表达「相邻交换」，
            # 两个槽位会让顺序变得难以推理，收益却接近于零。
            self._hold(data, delay, gen)
            return
        if delay <= 0 and self._idle():
            # 零延迟且无在途数据：直接写。直连档靠这条快路径保持满速，不被队列调度拖慢
            await self._flush(data)
            return
        self.pending += len(data)
        try:
            await self.q.put((data, time.monotonic() + delay, gen))
        except BaseException:
            self.pending = max(0, self.pending - len(data))
            self._discard(len(data))
            raise
        if self.dead:
            # 入队期间消费者退出：本块不会再有人投递，立即回收计数
            self._drain()
            if self.failure is not None:
                raise self.failure
            return
        await self._release_held()

    async def _run(self):
        try:
            while True:
                item = await self.q.get()
                if item is None:                 # 结束哨兵
                    return
                data, due, gen = item
                writing = False
                try:
                    wait = due - time.monotonic()
                    if wait > 0:
                        await nap(wait, gen)
                    writing = True
                    await self._flush(data)
                finally:
                    self.pending = max(0, self.pending - len(data))
                    if not writing:
                        self._discard(len(data))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.failure = exc
        finally:
            # 包括 CancelledError 在内的所有退出路径都要收敛到这里，
            # 否则生产者会卡在满队列的 put 上、aclose 会卡在哨兵 put 上。
            self._mark_dead()

    @staticmethod
    async def _reap(t):
        """取消消费者任务并**等它真正结束**。

        只 `cancel()` 不 `await` 会留下一个 pending 的 Task；事件循环随后一关
        （或 GC 一回收）就打 `Task was destroyed but it is pending!`。iperf3
        `-P 8` 每轮收尾必现，这是连接级任务泄漏而不是无害的日志噪音。
        限时 1s 兜底，避免卡在 drain() 上的消费者把连接拆除流程拖死。
        """
        if t.done():
            return
        t.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(t, return_exceptions=True), 1.0)
        except (asyncio.TimeoutError, TimeoutError):
            return
        except asyncio.CancelledError:
            # 调用方自己正在被取消：不吞掉取消语义，直接向上传播
            raise

    async def aclose(self, timeout=None):
        """排空队列后再返回。

        少了这一步，连接结束时最后几块数据会被丢掉 —— 短连接（HTTP、curl）尤其明显：
        响应尾部还在队列里，读端已经 EOF 返回，对端一个字节都收不到。

        timeout=None 时按积压量估算：慢档位（如电梯 256kbps）下 4MB 积压需要
        125s 才能交付完，用固定 30s 会把响应尾部整段丢掉（下载总是差最后一段）。
        """
        t = self.task
        if t is None:
            return
        self.task = None
        if timeout is None:
            # 64KB 一块、每块至少留 30s 余量；速率信息由 pipe 通过 rate_kbps 传入更准，
            # 这里用保守的块数估算兜底（调用方一般会显式传 timeout）
            timeout = max(30.0, self.pending / 32768.0 + 30.0)
        # 截止时间必须在第一次等待之前定下：收尾先要放行被乱序押住的尾块，
        # 而队列满 + 写端阻塞时那里的 `await q.put` 会一直等空位。旧实现先
        # flush 再算 deadline，超时根本没覆盖这一步 —— 复审 12：写端停在
        # drain()、队列满、有尾块时 aclose(timeout=0.05) 永不返回。
        deadline = time.monotonic() + timeout
        try:
            # 收尾前把被乱序押住的那块排进去：它一直没等到「下一块」，
            # 不主动放行就会随连接关闭被丢掉（响应尾部的最后一块最容易命中）。
            await asyncio.wait_for(self._flush_held(),
                                   timeout=max(0.01, deadline - time.monotonic()))
        except (asyncio.TimeoutError, TimeoutError):
            self._mark_dead()
            await self._reap(t)
            raise TimeoutError("delayed writes did not drain") from None
        except BaseException:
            # 调用方被取消：保住取消语义，同时把队列标记为死、不再有人投递
            self._mark_dead()
            raise
        if self.dead or t.done():
            # 消费者已经没了：没有排空的可能，立刻返回（旧实现在这里会永久阻塞）
            self._drain()
            await self._reap(t)
            if self.failure is not None:
                raise self.failure
            return
        try:
            # 哨兵入队也必须限时：消费者若正好在这期间死掉，put 会一直等空位
            await asyncio.wait_for(self.q.put(None),
                                   timeout=max(0.01, min(15.0, deadline - time.monotonic())))
            await asyncio.wait_for(t, timeout=max(0.01, deadline - time.monotonic()))
        except (asyncio.TimeoutError, TimeoutError):
            self._mark_dead()
            await self._reap(t)
            raise TimeoutError("delayed writes did not drain") from None
        except BaseException:
            # 调用方（pipe）本身正被取消，这里 await 会立刻再抛 CancelledError
            # 并掩盖原异常。_mark_dead() 会用 create_task 排队收尸，既保住取消
            # 语义，也不会留下 pending Task。
            self._mark_dead()
            raise
        if self.failure is not None:
            raise self.failure


# --------------------------------------------------------------------------
# 双向管道：延迟 + 抖动 + 限速 + 丢包卡顿 + 随机断连
# --------------------------------------------------------------------------

from wn_metrics import (  # noqa: F401
    _record_stage,
    MeteredWriter,
    RttTracker,
    write_block,
    _count_bytes,
)

async def pipe(reader, writer, prof, direction, ctx):
    """注意：每块数据都重新读取 G.profile，保证「停止模拟 / 切换场景」对已在途的连接立即生效"""
    # 代数不能在连接建立时捕获一次就不变：那样切场景后新数据块仍带旧 gen，
    # DelayLine._run 里 nap(wait, 旧gen) 见 G.gen 已变就立即放行，延迟/丢包
    # 停顿对新块全部失效（表现为「界面说慢、正文全速」）。改为每次调用
    # nap/dl.submit 时读当代 G.gen：旧块仍按入队时的代数被切场景放行，
    # 新块带当代代数按新参数注入。
    # 下面 rate_key 必须在循环外定义：finally 里要用它估算排空超时。旧实现放在循环体内，
    # 连接若在首次 read() 就 EOF / 抛异常，finally 会触发 UnboundLocalError，
    # 于是 aclose() 根本没机会执行，DelayLine 的投递协程被整体遗弃
    # （iperf3 -P 8 收尾时成片 `Task was destroyed but it is pending!`）。
    rate_key = "up_kbps" if direction == "up" else "down_kbps"
    tracker = getattr(ctx, "_rtt_tracker", None) if not getattr(ctx, "fixed", False) else None
    dl = DelayLine(MeteredWriter(writer, ctx, direction, tracker=tracker), ctx.label).start()
    # 丢包状态按「这条连接 + 这个方向」各一份：突发是时间上相关的，
    # 共用一份会把两条无关连接的丢包串在一起，突发长度也就失真了。
    loss = LossState()
    try:
        while True:
            try:
                data = await reader.read(65536)
            except (ConnectionError, OSError):
                return
            if not data:
                return
            if direction == "up" and tracker is not None:
                # 在限速/丢包/上行延迟注入之前打点，RTT 才包含上行注入延迟
                tracker.up_observed()
            n = len(data)
            ctx.touch()                     # 有数据流动：刷新空闲计时
            _record_stage(ctx, direction, n, "accepted")
            # 直通连接用固定 profile，其余实时跟随 G.profile（切场景后立即生效）；
            # 若这条连接命中了按主机/端口下发的规则，则以规则 profile 为准。
            # 必须用 ctx 而非全局：pipe 是并发的，多条连接同时跑，全局会互相串味。
            prof = ctx.prof if ctx.fixed else (getattr(ctx, "prof_override", None) or G.profile)
            if not ctx.fixed:
                # 全局共享令牌桶：一条链路一份带宽，并发连接分摊而不是各拿一份。
                # 直通连接不参与（否则它会把全局桶的速率刷成 0，等于给所有人解限速）。
                bucket = G.bucket_up if direction == "up" else G.bucket_down
                if bucket is None:                 # 服务未初始化时的兜底
                    bucket = Bucket(prof.get(rate_key, 0))
                else:
                    bucket.sync(prof.get(rate_key, 0))   # 停止/放宽限速后立即恢复全速
                await bucket.consume(n)
            # 丢包 -> 表现为一段时间的传输停顿（TCP 重传效果）。
            # 直通连接不吃任何弱网参数，这里也必须跳过：否则「接管范围」之外的
            # 程序照样会被停住，与「原样直通」的承诺矛盾。
            if not ctx.fixed and loss.hit(loss_rate(prof, direction),
                                          prof.get("loss_burst_len", 1), G.gen,
                                          prof.get("loss_gap_len", 0)):
                G.loss_hits.append(time.monotonic())
                await nap(prof["stall_ms"] / 1000.0 * (0.5 + random.random()), G.gen)
                prof = getattr(ctx, "prof_override", None) or G.profile
            # 随机断连 -> 立即掐断整条连接（两侧 RST/FIN）
            if prof["disconnect_pct"] and random.random() * 100 < prof["disconnect_pct"]:
                log_event("disconnect", "模拟断连：" + ctx.label)
                ctx.abort_all()
                raise Abort()
            # 延迟：每块数据都注入，而不是只在建连时注入一次。
            # 只在建连时等一次的话，HTTP keep-alive / 视频流 / WebSocket 这类
            # 长连接里除了第一个请求，后面的数据全是零延迟，延迟参数等于没设。
            rp = prof.get("reorder_pct", 0) or 0
            # 规则注入的慢响应体：下行每块延迟 slow_body_ms 毫秒（仅规则命中时存在）
            if direction == "down" and not ctx.fixed:
                sbm = prof.get("slow_body_ms", 0)
                if sbm:
                    await nap(sbm / 1000.0, G.gen)
            _record_stage(ctx, direction, n, "scheduled")
            do_reorder = bool(rp) and random.random() * 100 < rp
            delay = _latency_delay(prof, direction)
            if do_reorder:
                delay += reorder_extra_delay(prof)
            await dl.submit(data, delay, G.gen, reorder=do_reorder)
    except Abort:
        dl.abort()
        raise
    finally:
        # 离开前必须排空延迟队列，否则响应尾部的最后几块数据会被丢。
        # 超时必须按「积压字节 / 当前速率」算：固定 30s 在慢档位（256kbps 下
        # 4MB 积压需 125s）会把尾部整段丢掉。直连/未限速时给 30s 兜底即可。
        rate_kbps = prof.get(rate_key, 0) if not ctx.fixed else 0
        if rate_kbps and dl.pending:
            need = dl.pending * 8.0 / (rate_kbps * BITS_PER_KBPS) + 30.0
        else:
            need = 30.0
        await dl.aclose(timeout=max(30.0, min(need, 600.0)))


def task_failed(t):
    """已结束的 pipe task 是否因异常失败；被取消不算失败（那是正常收尾）。

    ``Task.exception()`` 是**返回**异常对象而不是抛出它，只有取消/未完成时
    才会抛 CancelledError / InvalidStateError。以前用 try/except 包住它判断
    失败，导致 pipe 抛 Abort / ConnectionError 时一律被当成正常 EOF。这里
    单独成纯函数，便于无网络单测直接验证三种结束状态。
    """
    if t.cancelled():                 # CancelledError 是 BaseException，必须先判
        return False
    return t.exception() is not None


async def run_tunnel(ctx, c_reader, s_writer, s_reader, c_writer, prof):
    """双向转发。

    一端收到 FIN 只代表「这个方向的数据发完了」：把 FIN 转给对端，另一个方向
    必须继续跑到 EOF。早期实现是 FIRST_COMPLETED 后直接 cancel 另一端，客户端
    一发完请求就半关闭（curl / nc / 带 body 的 POST 都会这样）时响应会被整条
    砍掉——实测 0 字节、2ms 内 EOF，普通 HTTP 转发完全不可用。
    """
    # 隧道闭环 RTT 挂在 ctx 上供两条 pipe 共享（不改 pipe 签名，兼容测试替身）；
    # 出口处恢复原属性，避免污染后续复用同一 ctx 的升级/重入流程。
    _missing = object()
    prev_tracker = getattr(ctx, "_rtt_tracker", _missing)
    tracker = None if getattr(ctx, "fixed", False) else RttTracker()
    if tracker is not None:
        ctx._rtt_tracker = tracker
    up = asyncio.create_task(pipe(c_reader, s_writer, prof, "up", ctx))
    down = asyncio.create_task(pipe(s_reader, c_writer, prof, "down", ctx))
    # task -> 该方向结束时应当半关闭的对端 writer
    peer_of = {up: s_writer, down: c_writer}
    pending = {up, down}
    half_closed = False
    try:
        while pending:
            done, pending = await asyncio.wait(
                pending, timeout=60 if half_closed else None,
                return_when=asyncio.FIRST_COMPLETED)
            if not done:
                if time.monotonic() - ctx.last_active > 60:
                    break
                continue
            hard_stop = False
            for t in done:
                if t.cancelled():
                    continue
                # 与单测共用同一份判定：内联复制过一份时，改了测试锚点也不会
                # 触发生产逻辑的回归（影子测试）。done 里的 task 均已结束，
                # task_failed 调 exception() 不会抛 InvalidStateError。
                if task_failed(t):
                    hard_stop = True        # Abort / 连接错误：拆掉整条连接
                else:
                    # 正常 EOF：FIN 转给对端。此时 pipe 的 finally 已排空延迟队列，
                    # FIN 不会插到数据前面。
                    try:
                        peer_of[t].write_eof()
                    except Exception:
                        pass
            if hard_stop or not pending:
                break
            # 另一端通常会跟着结束；挂死的 keep-alive 客户端到点也拆，防连接泄漏
            # 但不能无条件拆：源站持续发数据、只是 60s 内没 EOF 时（如 256kbps
            # 下 2MB 响应约 64s），无条件 break 会把响应尾部整段吞掉。仅在
            # 这个方向上确实没有数据流动、空闲超过 60s 时才当挂死连接处理。
            half_closed = True
    finally:
        for t in (up, down):
            if not t.done():
                t.cancel()
        await asyncio.gather(up, down, return_exceptions=True)
        if prev_tracker is _missing:
            if hasattr(ctx, "_rtt_tracker"):
                try:
                    delattr(ctx, "_rtt_tracker")
                except AttributeError as e:
                    log_event("tun", "清理隧道 RTT 追踪属性失败：%s" % str(e)[:60])
        else:
            ctx._rtt_tracker = prev_tracker


