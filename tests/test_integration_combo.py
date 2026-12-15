# -*- coding: utf-8 -*-
"""弱网组合的播放运行时：按段推进、播完停在末段、中途停、段失效。

为什么单独测这一层
------------------
`_combo_runner` / `_sleep_step` / `start_combo` / `select_combo` / `stop_combo`
合计 60 余行，此前只有「删掉正在选的组合」那条路径被顺带摸到。它们是**唯一
会自己改弱网参数的后台任务**，出错的表现是「界面卡死」或「参数自己跳」——
这两类问题在手点测试里最难复现，必须靠自动化钉住。

时间口径
--------
每段 1 秒，两段共 2 秒。不缩短到 0.1 秒：`_sleep_step` 按 0.5 秒醒来查一次，
段太短会落在同一个检查窗口里，测不出「按段推进」。
"""

import pytest

import weaknet as W

pytestmark = pytest.mark.integration

STEP_SEC = 1


def _make_combo(engine, steps, loop=False, name="测试组合"):
    r = engine.api.post("/api/combo", {"name": name, "loop": loop, "steps": steps})
    assert r.status == 200, r.body
    return r.body["id"]


def _two_steps():
    return [{"key": "4g", "seconds": STEP_SEC},
            {"key": "wifi", "seconds": STEP_SEC}]


def test_combo_plays_each_step_then_stops_at_last(engine):
    """按段推进；非循环组合播完停在末段，限速保持开启。"""
    cid = _make_combo(engine, _two_steps())
    assert engine.api.post("/api/preset", {"key": "c:" + cid}).status == 200
    assert engine.api.post("/api/run", {"enable": True}).body["limit_on"] is True

    # 第一段：step 从 1 开始（combo_state 用的是 1 起）
    assert engine.wait_status(lambda st: W.combo_state() is not None, timeout=5)
    first = W.combo_state()
    assert first["id"] == cid and first["total"] == 2 and first["step"] == 1, first

    # 推进到第二段
    assert engine.wait_status(lambda st: (W.combo_state() or {}).get("step") == 2,
                              timeout=5), "组合没有推进到第 2 段"
    second = W.combo_state()
    assert second["name"] == "测试组合" and second["loop"] is False

    # 播完：播放状态收掉，但限速仍然开着（停在最后一段，不是回直连）
    assert engine.wait_status(lambda st: W.combo_state() is None, timeout=6), \
        "组合播完后播放状态没收掉"
    st = engine.status()
    assert st["limit_on"] is True, "播完不该顺手把限速关掉"
    assert st["preset_key"] == "c:" + cid


def test_stop_mid_combo_cancels_runner(engine):
    """中途停：播放状态立刻消失，限速关闭，选中态保留。"""
    cid = _make_combo(engine, _two_steps())
    engine.api.post("/api/preset", {"key": "c:" + cid})
    engine.api.post("/api/run", {"enable": True})
    assert engine.wait_status(lambda st: W.combo_state() is not None, timeout=5)

    assert engine.api.post("/api/stop").status == 200
    assert W.combo_state() is None
    st = engine.status()
    assert st["limit_on"] is False
    assert st["preset_key"] == "c:" + cid, "停止不该丢掉用户选的组合"


def test_combo_runner_stops_when_combo_vanishes(engine):
    """播放途中组合被别的线程删掉（没走 stop_combo）：播放器要自己退出。

    真实场景是另一个窗口/脚本删了组合。不自己退出的话，`_sleep_step` 会一直
    等到这段睡满，而 `_combo_runner` 还会继续给已删除的组合改参数。
    """
    cid = _make_combo(engine, _two_steps())
    engine.api.post("/api/preset", {"key": "c:" + cid})
    engine.api.post("/api/run", {"enable": True})
    assert engine.wait_status(lambda st: W.combo_state() is not None, timeout=5)

    W.delete_combo(cid)                     # 绕过 stop_combo，模拟外部删除
    assert engine.wait_status(lambda st: W.combo_state() is None, timeout=5), \
        "组合被删后播放器没有自己退出"
    # 控制接口还得活着（组合播放把事件循环占死过一次，见 _combo_runner 注释）
    assert engine.api.get("/api/status").status == 200


