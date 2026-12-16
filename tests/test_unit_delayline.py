# -*- coding: utf-8 -*-
"""DelayLine 的死锁回归用例。

历史故障：两种情形都会让连接永久挂住：
  1. 消费者先退出，生产者卡在满队列的 q.put 上 —— 没人再取，永远等；
  2. 消费者已死时调 aclose()，哨兵 put 同样等不到空位。
修复点：_mark_dead 先 _drain（get_nowait 会唤醒 putter），aclose 走 dead 分支直接返回。
这些用例必须在修复被删掉时稳定失败，而不是「跑十分钟超时」。
"""
import asyncio
import time

import pytest

import weaknet as W
import wn_data as D  # noqa: E402
import wn_http as H  # noqa: E402
from support import run_async

pytestmark = pytest.mark.unit


class _Writer:
    def __init__(self):
        self.chunks = []
        self.drains = 0

    def write(self, data):
        self.chunks.append(bytes(data))

    async def drain(self):
        self.drains += 1
        await asyncio.sleep(0)

    def data(self):
        return b"".join(self.chunks)


def test_every_block_waits_for_drain():
    """现状：每块都等 drain，不再按写缓冲水位跳过。

    水位版（缓冲 > 128KB 才 drain）经两轮受控 A/B 实测无收益
    （8000 kbps −1.52% / 50000 kbps +0.43%），已删除实现与 A/B 脚本。
    这条用例守住「不要再凭直觉把按水位跳过 drain 加回来」。
    """
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "drain").start()
        for i in range(3):
            await dl.submit(b"x" * 8, 0, 0)
        await dl.aclose(timeout=2)
        return w.drains

    assert run_async(go()) == 3
    assert not hasattr(W.DelayLine, "DRAIN_HIGH")


def test_zero_delay_fast_path_writes_immediately():
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "test").start()
        for i in range(3):
            await dl.submit(b"chunk%d" % i, 0, 0)
        wrote = list(w.chunks)
        await dl.aclose(timeout=2)
        return wrote

    wrote = run_async(go())
    assert wrote == [b"chunk0", b"chunk1", b"chunk2"]


def test_abort_unblocks_producer_stuck_on_full_queue(monkeypatch):
    """队列满 + 消费者不存在时，abort 必须立刻放行生产者。"""
    monkeypatch.setattr(W.DelayLine, "MAX_BLOCKS", 2)

    async def go():
        dl = W.DelayLine(_Writer(), "stuck")     # 故意不 start：没有消费者
        tasks = [asyncio.create_task(dl.submit(b"x" * 16, 10, 0))
                 for _ in range(4)]
        await asyncio.sleep(0.05)                # 后两个应卡在 q.put 上
        dl.abort()
        await asyncio.wait_for(asyncio.gather(*tasks), 2.0)
        return dl.dead

    assert run_async(go()) is True


def test_full_queue_with_held_block_does_not_kill_connection(monkeypatch):
    """队列满 + 有被押住的乱序块：只等空位，不能判死连接。

    历史故障：submit 里 `await q.put` 返回时队列正好是满的，紧接着的
    `_release_held()` 用 put_nowait 放押住的块必然 QueueFull；旧实现据此
    置 BufferError 并 _mark_dead，一条健康连接连同在途数据全被丢掉。
    """
    monkeypatch.setattr(W.DelayLine, "MAX_BLOCKS", 2)

    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "reorder-full").start()
        # 1 押住 A；2 入队 B 后放行 A（此刻队列满）；3 再押住 C；
        # 4 入队 D 时队列再次满 —— 旧实现在第 4 步必炸。
        await dl.submit(b"A", 0.02, 0, reorder=True)
        await dl.submit(b"B", 0.02, 0)
        await dl.submit(b"C", 0.02, 0, reorder=True)
        await dl.submit(b"D", 0.02, 0)
        assert dl.dead is False, "队列满不该把连接判死"
        assert dl.failure is None, "队列满不该产生 failure：%r" % (dl.failure,)
        await dl.aclose(timeout=3)
        return w.data()

    got = run_async(go())
    assert len(got) == 4 and set(got) == {65, 66, 67, 68}, "四块都必须交付：%r" % got


class _BlockingWriter(_Writer):
    """写端停在 drain()：模拟对端不读、TCP 发送缓冲塞满。"""

    def __init__(self):
        super().__init__()
        self.release = asyncio.Event()

    async def drain(self):
        self.drains += 1
        await self.release.wait()


