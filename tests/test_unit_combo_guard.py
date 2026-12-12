# -*- coding: utf-8 -*-
"""组合播放：引用失效的段不能把事件循环占住。

删掉自定义场景后，组合里的段会变成「空段」。循环组合如果整轮都没段可播，
播放器就会在 `while True` 里跳过唯一的等待点空转 —— 不是「播不动」，
而是整个 asyncio 事件循环被占死：代理不转发、控制接口不响应，
表现是「点了开始弱网，界面和 App 一起卡死」。这里锁住三件事：
  * 整轮无有效段 → 立刻退出并清理状态；
  * 开始播放前就拦住（不留一个空播放器）；
  * 保存 / 删场景时能说清哪些段受影响。
"""
import asyncio

import pytest

import weaknet as W


import wn_preset as P
import wn_ctrl as C
pytestmark = pytest.mark.unit

DEAD = [{"key": "u:00000001", "minutes": 1, "seconds": 0},
        {"key": "u:00000002", "minutes": 1, "seconds": 0}]


def _combo(steps=None, loop=True, cid="deadbeef"):
    return {"id": cid, "name": "全失效", "loop": loop,
            "steps": list(DEAD if steps is None else steps)}


def test_runner_exits_when_every_step_is_dead(engine):
    """整轮无有效段：必须自己退出，而不是把事件循环吃满。"""
    combo = _combo()

    async def _run():
        W.G.combo_task = asyncio.current_task()
        W.G.combo_id = combo["id"]
        W.G.combo_step = 0
        W.G.combo_deadline = 12345
        await W._combo_runner(combo)

    fut = asyncio.run_coroutine_threadsafe(_run(), engine.loop)
    # 空转的话事件循环被占住，这里会超时；正常退出则毫秒级返回
    fut.result(timeout=5)
    assert W.G.combo_task is None
    assert W.G.combo_id is None
    assert W.G.combo_step == -1
    assert W.G.combo_deadline == 0


def test_loop_keeps_serving_after_dead_combo(engine):
    """组合退出后事件循环还能正常调度（代理/控制接口依赖这一点）。"""
    combo = _combo()

    async def _run():
        W.G.combo_task = asyncio.current_task()
        await W._combo_runner(combo)
        await asyncio.sleep(0)

    asyncio.run_coroutine_threadsafe(_run(), engine.loop).result(timeout=5)
    # 再丢一个立即完成的任务：循环没被占住才能这么快回来
    asyncio.run_coroutine_threadsafe(asyncio.sleep(0), engine.loop).result(timeout=3)


def test_start_combo_refuses_all_dead(engine, monkeypatch):
    combo = _combo()
    monkeypatch.setattr(P, "find_combo", lambda cid: combo if str(cid) == combo["id"] else None)
    with pytest.raises(ValueError):
        asyncio.run_coroutine_threadsafe(
            W.start_combo(combo["id"]), engine.loop).result(timeout=5)
    assert W.G.combo_task is None


def test_select_combo_does_not_leave_dangling_preset(engine, monkeypatch):
    """选中一支播不了的组合：不能把 preset_key 改成它。"""
    combo = _combo()
    monkeypatch.setattr(P, "find_combo", lambda cid: combo if str(cid) == combo["id"] else None)
    before = W.G.preset_key
    with pytest.raises(ValueError):
        asyncio.run_coroutine_threadsafe(
            W.select_combo(combo["id"]), engine.loop).result(timeout=5)
    assert W.G.preset_key == before


# ------------------------------------------------------------ 引用校验

def test_combo_missing_refs_reports_bad_steps(engine):
    assert W.combo_missing_refs(DEAD) == [1, 2]
    # 内置档位是可解析的，不该被误报
    assert W.combo_missing_refs([{"key": "direct", "minutes": 1, "seconds": 0}]) == []
    assert W.combo_missing_refs([]) == []