def test_select_combo_with_all_scenes_gone_is_rejected(engine):
    """组合里的场景全没了：选择时就要报错，不能留一个播不了的选中态。"""
    up = engine.api.post("/api/upreset", {
        "name": "临时场景", "profile": {"down_kbps": 256}}).body
    pid = up["id"]
    cid = _make_combo(engine, [{"key": W.USER_PRESET_KEY_PREFIX + pid,
                                "seconds": STEP_SEC}])
    assert engine.api.post("/api/upreset/del", {"id": pid}).body["ok"] is True

    r = engine.api.post("/api/preset", {"key": "c:" + cid})
    assert r.status == 400, r.body
    assert "不可用" in r.body["error"], r.body
    # 失败后不能留下指向这支组合的选中态
    assert engine.status()["preset_key"] != "c:" + cid


def test_start_combo_twice_does_not_run_two_runners(engine):
    """换组合时先掐掉上一支：两个 Task 抢着改参数，界面上参数会来回跳。"""
    a = _make_combo(engine, _two_steps(), name="甲")
    b = _make_combo(engine, _two_steps(), name="乙")
    engine.api.post("/api/preset", {"key": "c:" + a})
    engine.api.post("/api/run", {"enable": True})
    assert engine.wait_status(lambda st: W.combo_state() is not None, timeout=5)

    engine.api.post("/api/preset", {"key": "c:" + b})
    assert engine.wait_status(lambda st: (W.combo_state() or {}).get("id") == b,
                              timeout=5), "没有切到第二支组合"
    assert W.G.combo_id == b
    assert engine.api.post("/api/stop").status == 200
    assert W.combo_state() is None


def test_combo_state_is_none_when_idle(engine):
    assert W.combo_state() is None
    cid = _make_combo(engine, _two_steps())
    assert W.combo_state() is None, "只建组合不该算「正在播放」"
    engine.api.post("/api/preset", {"key": "c:" + cid})
    assert W.combo_state() is None, "只选中不该算「正在播放」"


@pytest.mark.parametrize("mode,names,pname,want", [
    ("all", [], "chrome.exe", True),
    ("all", [], None, True),
    # only：名单内接管；查不到进程名时**不**接管（用户明确指定了名单）
    ("only", ["chrome.exe"], "chrome.exe", True),
    ("only", ["chrome.exe"], "wechat.exe", False),
    ("only", ["chrome.exe"], None, False),
    # exclude：名单外接管；查不到进程名时照常接管
    ("exclude", ["chrome.exe"], "chrome.exe", False),
    ("exclude", ["chrome.exe"], "wechat.exe", True),
    ("exclude", ["chrome.exe"], None, True),
])
def test_scope_hit_matrix(engine, mode, names, pname, want):
    """接管范围的三态语义。查不到进程名时的取舍是产品决策，这里钉死。"""
    W.set_scope(mode, names)
    assert W.scope_hit(pname) is want


def test_combo_direct_step_does_not_truncate_session(monkeypatch):
    """组合里的直连段不能截断会话：4G→直连→5G 整轮 30B 都在同一次测试里（复审 06）。"""
    import asyncio

    import wn_ctrl as C
    import wn_preset as P
    from conftest import reset_engine_state

    reset_engine_state()
    try:
        combo = {"id": "c1", "name": "含直连", "loop": False,
                 "steps": [{"key": "4g", "seconds": 1},
                           {"key": "direct", "seconds": 1},
                           {"key": "5g", "seconds": 1}]}
        monkeypatch.setattr(P, "find_combo",
                            lambda cid: combo if str(cid) == "c1" else None)
        monkeypatch.setattr(P, "scene_profile", W.build_preset_profile)

        seq = iter([10, 0, 20])

        async def _step(dur, cid):
            W.G.bytes_up += next(seq)

        monkeypatch.setattr(C, "_sleep_step", _step)

        async def go():
            await C.start_combo("c1")
            await W.G.combo_task
            return W.test_session_payload()

        sess = asyncio.run(go())
        assert sess["seq"] == 1, "直连段把会话截断了：%r" % sess
        assert sess["up"] == 30, "整轮 10+0+20 应计入同一会话：%r" % sess
        names = [s["profile"]["name"] for s in sess["scenes"]]
        assert names == [W.build_preset_profile(k)["name"]
                         for k in ("4g", "direct", "5g")], names
    finally:
        reset_engine_state()