def test_aclose_timeout_covers_held_block_when_writer_blocked(monkeypatch):
    """写端阻塞 + 队列满 + 有暂存尾块时，关闭必须按约定时限返回（复审 12）。

    旧实现先 await _flush_held()（内部 q.put 无超时）再算 deadline：
    队列满且消费者停在 drain() 上时，aclose(timeout=0.05) 会无限挂住。
    """
    monkeypatch.setattr(W.DelayLine, "MAX_BLOCKS", 4)
    monkeypatch.setattr(W.DelayLine, "HOLD_SEC", 60)   # 不让押住超时自动放行

    async def go():
        w = _BlockingWriter()
        dl = W.DelayLine(w, "blocked").start()
        # 第 1 块进消费者，卡在 drain() 上
        first = asyncio.create_task(dl.submit(b"A", 0, 0))
        await asyncio.sleep(0.02)
        # 后面的块把队列 4 个位置填满
        fillers = [asyncio.create_task(dl.submit(b"B", 0, 0)) for _ in range(4)]
        await asyncio.sleep(0.02)
        # 再押住一块尾块（reorder=True 只进 _held，不占队列）
        await dl.submit(b"C", 0, 0, reorder=True)
        assert dl._held is not None
        t0 = time.monotonic()
        with pytest.raises(TimeoutError, match="did not drain"):
            await asyncio.wait_for(dl.aclose(timeout=0.05), 1.0)
        el = time.monotonic() - t0
        w.release.set()
        for t in [first] + fillers:
            t.cancel()
        await asyncio.gather(first, *fillers, return_exceptions=True)
        return el

    el = run_async(go())
    assert el < 0.8, "aclose 超时未生效，耗时 %.2fs" % el


def test_aclose_after_consumer_death_returns(monkeypatch):
    """消费者已死时的 aclose 不能等满超时。"""
    async def go():
        dl = W.DelayLine(_Writer(), "dead").start()
        await asyncio.sleep(0)
        dl.abort()
        t0 = asyncio.get_running_loop().time()
        await asyncio.wait_for(dl.aclose(timeout=10), 2.0)
        return asyncio.get_running_loop().time() - t0

    el = run_async(go())
    assert el < 0.5, "aclose 在消费者已死时等了 %.2fs" % el


def test_aclose_delivers_queued_tail():
    """结束前必须把队列里最后几块投递完，短连接的响应尾部不能丢。"""
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "tail").start()
        await dl.submit(b"tail-bytes", 0.05, 0)
        await dl.aclose(timeout=5)
        return w.data()

    assert run_async(go()) == b"tail-bytes"


def test_submit_after_abort_is_dropped():
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "closed")
        dl.abort()
        await dl.submit(b"late", 0, 0)
        return w.data()

    assert run_async(go()) == b""


def test_abort_cancels_delivery_task():
    """abort 必须真的 cancel 投递协程，不能只置 dead。

    变异测试删掉 `not t.done()` 里的 `not` 后活了下来：现有用例只关心中止后
    不再写数据，没人检查投递协程本身是否被取消。只置 dead 不 cancel，协程会
    留在事件循环里，关循环时打 "Task was destroyed but it is pending"。
    """
    async def go():
        dl = W.DelayLine(_Writer(), "abort-cancel").start()
        dl.abort()
        await asyncio.sleep(0.01)          # 给取消一个调度周期
        return dl.task.cancelled()

    assert run_async(go()) > 0


def test_idle_requires_no_pending_bytes():
    """`_idle()` 必须同时满足「队列空」和「没有在途字节」。

    变异测试把 `and` 改成 `or` 后活了下来：只判队列空，会把「已从队列取出、
    正在 flush」的块当成没有在途数据，零延迟块插队写出 —— 顺序被打乱。
    """
    dl = W.DelayLine(_Writer())
    assert dl._idle() is True
    dl.pending = 8
    assert dl._idle() is False


def test_peer_alive_false_for_closing_writer_without_transport():
    """writer 自己报 closing（哪怕没有 transport）就必须按已死处理。"""
    class _Closing(_Writer):
        def is_closing(self):
            return True

    assert W.DelayLine(_Closing(), "closing")._peer_alive() is False


def test_peer_alive_true_for_transport_without_conn_lost():
    """没有 `_conn_lost` 字段的 transport 按「可写」处理，不能默认判死。"""
    w = _Writer()
    w.transport = object()
    assert W.DelayLine(w, "plain")._peer_alive() is True


def test_peer_alive_false_when_transport_reports_conn_lost():
    """transport 已累计 `_conn_lost`（RST / _force_close）就必须停止投递。

    这类 writer 的 `is_closing()` 可能还没置位（半关闭路径），只看 is_closing
    会继续往死 socket 写，刷出上百条 socket.send 警告。
    """
    w = _Writer()
    w.transport = type("_T", (), {"_conn_lost": 1})()
    assert W.DelayLine(w, "conn-lost")._peer_alive() is False


def test_abort_clears_pending_counter():
    """abort 排空队列后 pending 必须归零，否则后续 submit 永远觉得有积压。"""
    async def go():
        dl = W.DelayLine(_Writer())        # 不启动消费者，确保块留在队列里
        await dl.submit(b"x" * 8, 0.05, 0)
        assert dl.pending == 8
        dl.abort()
        return dl.pending

    assert run_async(go()) == 0