def test_combo_playable_steps_mixed(engine):
    combo = _combo(steps=[{"key": "direct", "minutes": 1, "seconds": 0},
                          {"key": "u:00000001", "minutes": 1, "seconds": 0}])
    assert W.combo_playable_steps(combo) == [0]


def test_combos_using_scene_lists_affected(engine, monkeypatch):
    pid = "abcd1234"
    monkeypatch.setattr(P, "get_combos", lambda: [
        {"id": "c1", "name": "通勤", "loop": False,
         "steps": [{"key": "direct", "minutes": 1, "seconds": 0},
                   {"key": "u:" + pid, "minutes": 2, "seconds": 0}]},
        {"id": "c2", "name": "无关", "loop": False,
         "steps": [{"key": "direct", "minutes": 1, "seconds": 0}]},
    ])
    hits = W.combos_using_scene(pid)
    assert len(hits) == 1
    assert hits[0]["id"] == "c1" and hits[0]["steps"] == [2]


def test_limit_on_with_all_dead_combo_falls_back(engine, monkeypatch):
    """选中的组合里场景全被删了，再点「开启」：退回上一支场景，不开空播放器。

    典型操作序列：选组合 → 点停止 → 去删掉组合里的自定义场景 → 回来点开启。
    这条路径不能把 preset_key 留成一支播不了的组合，否则界面显示「已开启」，
    实际参数还停在上一次的场景上。
    """
    combo = _combo()
    monkeypatch.setattr(P, "find_combo",
                        lambda cid: combo if str(cid) == combo["id"] else None)

    async def _run():
        W.G.preset_key = W.COMBO_KEY_PREFIX + combo["id"]
        W.G.limit_on = False
        W.G.last_profile = W.default_profile()
        return await W.set_limit(True)

    on = asyncio.run_coroutine_threadsafe(_run(), engine.loop).result(timeout=5)
    assert on is False, "兜底回到直连档时开关必须按实际参数落，不能显示已开启"
    assert W.G.preset_key == "custom"
    assert any("都已不可用" in e["msg"] for e in W.G.events), list(W.G.events)


def test_runner_stops_when_combo_deleted_midway(engine, monkeypatch):
    """播放途中组合被删：立刻停手，不能再替它改参数。"""
    combo = {"id": "gone", "name": "中途被删", "loop": True,
             "steps": [{"key": "direct", "minutes": 0, "seconds": 0}]}
    monkeypatch.setattr(P, "find_combo", lambda cid: None)
    logs = []
    monkeypatch.setattr(C, "log", lambda m, *a, **k: logs.append(m))
    monkeypatch.setattr(W, "log", lambda m, *a, **k: logs.append(m))

    async def _run():
        W.G.combo_task = asyncio.current_task()
        await W._combo_runner(combo)

    asyncio.run_coroutine_threadsafe(_run(), engine.loop).result(timeout=5)
    assert any("已被删除" in m for m in logs), logs
    assert W.G.combo_task is None


def test_runner_logs_unexpected_failure(engine, monkeypatch):
    """切场景时冒出意外异常：记一条并收尾，不能让播放器悬着。"""
    combo = {"id": "boom", "name": "会炸", "loop": True,
             "steps": [{"key": "direct", "minutes": 1, "seconds": 0}]}

    async def _boom(*_a, **_k):
        raise RuntimeError("切场景炸了")

    monkeypatch.setattr(C, "set_profile", _boom)
    logs = []
    monkeypatch.setattr(C, "log", lambda m, *a, **k: logs.append(m))
    monkeypatch.setattr(W, "log", lambda m, *a, **k: logs.append(m))

    async def _run():
        W.G.combo_task = asyncio.current_task()
        await W._combo_runner(combo)

    asyncio.run_coroutine_threadsafe(_run(), engine.loop).result(timeout=5)
    assert any("组合播放异常" in m for m in logs), logs
    assert W.G.combo_id is None
