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
from pathlib import Path

import pytest

import weaknet as W


import wn_preset as P
import wn_ctrl as C
pytestmark = pytest.mark.unit

DEAD = [{"key": "u:00000001", "minutes": 1, "seconds": 0},
        {"key": "u:00000002", "minutes": 1, "seconds": 0}]
ROOT = Path(__file__).resolve().parent.parent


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


def test_android_share_propagates_closed_loop_trigger():
    """Android 共享也要带闭环规则：推送 / 接收 / 收件箱三处都不能漏。

    JDK 单测跑不了 org.json 的真实现，这里用源码接线门禁兜底；真正的
    JSON 往返由真机跨端对拍覆盖。
    """
    share = (ROOT / "android/src/com/weaknet/app/ShareNet.java").read_text(encoding="utf-8")
    combos = (ROOT / "android/src/com/weaknet/app/MyCombos.java").read_text(encoding="utf-8")
    assert 'o.put("trigger", it.trigger.toJson());' in share
    assert "cs.put(comboShareJson(it));" in share
    assert "MyCombos.Trigger trig = sharedTrigger(c);" in share
    assert "MyCombos.Trigger trig = sharedTrigger(item.combo);" in share
    assert share.count("steps, trig, true") == 3
    assert "boolean replaceTrigger" in combos
    assert "if (replaceTrigger || trigger != null)" in combos


def test_both_editors_are_authoritative_when_saving_trigger():
    """两端编辑器取消勾选保存必须清掉旧闭环规则。

    老入口 save(..., null) 表示「保留已有规则」；编辑器若不显式传「清空」，
    用户取消勾选保存后旧规则还会继续触发 —— 这是真实回归。
    """
    sheet = (ROOT / "android/src/com/weaknet/app/ComboSheet.java").read_text(encoding="utf-8")
    assert "name, cbLoop.isChecked(), steps, trig, true);" in sheet
    ctrl = (ROOT / "android/src/com/weaknet/app/CtrlServer.java").read_text(encoding="utf-8")
    assert 'boolean hasTrig = o.has("trigger") && !o.isNull("trigger");' in ctrl
    assert "trig, hasTrig);" in ctrl


def test_android_loss_hit_counted_once_and_summary_carries_trigger():
    """Android 丢包命中每个注入点只记一次；摘要与桌面一样带闭环规则。

    重复调用 recordLossHit 会让 loss_hits 翻倍、阈值提前一半触发（Windows 每个
    命中点只记一次）；摘要漏规则则只有桌面看得到闭环条件。源码门禁锁接线，
    计数行为另由真机闭环真流量用例覆盖。
    """
    app = ROOT / "android/src/com/weaknet/app"
    for name in ("Pipe.java", "TcpSession.java", "UdpSession.java"):
        src = (app / name).read_text(encoding="utf-8")
        hits = src.count(".hit(")
        recs = src.count("recordLossHit()")
        assert hits > 0 and recs == hits, "%s: 丢包命中 %d 处却记了 %d 次" % (name, hits, recs)

    weak = (app / "WeakNet.java").read_text(encoding="utf-8")
    combos = (app / "MyCombos.java").read_text(encoding="utf-8")
    assert 'sb.append("｜闭环：").append(c.trigger.text());' in weak
    assert "public String text()" in combos
    # 每段开始时清掉上一段的样本，否则新段第 1 秒就会被上一段的高延迟判越阈
    assert "rttSamples.clear();" in weak and "lossHits.clear();" in weak

    sheet = (app / "ComboSheet.java").read_text(encoding="utf-8")
    assert "SpecGen.CL_OPS" in sheet, "Android 编辑器也要能选 >= / <=，不能写死 >="
    assert "trig.op = (String) spTriggerOp.getSelectedItem();" in sheet
    assert 'trig.op = ">=";' not in sheet