def test_positive_delay_does_not_take_fast_path(monkeypatch):
    """只要有延迟就必须入队，不能走零延迟快路径。

    变异测试把 `delay <= 0` 改成 `<= 1`、把 `and` 改成 `or`、把入队到期时间
    的 `+` 改成 `-`，三个都活了下来 —— 因为没有用例量过「正延迟到底等了多久」。
    """
    monkeypatch.setattr(W.G, "gen", 0)
    monkeypatch.setattr(W.G, "wake", None)      # 走普通 sleep，避免上例留下的 Event

    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "delay-100ms").start()
        t0 = time.monotonic()
        await dl.submit(b"x" * 8, 0.1, W.G.gen)
        await dl.aclose(timeout=2)
        return time.monotonic() - t0

    el = run_async(go())
    assert el >= 0.07, "100ms 延迟只用了 %.3fs，走了零延迟快路径" % el


class _DeadWriter(_Writer):
    """模拟 asyncio StreamWriter：连接已被 RST / close，再 write 只会打警告。"""

    class _Transport:
        _conn_lost = 1

    def __init__(self, closed=True):
        super().__init__()
        self.transport = self._Transport()
        self._closed = closed

    def is_closing(self):
        return self._closed

    def write(self, data):
        raise AssertionError("对端已断开时不应再 write()")


def test_dead_writer_fast_path_stops_without_writing():
    """iperf3 收尾断开后不得再对着死 socket 投递。"""
    async def go():
        w = _DeadWriter()
        dl = W.DelayLine(w, "dead-peer").start()
        try:
            await dl.submit(b"payload", 0, 0)
        except ConnectionError:
            pass
        else:
            raise AssertionError("submit 应当抛出 ConnectionError")
        await dl.aclose(timeout=2)
        return dl.dead

    assert run_async(go()) is True


def test_peer_alive_treats_broken_close_check_as_dead():
    """`is_closing()` 自己抛异常时按「已死」处理，不能按「活着」继续投递。

    变异测试把 `except: return False` 改成 `return True` 后活了下来：
    现有替身要么正常返回、要么不实现 is_closing，没人覆盖「检查本身坏了」。
    这类 transport 已是半损坏状态，继续写只会白占限速桶和 CPU。
    """

    class _Broken(_Writer):
        def is_closing(self):
            raise RuntimeError("transport gone")

    dl = W.DelayLine(_Broken(), "broken")
    assert dl._peer_alive() is False


def test_dead_writer_wakes_producer_blocked_on_full_queue(monkeypatch):
    """消费者因对端断开退出时，卡在满队列 q.put 的生产者必须被唤醒并停止。"""
    monkeypatch.setattr(W.DelayLine, "MAX_BLOCKS", 2)

    class _FlipWriter(_DeadWriter):
        def write(self, data):
            self._closed = True          # 首次真正投递时连接被 RST
            raise ConnectionResetError("peer reset")

    async def go():
        w = _FlipWriter(closed=False)
        dl = W.DelayLine(w, "dying").start()
        tasks = [asyncio.create_task(dl.submit(b"x" * 16, 0.01, 0))
                 for _ in range(4)]
        # 旧实现：消费者不停、生产者静默丢弃/永久卡在 put 上，2s 内必然超时
        await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True), 2.0)
        return dl.dead

    assert run_async(go()) is True


def test_pipe_immediate_eof_does_not_raise_or_leak(monkeypatch):
    """连接首次 read() 就 EOF 时，finally 不能再炸 UnboundLocalError。

    旧实现把 rate_key 赋值放在 while 循环体内，首次读就 EOF 的话 finally
    里的 `prof.get(rate_key, 0)` 直接抛异常，aclose() 没机会跑，投递协程
    被整条遗弃（iperf3 -P 8 收尾成片 `Task was destroyed but it is pending!`）。
    """
    consumers = []

    class _Recorder(D.DelayLine):
        def start(self):
            super().start()
            consumers.append(self.task)
            return self

    monkeypatch.setattr(D, "DelayLine", _Recorder)
    # wn_http 的 http_keepalive_relay 也 import 了一份 DelayLine 副本，
    # 只打 D 会让它仍用真类 —— 门禁 _t_patch_runtime 会把这个求值点列出来。
    monkeypatch.setattr(H, "DelayLine", _Recorder)

    class _Reader:
        async def read(self, n):
            return b""

    class _Ctx:
        fixed = False
        label = "immediate-eof"
        prof = {"down_kbps": 0}

        def touch(self):
            pass

        def abort_all(self):
            pass

    async def go():
        await W.pipe(_Reader(), _Writer(), {"down_kbps": 0}, "down", _Ctx())
        await asyncio.sleep(0.05)
        return [t.done() for t in consumers]

    assert run_async(go()) == [True]


