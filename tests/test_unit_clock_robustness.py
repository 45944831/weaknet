# -*- coding: utf-8 -*-
"""系统时钟跳变下的行为：组合播放的段时长、局域网对端的上下线判定。

为什么单独一组：这两处以前都用墙上时间（`time.time()`）。用户改一次时间、
NTP 校一次时、或者笔记本从休眠里醒来（Windows 会同步时间），就会出现两种
很难复现的怪事：

  * 一个 1 分钟的段跑了 11 分钟 —— 时钟回拨 10 分钟，剩余时间跟着变大；
  * 已经关掉的设备一直挂在「局域网里的设备」里 —— `now - at` 变成负数，
    永远不超时，点它推送只会连到已经关掉的端口。

判定口径：段时长是「跑多久」，必须用单调钟；墙上时间只用来显示。测试里用
一个可偏移的时钟替身，只替换 `weaknet` 模块看到的 `time`，不动全局。
"""
import asyncio
import json
import time

import pytest

import weaknet as W

import wn_preset as P
import wn_base as B
import wn_scope as S
import wn_data as D  # noqa: E402
import wn_ctrl as C  # noqa: E402
from support import run_async

pytestmark = pytest.mark.unit


class ShiftedClock:
    """`time` 模块的替身：`time()` 可整体偏移，其余属性原样转发。

    只偏移 `time()`，`monotonic()` 保持真实 —— 这正是被测代码该依赖的那一半。
    """

    def __init__(self, offset=0.0):
        self.offset = offset

    def time(self):
        return time.time() + self.offset

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def clock(monkeypatch):
    shim = ShiftedClock()
    # 时钟有两份引用：门面自己的 `import time`，和底座 wn_base 的（wn_proc 用）。
    # 只打一处会让「进程名缓存 TTL」仍按真实时钟走 —— 那种不一致很难查。
    monkeypatch.setattr(W, "time", shim)
    monkeypatch.setattr(B, "time", shim)
    # 事件环也已下沉到 wn_scope：nap 读 monotonic、log_event 读 strftime，查的
    # 都是 wn_scope 自己的全局。不补这一处，「时钟跳变不影响事件时间戳与等待
    # 时长」就只是口头成立（_t_patch_runtime 会报未覆盖求值点）。
    monkeypatch.setattr(S, "time", shim)
    # 组合存储也有一份：`_unique_name` 在 99 次重名后拿 time.time() 兜底。
    monkeypatch.setattr(P, "time", shim)
    # 数据面同样有一份：令牌桶的 monotonic、ConnCtx 的起始时刻都读它。
    monkeypatch.setattr(D, "time", shim)
    # 运行时控制层 _sleep_step 的段时长读 wn_ctrl 自己的 time。少打这一处，
    # 「_sleep_step 用墙上时间」的历史 bug 不会被这组用例抓到（实测变异仍全绿）。
    monkeypatch.setattr(C, "time", shim)
    monkeypatch.setattr(P, "find_combo", lambda cid: {"id": str(cid)})
    return shim


# 时长必须在协程内部量：run_async 自己建/关事件循环要几十毫秒，
# 在外面量会把「段被瞬间跳过」淹没在噪声里


# ---------------------------------------------------------------- 组合段时长

def test_sleep_step_survives_clock_rollback(clock):
    """时钟回拨 10 分钟：200ms 的段不能变成 10 分钟。

    旧实现按 `time.time()` 算剩余时间，回拨后 `rest` 直接涨到 600s，
    用户看到的是「组合卡在第一段不动」。
    """
    async def go():
        t0 = time.monotonic()
        task = asyncio.create_task(W._sleep_step(0.2, "c1"))
        await asyncio.sleep(0.05)
        clock.offset = -600         # 段跑到一半，系统校时把表往回拨
        await asyncio.wait_for(task, timeout=2.0)
        return time.monotonic() - t0

    took = run_async(go())
    assert took < 1.0, "时钟回拨后段时长被拉长到 %.1fs" % took


def test_sleep_step_survives_clock_jump_forward(clock):
    """时钟快进 10 分钟：段不能被瞬间跳过。

    快进时 `rest <= 0` 立刻成立，整段一个字节都不播就切下一段 —— 用户看到
    的是「组合一闪而过」。
    """
    async def go():
        t0 = time.monotonic()
        # 段要长于 0.5s（_sleep_step 的单次睡眠上限），否则一次睡满，
        # 时钟快进根本没机会插进来
        task = asyncio.create_task(W._sleep_step(1.0, "c2"))
        await asyncio.sleep(0.05)
        clock.offset = 600          # 校时把表往前拨
        await asyncio.wait_for(task, timeout=3.0)
        return time.monotonic() - t0

    took = run_async(go())
    assert took >= 0.8, "时钟快进后段只跑了 %.2fs，等于被跳过" % took


# ---------------------------------------------------------------- 对端上下线

def _peer(seen_ago=0.0, at=None):
    now = time.time()
    return {"id": "p1", "name": "对端", "ip": "10.0.0.2", "platform": "android",
            "share": 8900, "ver": 2, "pin": "",
            "at": now if at is None else at,
            "seen": time.monotonic() - seen_ago}


def test_reap_peers_uses_monotonic_clock(clock):
    """时钟回拨后，早已超时的对端仍必须被剔除。"""
    W.G.peers["p1"] = _peer(seen_ago=W.PEER_TTL + 5)
    clock.offset = -600
    W._reap_peers()
    assert "p1" not in W.G.peers, "回拨后对端永远不下线，会一直挂在列表里"


def test_reap_peers_keeps_fresh_peer(clock):
    """刚广播过的对端不能被误杀（判据放宽到「没超时」而不是「时间差为正」）。"""
    W.G.peers["p1"] = _peer(seen_ago=1.0)
    clock.offset = -600
    W._reap_peers()
    assert "p1" in W.G.peers


def test_peer_rows_clamp_negative_age(clock):
    """对端的 at 在「未来」（时钟回拨）：界面上的「x 秒前」不能是负数。"""
    W.G.peers["p1"] = _peer(at=time.time() + 600)
    rows = W._share_peer_rows()
    assert rows[0]["ago"] == 0, rows


def test_discovery_records_monotonic_stamp(tmp_store):
    """广播登记时必须同时留下单调钟时间戳，否则 TTL 只能退回墙上时间。"""
    payload = json.dumps({"tag": W.DISCOVER_TAG, "id": "peer-x",
                          "name": "对端", "platform": "android",
                          "share": 8900, "ver": 2, "pin": ""}).encode()
    W._DiscoverProtocol().datagram_received(payload, ("10.0.0.2", 1234))
    rec = W.G.peers["peer-x"]
    assert "seen" in rec, rec
    assert abs(rec["seen"] - time.monotonic()) < 2, rec["seen"]