def test_python_combo_summary_carries_closed_loop_text(tmp_store):
    """桌面组合摘要末尾带闭环规则（与 Android Trigger.text() 同格式）"""
    combo, _ = W.upsert_combo("摘要闭环", [{"key": "4g", "seconds": 30}],
                              trigger={"metric": "rtt_ms", "op": ">=",
                                       "threshold": 300, "action": "next"})
    assert W.combo_summary(combo).endswith("｜闭环：RTT >= 300.0 → 下一段")


def test_combo_runner_clears_trigger_samples_at_each_segment(engine, monkeypatch):
    """每段开始清空 RTT/丢包样本：上一段的实测值不能触发新段的闭环规则。"""
    import time
    combo = {"id": "segclear", "name": "两段", "loop": False,
             "steps": [{"key": "4g", "minutes": 0, "seconds": 30},
                       {"key": "5g", "minutes": 0, "seconds": 30}]}
    seen = []

    async def _noop_profile(*_a, **_k):
        return None

    async def _fake_sleep(dur, cid, on_tick=None):
        seen.append((len(W.G.rtt_samples), len(W.G.loss_hits)))
        W.G.rtt_samples.append((time.monotonic(), 999.0))   # 模拟本段积累
        W.G.loss_hits.append(time.monotonic())
        return None

    monkeypatch.setattr(C, "set_profile", _noop_profile)
    monkeypatch.setattr(C, "_sleep_step", _fake_sleep)
    monkeypatch.setattr(P, "find_combo", lambda cid: combo if str(cid) == combo["id"] else None)
    W.G.rtt_samples.clear()
    W.G.loss_hits.clear()

    async def _run():
        W.G.combo_task = asyncio.current_task()
        await W._combo_runner(combo)

    asyncio.run_coroutine_threadsafe(_run(), engine.loop).result(timeout=5)
    assert seen == [(0, 0), (0, 0)], seen


def test_desktop_editor_uncheck_clears_trigger(tmp_store):
    """桌面组合编辑器：取消勾选闭环后保存，旧规则必须真的消失；重新勾选则写入。"""
    import gui.comboeditor as CE

    class _Var:
        def __init__(self, v):
            self.v = v

        def get(self):
            return self.v

        def set(self, v):
            self.v = v

    class _Idx:
        def current(self):
            return 0

    class _Ed(CE.ComboEditorMixin):
        def reload_combo(self):
            pass

        def refresh(self):
            pass

        def _combo_reset_to_new(self, tip=""):
            pass

    ed = object.__new__(_Ed)
    ed.combo_name = _Var("闭环组合")
    ed.combo_loop = _Var(False)
    ed.combo_trigger_on = _Var(False)
    ed.combo_metric = _Var("rtt_ms")
    ed.combo_op = _Var(">=")
    ed.combo_threshold = _Var("300")
    ed.combo_action = _Var("next")
    ed._combo_rows = [{"keys": ["4g"], "cb": _Idx(), "mv": _Var("0"), "sv": _Var("10")}]
    ed._combo_editing = None

    trig = {"metric": "loss_hits", "op": ">=", "threshold": 5, "action": "stop"}
    combo, _ = W.upsert_combo("闭环组合", [{"key": "4g", "seconds": 10}], trigger=trig)
    ed._combo_editing = combo["id"]
    ed.combo_name.set(combo["name"])
    ed.save_combo()                       # 取消勾选 → 必须清空
    assert "trigger" not in P.find_combo(combo["id"])

    ed._combo_editing = combo["id"]
    ed.combo_name.set("闭环组合")
    ed.combo_trigger_on.set(True)         # 重新勾选 → 必须写入
    ed.combo_threshold.set("250")
    ed.save_combo()
    got = P.find_combo(combo["id"])
    assert got["trigger"]["metric"] == "rtt_ms"
    assert got["trigger"]["threshold"] == 250