def test_aclose_reaps_cancelled_consumer():
    """aclose 返回时消费者任务必须已结束，不能留下 pending Task。

    旧实现只 cancel 不 await，iperf3 -P 8 每轮收尾都会打
    `Task was destroyed but it is pending!`，属于连接级任务泄漏。
    """
    async def go():
        dl = W.DelayLine(_Writer(), "reap").start()
        t = dl.task
        await asyncio.sleep(0)
        dl.abort()
        await asyncio.wait_for(dl.aclose(timeout=2), 2.0)
        return t

    assert run_async(go()).done() is True


def test_write_eof_style_writer_is_still_writable():
    """半关闭（shutdown SHUT_WR）不置 _closing，不能被误判成对端已死。"""
    class _HalfClosed(_Writer):
        class _Transport:
            _conn_lost = 0

        transport = _Transport()

        def is_closing(self):
            return False

    async def go():
        w = _HalfClosed()
        dl = W.DelayLine(w, "half").start()
        await dl.submit(b"tail", 0, 0)
        await dl.aclose(timeout=2)
        return w.data()

    assert run_async(go()) == b"tail"


def test_pipe_uses_current_gen_for_later_blocks(monkeypatch):
    """P0（从零审查）：切场景后，在途连接的新块必须带当代 gen。

    旧实现在 pipe() 入口 `gen = G.gen` 捕获一次就不再更新。切场景使
    G.gen +1 后，新块仍带旧 gen，DelayLine._run 里 nap(wait, 旧gen) 见
    代数不符就跳过等待直接投递 —— 延迟/丢包停顿对在途连接的新块全部失效。
    本用例让 reader 在第 2 块前切一次场景，断言第 2 块 submit 传的是新 gen。
    """
    seen = []

    class _RecordingSubmit(D.DelayLine):
        # reorder 是后加的形参（乱序注入点）：测试替身必须跟着签名走，
        # 否则 pipe() 一传关键字就 TypeError —— 这类失败与被测逻辑无关，
        # 却会让整条用例变红，比没有用例更误导。
        async def submit(self, data, delay, gen, reorder=False):
            seen.append(gen)
            return await super().submit(data, delay, gen, reorder=reorder)

    monkeypatch.setattr(D, "DelayLine", _RecordingSubmit)
    monkeypatch.setattr(H, "DelayLine", _RecordingSubmit)

    class _SwitchReader:
        def __init__(self):
            self.n = 0

        async def read(self, size):
            self.n += 1
            if self.n == 1:
                return b"first"
            if self.n == 2:
                # 第 2 块读出前切场景：set_profile 的核心动作就是 G.gen += 1
                W.G.gen += 1
                return b"second"
            return b""

    class _Ctx:
        fixed = False
        label = "gen-switch"
        prof = W.default_profile()

        def touch(self):
            pass

        def abort_all(self):
            pass

    def profile_get(key, default=None):
        return W.G.profile.get(key, default)

    W.G.gen = 10
    run_async(W.pipe(_SwitchReader(), _Writer(), {}, "down", _Ctx()))
    assert len(seen) >= 2, "应至少提交两块，实际 %d" % len(seen)
    assert seen[0] == 10, "第 1 块应带入队时的 gen=10"
    assert seen[1] == 11, "第 2 块应带切场景后的当代 gen=11，实际 %d" % seen[1]


# ---------------------------------------------------------------- 乱序注入
#
# 乱序不能靠抖动实现：本队列是 FIFO，写出顺序等于入队顺序，抖动再大也
# 只会让所有块一起晚。真正的乱序只能在入队顺序上动手（押一块、下一块
# 入队后再放行）。这组用例守住三件事：真的换序、绝不丢块、绝不卡住。

def test_reorder_swaps_adjacent_blocks():
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "ro").start()
        await dl.submit(b"A", 0, 0, reorder=True)   # 押住
        await dl.submit(b"B", 0, 0)                 # 先走
        await dl.submit(b"C", 0, 0)
        await dl.aclose(timeout=2)
        return w.data()

    assert run_async(go()) == b"BAC", "乱序应把 A 排到 B 之后，C 保持在后"


def test_reorder_does_not_take_zero_delay_fast_path():
    """命中乱序时不能走「零延迟直接写」的快路径，否则根本换不了序"""
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "ro-fast").start()
        await dl.submit(b"A", 0, 0, reorder=True)
        wrote = list(w.chunks)          # 押住期间不该写出任何东西
        await dl.aclose(timeout=2)
        return wrote, w.data()

    wrote, total = run_async(go())
    assert wrote == [], "押住期间就写出去了，乱序等于没生效"
    assert total == b"A", "收尾必须把它放出来，不能丢"


def test_reorder_flushes_after_timeout(monkeypatch):
    """只有一块时等不到「下一块」，必须靠超时兜底放行"""
    monkeypatch.setattr(W.DelayLine, "HOLD_SEC", 0.01)

    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "ro-timeout").start()
        await dl.submit(b"only", 0, 0, reorder=True)
        await asyncio.sleep(0.1)
        data = w.data()
        await dl.aclose(timeout=2)
        return data

    assert run_async(go()) == b"only"


