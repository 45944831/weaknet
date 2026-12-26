"""Transfer stages: local write success, failure and bypass accounting."""
import time

from wn_state import G, sample_down_bytes


class RttTracker:
    """隧道闭环 RTT：从上行载荷进入弱网管道，到下行响应写给客户端（含注入延迟）。"""

    def __init__(self):
        self.t0 = None

    def up_observed(self):
        if self.t0 is None:
            self.t0 = time.monotonic()

    def down_flushed(self):
        start, self.t0 = self.t0, None
        if start is not None:
            now = time.monotonic()
            G.rtt_samples.append((now, max(0.0, (now - start) * 1000.0)))

def _record_stage(ctx, direction, n, stage):
    if not n:
        return
    key = "bypass" if ctx.fixed else direction
    counts = G.metrics.setdefault(stage, {})
    counts[key] = counts.get(key, 0) + n
    if G.test_open and not ctx.fixed:
        G.test_participants.add(getattr(ctx, "metric_id", id(ctx)))


class MeteredWriter:
    """统计本地 drain 成功，不将其解释为对端已接收。"""
    def __init__(self, writer, ctx, direction, tracker=None):
        self.writer, self.ctx, self.direction = writer, ctx, direction
        self.tracker = tracker
        self.pending = 0

    def __getattr__(self, name):
        return getattr(self.writer, name)

    def write(self, data):
        try:
            self.writer.write(data)
        except BaseException:
            _record_stage(self.ctx, self.direction, len(data), "write_failed")
            raise
        self.pending += len(data)

    def discard(self, n):
        _record_stage(self.ctx, self.direction, n, "discarded")

    async def drain(self):
        n, self.pending = self.pending, 0
        try:
            await self.writer.drain()
        except BaseException:
            _record_stage(self.ctx, self.direction, n, "write_failed")
            raise
        _count_bytes(self.ctx, self.direction, n)
        if n and self.direction == "down" and self.tracker is not None:
            self.tracker.down_flushed()


async def write_block(writer, data, ctx, direction):
    out = MeteredWriter(writer, ctx, direction)
    out.write(data)
    await out.drain()


def _count_bytes(ctx, direction, n):
    """把 n 字节记进对应计数器——**所有**转发路径都必须走这里。

    三个口径不能各自为政：
      * 接管连接（ctx.fixed=False）：上行记 bytes_up、下行记 bytes_down；
      * 直通连接（ctx.fixed=True）：一律记 bytes_bypass，绝不混进上下行
        （否则「仅接管 A」时 B 的流量会被算成本次弱网的样本）。

    审计（2026-12-09）实测发现四处绕过这个口径的记账缺口，全部表现为
    「真实流量发生了、报告里却是 0」：
      1. 明文 HTTP 的请求头（http_keepalive_relay 里直接 s_writer.write(hdr)）
         从来没记过 —— 走 CONNECT 隧道时字节数正常，走明文 HTTP 就整体偏小；
      2. _forward_req_body 的直通分支 `if not ctx.fixed` 之外什么都不记，
         直通 POST 的请求体既不进 up 也不进 bypass；
      3. _send_down 的直通分支记完 dl.submit 就 return，响应体一字节不记；
      4. keep-alive 后续请求的故障注入（reject/timeout/dns）没走 log_event，
         fault_cum 不增 —— 事件时间线里看得见 502，报告的故障次数却是 0。

    统一到一个函数之后，新增转发路径只要调它就不会再漏记。
    """
    if not n:
        return
    _record_stage(ctx, direction, n, "write_succeeded")
    if ctx.fixed:                          # 直通流量不计入弱网统计
        G.bytes_bypass += n
    elif direction == "up":
        G.bytes_up += n
    else:
        G.bytes_down += n
        # 闭环吞吐指标：按固定节拍记带单调钟时间戳的下行累计字节点（每段开始清空）
        sample_down_bytes()