def test_both_uis_show_closed_loop_help_from_single_source():
    """新增的闭环触发必须在两端界面上看得见说明，且共用 spec 真值源。

    桌面说明窗读 W.closed_loop_parts()；Android 说明窗读 SpecGen.CL_*。
    只用断言「接线存在」，真实渲染由截图 / 真机覆盖（JDK 测不了 TextView）。
    """
    notes_py = (ROOT / "gui/notes.py").read_text(encoding="utf-8")
    editor_py = (ROOT / "gui/comboeditor.py").read_text(encoding="utf-8")
    assert "W.closed_loop_parts()" in notes_py       # 桌面说明窗章节
    assert "cl_intro, _cl_tips = W.closed_loop_parts()" in editor_py  # 控件旁提示

    notes_java = (ROOT / "android/src/com/weaknet/app/ComboNotesSheet.java").read_text(
        encoding="utf-8")
    sheet_java = (ROOT / "android/src/com/weaknet/app/ComboSheet.java").read_text(
        encoding="utf-8")
    assert "SpecGen.CL_INTRO" in notes_java and "SpecGen.CL_TIPS" in notes_java
    assert "SpecGen.CL_INTRO" in sheet_java          # 闭环控件旁提示
    assert "showClosedLoopHelp" in sheet_java


def test_norm_combo_trigger_uses_spec_whitelist():
    """未知指标 / 比较符 / 动作不能存成「写了但永远不触发」的死规则"""
    assert P.norm_combo_trigger({"metric": "unknown", "op": ">=",
                                 "threshold": 1}) is None
    assert P.norm_combo_trigger({"metric": "rtt_ms", "op": "==",
                                 "threshold": 1}) is None
    t = P.norm_combo_trigger({"metric": "rtt_ms", "op": ">=", "threshold": 300})
    assert t["action"] == "next"
    assert t["window_sec"] >= 1
    assert t["min_samples"] >= 1


def test_trigger_rtt_median_cooldown_and_rearm():
    """RTT 取窗口中位数；触发后冷却，条件回落才重新武装"""
    import time
    now = time.monotonic()
    W.G.rtt_samples.clear()
    W.G.rtt_samples.extend([(now - 1, 400.0)] * 3)
    W.G.combo_trigger_last = 0.0
    W.G.combo_trigger_fired = False
    rule = {"metric": "rtt_ms", "op": ">=", "threshold": 300,
            "min_samples": 3, "cooldown_sec": 60}
    combo = {"trigger": rule}
    assert C._trigger_action(combo, {}) == "next"
    assert C._trigger_action(combo, {}) is None
    W.G.rtt_samples.clear()
    W.G.rtt_samples.extend([(now, 100.0)] * 3)
    assert C._trigger_action(combo, {}) is None
    assert W.G.combo_trigger_armed is True
    W.G.rtt_samples.clear()
    W.G.rtt_samples.extend([(now, 500.0)] * 3)
    W.G.combo_trigger_last = 0.0
    W.G.combo_trigger_fired = False
    assert C._trigger_action(combo, {}) == "next"


def test_trigger_loss_hits_and_fault_count():
    """丢包命中数与故障增量都取实测，不读配置值自证"""
    import time
    now = time.monotonic()
    W.G.loss_hits.clear()
    W.G.loss_hits.extend([now - 1] * 4)
    W.G.combo_trigger_last = 0.0
    W.G.combo_trigger_armed = True
    W.G.combo_trigger_fired = False
    assert C._trigger_action({"trigger": {"metric": "loss_hits", "op": ">=",
                                          "threshold": 3, "min_samples": 3,
                                          "action": "stop"}}, {}) == "stop"
    W.G.fault_cum["disconnect"] = W.G.fault_cum.get("disconnect", 0) + 5
    W.G.combo_trigger_last = 0.0
    W.G.combo_trigger_armed = True
    W.G.combo_trigger_fired = False
    assert C._trigger_action({"trigger": {"metric": "fault_count", "op": ">=",
                                          "threshold": 4, "min_samples": 3}},
                             {"disconnect": 0}) == "next"
    assert C._trigger_action({"trigger": {"metric": "fault_count", "op": ">=",
                                          "threshold": 4, "min_samples": 3}},
                             {"disconnect": W.G.fault_cum["disconnect"]}) is None