def test_reorder_releases_pending_accounting():
    """押住的块必须计入 pending（背压要靠它），放行后必须归零"""
    async def go():
        dl = W.DelayLine(_Writer(), "ro-pending").start()
        await dl.submit(b"x" * 32, 0, 0, reorder=True)
        held = dl.pending
        await dl.submit(b"y" * 8, 0, 0)
        await dl.aclose(timeout=2)
        return held, dl.pending

    held, after = run_async(go())
    assert held == 32, "押住的块没计入 pending，队列会无限堆积"
    assert after == 0, "收尾后 pending 应归零，实际 %d" % after


def test_reorder_two_in_a_row_keeps_both_blocks():
    """连续两次命中乱序时只押一块：第二块正常入队，数据一块都不能少"""
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "ro-twice").start()
        await dl.submit(b"A", 0, 0, reorder=True)
        await dl.submit(b"B", 0, 0, reorder=True)
        await dl.submit(b"C", 0, 0)
        await dl.aclose(timeout=2)
        return sorted(w.chunks)

    assert run_async(go()) == [b"A", b"B", b"C"]


class _StuckWriter(_Writer):
    """drain 永远不返回：把消费者按在 _flush 里，便于观测超时/取消分支。"""

    async def drain(self):
        await asyncio.sleep(30)


def test_aclose_without_timeout_estimates_from_backlog():
    """不传 timeout 时按积压量估算：慢档位下不能固定 30s 就收工。"""
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "estimate").start()
        # gen 必须用当前代数，否则 nap 会以为「刚切过场景」立刻放行，
        # 块根本不在队列里，aclose 走的是「消费者已结束」的早退分支
        await dl.submit(b"x" * 4096, 0.05, W.G.gen)
        await dl.aclose()                 # timeout=None
        return w.data()

    assert run_async(go()) == b"x" * 4096


def test_aclose_timeout_marks_dead_and_reaps():
    """排空窗口用完还没投递完：判死并收尸，不能把调用方永久挂住。"""
    async def go():
        dl = W.DelayLine(_StuckWriter(), "slow").start()
        t = dl.task
        # delay 必须 > 0：零延迟且队列空闲时 submit 会直接同步写出，
        # 卡在 drain 里的就是测试自己，而不是投递协程
        await dl.submit(b"late", 0.01, W.G.gen)
        with pytest.raises(TimeoutError, match="did not drain"):
            await dl.aclose(timeout=0.05)
        return dl.dead, t.done()

    dead, done = run_async(go())
    assert dead is True, "超时后必须置 dead，否则后续 submit 还会往死队列里塞"
    assert done is True, "超时后投递协程必须已结束"


def test_aclose_propagates_cancellation():
    """调用方自己被取消（用户点停止）：收尸后要把取消原样抛出去。

    吞掉 CancelledError 会让 asyncio 认为这个任务正常结束，外层再也不会
    收到取消信号 —— 表现为「点了停止，连接还在慢慢排空」。
    """
    async def go():
        dl = W.DelayLine(_StuckWriter(), "cancel").start()
        await dl.submit(b"x", 0.01, W.G.gen)
        closer = asyncio.create_task(dl.aclose(timeout=5))
        await asyncio.sleep(0.05)         # 让 aclose 走到「等消费者」
        closer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closer
        return dl.dead

    assert run_async(go()) is True


# ---------------------------------------------------------------- 错误与收尾分支
#
# 以下用例补的是「出错时计数与状态仍要正确」的路径：入队失败要回滚 pending、
# 消费者死后的 failure 要传给收尾方、取消要保住取消语义、清理动作不能半途而废。

class _DiscardWriter(_Writer):
    """记录 discard(n) 调用的 writer：用来验证丢弃字节的记账。"""

    def __init__(self):
        super().__init__()
        self.discarded = 0

    def discard(self, n):
        self.discarded += n


def test_submit_put_failure_rolls_back_pending_and_discard():
    """入队时抛 BaseException（取消/队列关闭）：pending 与丢弃计数都要回滚。"""
    async def go():
        w = _DiscardWriter()
        dl = W.DelayLine(w, "put-fail").start()
        orig = dl.q.put

        async def boom(_item):
            raise asyncio.CancelledError()

        dl.q.put = boom
        with pytest.raises(asyncio.CancelledError):
            await dl.submit(b"x" * 16, 0.05, W.G.gen)
        pending, discarded = dl.pending, w.discarded
        dl.q.put = orig
        await dl.aclose(timeout=1)
        return pending, discarded, w.data()

    pending, discarded, data = run_async(go())
    assert pending == 0, "入队失败后 pending 没回滚：%d" % pending
    assert discarded == 16, "入队失败后丢弃字节没记账：%d" % discarded
    assert data == b""


def test_submit_dead_with_failure_raises_failure():
    """消费者已死且记了 failure：submit 直接抛 failure，不能静默丢弃。"""
    async def go():
        dl = W.DelayLine(_Writer(), "dead-fail")
        dl.dead = True
        dl.failure = ConnectionError("writer gone")
        with pytest.raises(ConnectionError, match="writer gone"):
            await dl.submit(b"x", 0, 0)
        return dl.pending

    assert run_async(go()) == 0