def test_trigger_first_fire_not_swallowed_when_monotonic_origin_near_zero(monkeypatch):
    """冷启动回归：time.monotonic() 起点 < cooldown 时（CI 临时 Linux 容器 /
    刚开机设备），last==0.0 不能被当成「刚触发、还在冷却」，首次触发必须生效。"""
    import time
    W.G.rtt_samples.clear()
    W.G.rtt_samples.extend([(5.0, 500.0)] * 3)   # 单调钟仅 5 秒，远小于冷却 60 秒
    W.G.combo_trigger_last = 0.0
    W.G.combo_trigger_armed = True
    W.G.combo_trigger_fired = False
    monkeypatch.setattr(time, "monotonic", lambda: 5.0)
    combo = {"trigger": {"metric": "rtt_ms", "op": ">=", "threshold": 300,
                         "min_samples": 3, "cooldown_sec": 60}}
    assert C._trigger_action(combo, {}) == "next"
    # 同一时刻再评一次必须进冷却（fired 已置 True）
    assert C._trigger_action(combo, {}) is None


def test_combo_trigger_survives_store_roundtrip():
    """闭环规则随组合落库；老入口不传 trigger 时不能把规则悄悄抹掉"""
    trig = {"metric": "loss_hits", "op": ">=", "threshold": 5, "action": "stop"}
    combo, _ = W.upsert_combo("闭环组合", [{"key": "4g", "seconds": 10}], trigger=trig)
    assert combo is not None
    found = P.find_combo(combo["id"])
    assert found["trigger"]["threshold"] == 5
    again, _ = W.upsert_combo("闭环组合", [{"key": "4g", "seconds": 10}],
                              cid=combo["id"])
    assert again["trigger"]["metric"] == "loss_hits"


def test_norm_combo_trigger_rejects_non_finite_threshold():
    """NaN/Inf/越界/布尔阈值会变成「永不触发」的死规则，入库前必须拒绝"""
    base = {"metric": "rtt_ms", "op": ">=", "action": "next"}
    for bad in (float("nan"), float("inf"), float("-inf"), -1, 1000001, True, "nan"):
        assert P.norm_combo_trigger(dict(base, threshold=bad)) is None, bad
    assert P.norm_combo_trigger(dict(base, threshold=0))["threshold"] == 0
    assert P.norm_combo_trigger(dict(base, threshold=1000000))["threshold"] == 1000000


def test_trigger_action_ignores_non_finite_threshold():
    """旧存档/直接构造的 NaN/Inf 规则不能靠比较恒 False 静默混过去"""
    combo = {"trigger": {"metric": "rtt_ms", "op": ">=",
                         "threshold": float("nan"), "min_samples": 1}}
    assert C._trigger_action(combo, {}) is None
    combo["trigger"]["threshold"] = float("inf")
    assert C._trigger_action(combo, {}) is None


def test_desktop_editor_rejects_non_finite_threshold(monkeypatch):
    """桌面编辑器输入 NaN/Inf 时必须提示并中止，不能落库成死规则"""
    import gui.comboeditor as CE

    class _Var:
        def __init__(self, v):
            self.v = v

        def get(self):
            return self.v

        def set(self, v):
            self.v = v

    class _Idx:
        def current(self):
            return 0

    class _Ed(CE.ComboEditorMixin):
        pass

    ed = object.__new__(_Ed)
    ed.combo_name = _Var("闭环组合")
    ed.combo_loop = _Var(False)
    ed.combo_trigger_on = _Var(True)
    ed.combo_metric = _Var("rtt_ms")
    ed.combo_op = _Var(">=")
    ed.combo_threshold = _Var("NaN")
    ed.combo_action = _Var("next")
    ed._combo_rows = [{"keys": ["4g"], "cb": _Idx(), "mv": _Var("0"), "sv": _Var("10")}]
    ed._combo_editing = None
    seen = []
    monkeypatch.setattr(CE.messagebox, "showinfo", lambda *a, **k: seen.append(a))
    ed.save_combo()
    assert seen and "0 到 1000000" in seen[0][1]
    assert ed._combo_editing is None