def test_submit_put_sets_dead_with_failure_raises():
    """入队期间消费者退出并留下 failure：put 返回后要抛 failure 并清掉队列。"""
    async def go():
        dl = W.DelayLine(_Writer(), "put-dead")      # 不 start：无消费者
        orig = dl.q.put

        async def put_then_die(item):
            await orig(item)
            dl.dead = True
            dl.failure = OSError("flush failed")

        dl.q.put = put_then_die
        with pytest.raises(OSError, match="flush failed"):
            await dl.submit(b"x" * 8, 0.05, W.G.gen)
        return dl.pending, dl.q.qsize()

    pending, qsize = run_async(go())
    assert (pending, qsize) == (0, 0)


def test_flush_peer_dead_discards_and_raises():
    """_flush 发现对端已死：丢弃计数并抛 ConnectionError，不能对着死 socket 写。"""
    class _Closing(_Writer):
        def __init__(self):
            super().__init__()
            self.discarded = 0

        def is_closing(self):
            return True

        def discard(self, n):
            self.discarded += n

    async def go():
        w = _Closing()
        dl = W.DelayLine(w, "flush-dead")
        with pytest.raises(ConnectionError):
            await dl._flush(b"x" * 12)
        return w.discarded

    assert run_async(go()) == 12


def test_flush_held_put_failure_rolls_back():
    """放行被押住的块时入队失败：pending 与丢弃计数回滚，并抛出取消。"""
    async def go():
        w = _DiscardWriter()
        dl = W.DelayLine(w, "held-fail")
        dl._held = (b"y" * 10, 0, 0)
        dl.pending = 10

        async def boom(_item):
            raise asyncio.CancelledError()

        dl.q.put = boom
        with pytest.raises(asyncio.CancelledError):
            await dl._flush_held()
        return dl.pending, w.discarded, dl._held

    pending, discarded, held = run_async(go())
    assert (pending, discarded, held) == (0, 10, None)


def test_flush_held_drains_when_dead_after_put():
    """入队期间消费者退出（dead 已置位）：刚入队的块要立刻 drain 掉。"""
    async def go():
        w = _DiscardWriter()
        dl = W.DelayLine(w, "held-dead")
        dl._held = (b"z" * 8, 0, 0)
        dl.pending = 8
        dl.dead = True
        await dl._flush_held()
        return dl.pending, w.discarded, dl.q.qsize()

    assert run_async(go()) == (0, 8, 0)


def test_flush_held_later_returns_when_held_cleared(monkeypatch):
    """押住超时兜底醒来时块已被放行（held=None）：直接返回，不重复入队。"""
    monkeypatch.setattr(W.DelayLine, "HOLD_SEC", 0.01)

    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "held-later")
        dl._held_task = asyncio.create_task(dl._flush_held_later())
        dl._held = None
        await dl._held_task
        return w.data()

    assert run_async(go()) == b""


class _PendingFake:
    """只实现 done() 的假任务：用来在无事件循环的同步上下文触发 RuntimeError。"""

    def done(self):
        return False


def test_schedule_reap_noop_for_none_done_and_no_running_loop():
    """_schedule_reap 对 None / 已完成任务 / 无运行循环都必须安静返回。"""
    assert W.DelayLine._schedule_reap(None) is None

    async def done_task():
        return 1

    async def go():
        t = asyncio.create_task(done_task())
        await t
        W.DelayLine._schedule_reap(t)
        return t.done()

    assert run_async(go()) is True
    assert W.DelayLine._schedule_reap(_PendingFake()) is None


def test_reap_handles_timeout_and_propagates_cancellation(monkeypatch):
    """_reap：等待超时要返回（不能把连接拆除拖死）；调用方被取消要向上传播。"""
    async def never():
        await asyncio.sleep(10)

    async def go():
        real_wait_for = asyncio.wait_for

        async def timeout_wait_for(aw, timeout):
            aw.cancel()
            raise asyncio.TimeoutError()

        t = asyncio.create_task(never())
        monkeypatch.setattr(asyncio, "wait_for", timeout_wait_for)
        try:
            await W.DelayLine._reap(t)
            await asyncio.sleep(0)
            cancelled = t.cancelled()
        finally:
            monkeypatch.setattr(asyncio, "wait_for", real_wait_for)
        await asyncio.gather(t, return_exceptions=True)

        async def cancel_wait_for(aw, timeout):
            aw.cancel()
            raise asyncio.CancelledError()

        t2 = asyncio.create_task(never())
        monkeypatch.setattr(asyncio, "wait_for", cancel_wait_for)
        raised = False
        try:
            await W.DelayLine._reap(t2)
        except asyncio.CancelledError:
            raised = True
        finally:
            monkeypatch.setattr(asyncio, "wait_for", real_wait_for)
            t2.cancel()
            await asyncio.gather(t2, return_exceptions=True)
        return cancelled, raised

    cancelled, raised = run_async(go())
    assert cancelled is True and raised is True


def test_aclose_flush_held_timeout_marks_dead_and_raises(monkeypatch):
    """队列满 + 写端阻塞 + 有押住的尾块：_flush_held 超时要判死并抛 TimeoutError。"""
    monkeypatch.setattr(W.DelayLine, "MAX_BLOCKS", 2)
    monkeypatch.setattr(W.DelayLine, "HOLD_SEC", 60)

    async def go():
        w = _BlockingWriter()
        dl = W.DelayLine(w, "aclose-held-timeout").start()
        # 第一块入队后被消费者取走、卡在 drain()；随后两块把队列填满
        first = asyncio.create_task(dl.submit(b"A", 0.01, W.G.gen))
        await asyncio.sleep(0.03)
        fillers = [asyncio.create_task(dl.submit(b"B", 0.01, W.G.gen)) for _ in range(2)]
        await asyncio.sleep(0.03)
        await dl.submit(b"C", 0.01, W.G.gen, reorder=True)
        assert dl._held is not None and dl.q.full()
        with pytest.raises(TimeoutError, match="did not drain"):
            await asyncio.wait_for(dl.aclose(timeout=0.05), 1.0)
        dead = dl.dead
        w.release.set()
        for t in [first] + fillers:
            t.cancel()
        await asyncio.gather(first, *fillers, return_exceptions=True)
        return dead

    assert run_async(go()) is True


def test_aclose_cancel_during_flush_held_propagates(monkeypatch):
    """调用方在 aclose 等 _flush_held 时被取消：标记 dead 并传播 CancelledError。"""
    monkeypatch.setattr(W.DelayLine, "MAX_BLOCKS", 2)
    monkeypatch.setattr(W.DelayLine, "HOLD_SEC", 60)

    async def go():
        w = _BlockingWriter()
        dl = W.DelayLine(w, "aclose-cancel-held").start()
        first = asyncio.create_task(dl.submit(b"A", 0.01, W.G.gen))
        await asyncio.sleep(0.03)
        fillers = [asyncio.create_task(dl.submit(b"B", 0.01, W.G.gen)) for _ in range(2)]
        await asyncio.sleep(0.03)
        await dl.submit(b"C", 0.01, W.G.gen, reorder=True)
        assert dl._held is not None and dl.q.full()
        closer = asyncio.create_task(dl.aclose(timeout=5))
        await asyncio.sleep(0.05)
        closer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closer
        dead = dl.dead
        w.release.set()
        for t in [first] + fillers:
            t.cancel()
        await asyncio.gather(first, *fillers, return_exceptions=True)
        return dead

    assert run_async(go()) is True


def test_aclose_raises_failure_when_consumer_died():
    """消费者因写失败退出后 aclose 要把 failure 抛给调用方，不能伪装正常收尾。"""
    class _BoomWriter(_Writer):
        def write(self, data):
            raise OSError("write boom")

    async def go():
        dl = W.DelayLine(_BoomWriter(), "consumer-fail").start()
        await dl.submit(b"x", 0.01, W.G.gen)
        await asyncio.sleep(0.05)
        with pytest.raises(OSError, match="write boom"):
            await dl.aclose(timeout=1)
        return dl.dead, dl.failure is not None

    dead, has_failure = run_async(go())
    assert dead is True and has_failure is True


def test_abort_writer_swallows_transport_and_close_errors():
    """abort_writer：transport.abort 与 close 各自抛错都不能中断另一个动作。"""
    calls = []

    class _BadTransport:
        def abort(self):
            calls.append("abort")
            raise RuntimeError("transport gone")

    class _BadWriter:
        transport = _BadTransport()

        def close(self):
            calls.append("close")
            raise RuntimeError("close gone")

    D.abort_writer(_BadWriter())
    assert calls == ["abort", "close"]


def test_connctx_cleanup_swallows_close_error_and_unregisters():
    """cleanup 时某个 writer 关闭失败也要继续清理其余 writer 并移出 contexts。"""
    calls = []

    class _W:
        def __init__(self, name, boom=False):
            self.name, self.boom = name, boom

        def close(self):
            calls.append(self.name)
            if self.boom:
                raise RuntimeError("close gone")

    ctx = D.ConnCtx("cleanup-err")
    ctx.register(_W("ok"))
    ctx.register(_W("bad", boom=True))
    assert ctx in W.G.contexts
    ctx.cleanup()
    assert calls == ["ok", "bad"]
    assert ctx not in W.G.contexts


class _OnceReader:
    def __init__(self, cancel=False):
        self.cancel = cancel
        self.done = False

    async def read(self, n):
        if self.done:
            return b""
        self.done = True
        if self.cancel:
            raise asyncio.CancelledError()
        return b""