def test_delete_combo_and_stop_resets_active_and_direct(monkeypatch):
    """删当前播放的组合必须停播 + 切回直连（统一收口，GUI/API 共用）。"""
    import wn_ctrl as C
    import wn_state as S
    import wn_preset as P
    cid = "del_test_combo"
    combo = {"id": cid, "name": "待删组合", "loop": False,
             "steps": [{"key": "4g", "minutes": 0, "seconds": 5}]}
    monkeypatch.setattr(P, "get_combos", lambda: [combo])
    monkeypatch.setattr(P, "find_combo", lambda c: combo if str(c) == cid else None)
    monkeypatch.setattr(P, "delete_combo", lambda c: (True, []))
    G = S.G
    old_id, old_key, old_task = G.combo_id, G.preset_key, G.combo_task
    old_stop, old_setp = C.stop_combo, C.set_profile
    calls = []

    async def fake_stop():
        calls.append("stop")
        G.combo_id = None

    async def fake_setp(prof, key):
        calls.append(("set", key))
        G.preset_key = key

    monkeypatch.setattr(C, "stop_combo", fake_stop)
    monkeypatch.setattr(C, "set_profile", fake_setp)
    try:
        G.combo_id = cid
        G.preset_key = P.COMBO_KEY_PREFIX + cid
        ok, left = asyncio.run(C.delete_combo_and_stop(cid))
        assert ok is True and left == []
        assert calls == ["stop", ("set", "direct")]
        # 删非当前组合不触发停播
        calls.clear()
        G.combo_id = "other"
        G.preset_key = "4g"
        ok, _ = asyncio.run(C.delete_combo_and_stop(cid))
        assert ok is True and calls == []
    finally:
        G.combo_id, G.preset_key, G.combo_task = old_id, old_key, old_task
        monkeypatch.setattr(C, "stop_combo", old_stop)
        monkeypatch.setattr(C, "set_profile", old_setp)


def test_trigger_new_metrics_jitter_and_throughput(monkeypatch):
    """新增 jitter_ms / throughput_kbps 两指标：同口径、样本门槛、异常防御。"""
    import wn_ctrl as C
    import wn_state as S
    import wn_conf as CF
    assert "jitter_ms" in CF.CL_METRICS and "throughput_kbps" in CF.CL_METRICS
    import time
    G = S.G
    now = time.monotonic()
    combo = {"trigger": {"metric": "jitter_ms", "op": ">=", "threshold": 50,
                         "action": "next", "min_samples": 3, "window_sec": 10,
                         "cooldown_sec": 2}}
    G.rtt_samples.clear()
    G.rtt_samples.extend([(now, 100.0), (now, 200.0), (now, 300.0)])
    G.combo_trigger_armed = True
    G.combo_trigger_fired = False
    assert C._trigger_action(combo, {}) == "next"
    G.rtt_samples.clear()
    G.rtt_samples.extend([(now, 100.0)] * 3)
    G.combo_trigger_armed = True
    G.combo_trigger_fired = False
    assert C._trigger_action(combo, {}) is None

    combo["trigger"] = {"metric": "throughput_kbps", "op": "<=", "threshold": 500,
                        "action": "stop", "min_samples": 3, "window_sec": 10,
                        "cooldown_sec": 2}
    # 1s 内 10KB → 80 kbps <= 500 → stop
    G.bytes_samples.clear()
    G.bytes_samples.extend([(now - 1, 0), (now - 0.5, 5120), (now, 10240)])
    G.combo_trigger_armed = True
    G.combo_trigger_fired = False
    assert C._trigger_action(combo, {}) == "stop"
    # 1s 内 100KB → 800 kbps > 500 → 不触发
    G.bytes_samples.clear()
    G.bytes_samples.extend([(now - 1, 0), (now - 0.5, 51200), (now, 102400)])
    G.combo_trigger_armed = True
    G.combo_trigger_fired = False
    assert C._trigger_action(combo, {}) is None
    G.rtt_samples.clear()
    G.bytes_samples.clear()