class _Sink:
    def __init__(self):
        self.writes = []
        self.eof = False

    def write(self, data):
        self.writes.append(bytes(data))

    async def drain(self):
        pass

    def write_eof(self):
        self.eof = True

    def close(self):
        pass

    def is_closing(self):
        return False


def test_run_tunnel_skips_cancelled_pipe_task():
    """某一方向的任务被取消：不能当失败拆掉另一方向，让对端正常跑完。"""
    async def go():
        ctx = D.ConnCtx("tunnel-cancel")
        c_r, c_w = _OnceReader(cancel=True), _Sink()
        s_r, s_w = _OnceReader(), _Sink()
        await asyncio.wait_for(
            D.run_tunnel(ctx, c_r, s_w, s_r, c_w, W.default_profile()), 2.0)
        return c_w.eof, s_w.eof

    assert run_async(go()) == (True, False)


def test_run_tunnel_breaks_when_idle_over_60s(monkeypatch):
    """半关闭后等待另一方向：空闲超过 60s 就拆连接，不能永久挂着。"""
    class _IdleReader:
        async def read(self, n):
            await asyncio.sleep(30)
            return b""

    real_wait = asyncio.wait

    async def fake_wait(tasks, timeout=None, return_when=None):
        return set(), set(tasks)

    async def go():
        ctx = D.ConnCtx("tunnel-idle")
        ctx.last_active = time.monotonic() - 61
        monkeypatch.setattr(asyncio, "wait", fake_wait)
        try:
            t0 = time.monotonic()
            await D.run_tunnel(ctx, _IdleReader(), _Sink(), _IdleReader(), _Sink(),
                               W.default_profile())
            return time.monotonic() - t0
        finally:
            monkeypatch.setattr(asyncio, "wait", real_wait)

    assert run_async(go()) < 2.0


def test_bucket_consume_zero_bytes_is_noop():
    """consume(0)：循环不进入，不应睡也不应报错。"""
    async def go():
        b = W.Bucket(1000)
        await b.consume(0)
        return b.kbps

    assert run_async(go()) == 1000


def test_release_held_without_timer_flushes_directly():
    """没有押住定时器（t=None）时直接放行，不能 AttributeError。"""
    async def go():
        w = _Writer()
        dl = W.DelayLine(w, "release-notimer")
        dl._held = (b"A", 0, 0)
        dl.pending = 1
        dl._held_task = None
        await dl._release_held()
        return dl.q.qsize(), dl.pending

    assert run_async(go()) == (1, 1)


def test_schedule_reap_swallows_reap_exception(monkeypatch):
    """_swallow 里 _reap 抛 BaseException（如取消）要被吞掉，不能留未处理异常。"""
    calls = []

    async def boom(_t):
        calls.append(1)
        raise asyncio.CancelledError()

    async def go():
        monkeypatch.setattr(W.DelayLine, "_reap", staticmethod(boom))
        W.DelayLine._schedule_reap(_PendingFake())
        await asyncio.sleep(0.01)
        return len(calls)

    assert run_async(go()) == 1


def test_run_tunnel_continues_after_wait_timeout_when_not_idle(monkeypatch):
    """等待超时但连接刚活跃过（<=60s）：继续等，不能误拆。"""
    real_wait = asyncio.wait
    state = {"n": 0}

    async def fake_wait(tasks, timeout=None, return_when=None):
        state["n"] += 1
        if state["n"] == 1:
            return set(), set(tasks)
        return await real_wait(tasks, timeout=1, return_when=asyncio.FIRST_COMPLETED)

    async def go():
        ctx = D.ConnCtx("tunnel-active")
        monkeypatch.setattr(asyncio, "wait", fake_wait)
        try:
            await asyncio.wait_for(
                D.run_tunnel(ctx, _OnceReader(), _Sink(), _OnceReader(), _Sink(),
                             W.default_profile()), 2.0)
            return state["n"]
        finally:
            monkeypatch.setattr(asyncio, "wait", real_wait)

    assert run_async(go()) >= 2


def test_pipe_finally_estimates_drain_timeout_from_backlog(monkeypatch):
    """限速档下收尾要按积压量估算排空超时，慢档位下固定 30s 会丢尾部。"""
    monkeypatch.setitem(W.G.profile, "down_kbps", 8000)
    monkeypatch.setitem(W.G.profile, "latency_down_ms", 50)
    monkeypatch.setitem(W.G.profile, "jitter_ms", 0)
    monkeypatch.setattr(W.G, "bucket_down", None)

    class _OneChunk:
        def __init__(self):
            self.done = False

        async def read(self, n):
            if self.done:
                return b""
            self.done = True
            return b"x" * 4096

    class _Ctx:
        fixed = False
        label = "backlog"
        prof = None

        def touch(self):
            pass

        def abort_all(self):
            pass

    w = _Writer()
    run_async(W.pipe(_OneChunk(), w, W.G.profile, "down", _Ctx()))
    assert w.data() == b"x" * 4096