def test_trigger_label_mapping_and_gui_advanced_fields(tmp_store, monkeypatch):
    """中文下拉标签与代码双向映射；双端编辑器高级三项保留且可改、非法拒绝。"""
    import wn_conf
    import gui.comboeditor as CE

    for m in wn_conf.CL_METRICS:
        lab = W.cl_code_to_label("metric", m)
        assert lab != m and W.cl_label_to_code("metric", lab) == m
        assert W.cl_label_to_code("metric", m) == m      # 传原始代码兼容
    assert W.cl_metric_labels()[0].startswith("RTT")
    assert W.cl_action_labels()[1] == "停止 (stop)"
    assert W.cl_label_to_code("action", "跳下一段 (next)") == "next"

    class _Var:
        def __init__(self, v):
            self.v = v

        def get(self):
            return self.v

        def set(self, v):
            self.v = v

    class _Idx:
        def current(self):
            return 0

    class _Ed(CE.ComboEditorMixin):
        def __init__(self):
            self.reload_combo = lambda: None
            self.refresh = lambda: None
            self._combo_reset_to_new = lambda tip="": None

        def scene_name(self, k):
            return k

    steps = [{"key": "4g", "minutes": 0, "seconds": 10}]
    combo, _ = W.upsert_combo("高级闭环组合", steps, trigger={
        "metric": "throughput_kbps", "op": "<=", "threshold": 500, "action": "stop",
        "window_sec": 30, "min_samples": 5, "cooldown_sec": 15})
    trig = combo["trigger"]
    assert (trig["window_sec"], trig["min_samples"], trig["cooldown_sec"]) == (30, 5, 15)

    ed = _Ed()
    ed.combo_name = _Var(combo["name"])
    ed.combo_loop = _Var(False)
    ed.combo_trigger_on = _Var(True)
    ed.combo_metric = _Var(W.cl_code_to_label("metric", trig["metric"]))
    ed.combo_op = _Var("<=")
    ed.combo_threshold = _Var("480")
    ed.combo_action = _Var(W.cl_code_to_label("action", trig["action"]))
    # 模拟编辑器界面装载高级三项（而非新建空字典丢字段）
    ed.combo_window_sec = _Var(str(trig["window_sec"]))
    ed.combo_min_samples = _Var(str(trig["min_samples"]))
    ed.combo_cooldown_sec = _Var(str(trig["cooldown_sec"]))
    ed._combo_rows = [{"keys": ["4g"], "cb": _Idx(), "mv": _Var("0"), "sv": _Var("10")}]
    ed._combo_editing = combo["id"]
    ed.save_combo()
    got = P.find_combo(combo["id"])["trigger"]
    assert (got["window_sec"], got["min_samples"], got["cooldown_sec"]) == (30, 5, 15)
    assert got["threshold"] == 480 and got["metric"] == "throughput_kbps"

    # 改高级三项 → 生效；中文标签选择映射回代码
    ed.combo_metric.set("抖动 (jitter_ms)")
    ed.combo_action.set("跳下一段 (next)")
    ed.combo_window_sec.set("20")
    ed.combo_min_samples.set("4")
    ed.combo_cooldown_sec.set("8")
    ed.save_combo()
    got2 = P.find_combo(combo["id"])["trigger"]
    assert got2["metric"] == "jitter_ms" and got2["action"] == "next"
    assert (got2["window_sec"], got2["min_samples"], got2["cooldown_sec"]) == (20, 4, 8)

    # 非法高级值拒绝保存，原规则不动
    infos = []
    monkeypatch.setattr(CE.messagebox, "showinfo", lambda *a, **k: infos.append(a))
    for bad in ("3.5", "0", "9999"):
        ed.combo_window_sec.set(bad)
        ed.save_combo()
    assert len(infos) == 3
    assert P.find_combo(combo["id"])["trigger"]["window_sec"] == 20


def test_structured_closed_loop_events_recorded_and_in_status(monkeypatch):
    """触发写结构化环形记录并进入 status_payload；文案 msg 保持兼容旧脚本。"""
    import time
    import wn_ctrl as C
    import wn_snapshot as SN
    from wn_state import G
    G.closed_loop_events.clear()
    now = time.monotonic()
    G.rtt_samples.clear()
    G.rtt_samples.extend([(now - 0.1, 200.0), (now, 400.0), (now + 0.01, 250.0)])
    G.combo_trigger_armed = True
    G.combo_trigger_fired = False
    monkeypatch.setattr("time.time", lambda: 1700000000.0)
    combo = {"trigger": {"metric": "rtt_ms", "op": ">=", "threshold": 250, "action": "stop"}}
    assert C._trigger_action(combo, {}) == "stop"
    assert len(G.closed_loop_events) == 1
    rec = G.closed_loop_events[-1]
    assert rec["metric"] == "rtt_ms" and rec["action"] == "stop" and rec["samples"] == 3
    snap = SN.status_payload()
    assert snap["closed_loop_events"][-1]["metric"] == "rtt_ms"
    # 事件流仍保留「闭环触发：」前缀供旧脚本/在线验收计数
    assert any("闭环触发：" in e["msg"] for e in snap["events"])
    G.closed_loop_events.clear()


def test_down_byte_samples_fixed_cadence_throttle():
    """字节快照按固定 200ms 节拍节流，300 点可覆盖 60s，而不是被高频写刷成零点几秒。"""
    import wn_state as WS
    from wn_state import G
    G.bytes_samples.clear()
    G.bytes_sample_last = 0.0
    G.bytes_down = 0
    # 模拟 1 秒内 1000 次高频写：若每次 append 会挤满 300 点且 dt 只覆盖 1s 的尾部
    for i in range(1000):
        G.bytes_down += 1024
        WS.sample_down_bytes(now=10.0 + i * 0.001)
    # 1 秒跨度、200ms 节拍 → 首点 10.0 + 5 个间隔点（10.2..11.0 在 11.0 边界上）
    assert 4 <= len(G.bytes_samples) <= 6
    span = G.bytes_samples[-1][0] - G.bytes_samples[0][0]
    assert 0.8 <= span <= 1.01

    # 模拟 100KB/s 恒定写 60s：首尾差 / dt ≈ 100KB/s（按 kbps = B*8/1024/s = 800 kbps）
    G.bytes_samples.clear()
    WS.reset_down_byte_samples()
    G.bytes_down = 0
    for step in range(300):
        t = 100.0 + step * 0.2
        G.bytes_down += 20480        # 每 0.2s 下行 20KB = 100 KB/s = 800 kbps
        WS.sample_down_bytes(now=t)
    pts = list(G.bytes_samples)
    bps = (pts[-1][1] - pts[0][1]) * 8.0 / (pts[-1][0] - pts[0][0])
    assert abs(bps - 800.0 * 1024) < 1.0      # 恒速 800 kbps，不被瞬时脉冲带偏
    WS.reset_down_byte_samples()
    assert len(G.bytes_samples) == 0 and G.bytes_sample_last == 0.0
