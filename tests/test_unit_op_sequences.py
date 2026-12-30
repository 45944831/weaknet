# -*- coding: utf-8 -*-
"""操作序列矩阵：跨操作时序的回归守护（第 1 轮）。

矩阵（见 docs/op-matrix.md）把「有副作用的操作」两两组合，逐格问「先后执行
会怎样」。这里的每一条都对应一个真实用户动作序列，而不是单函数分支：

  * 运行中调参 → 停止 → 再开启：参数必须还在（否则前后两次测的不是同一套）；
  * 运行中切「直连」：开关必须真的关掉（否则界面显示弱网、实际零限制）；
  * 开启时目标组合已失效且没有历史场景：不能谎报「已开启」；
  * 停止态选场景：只记草稿、不碰流量（防回归）；
  * 组合播放中停止：不把「当前段参数」存成某个场景的草稿（会污染下次开启）。

两条红线不变：弱网开启不加访问码 / 鉴权，不增加任何测试门槛。
"""
import pytest

import weaknet as W
from conftest import reset_engine_state
from support import run_async

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fresh():
    reset_engine_state()
    try:
        yield
    finally:
        reset_engine_state()


def _prof(**kw):
    p = W.default_profile()
    p.update(kw)
    return p


def test_runtime_tuned_params_survive_stop_then_start():
    """选 4G → 把延迟调到 800 → 停止 → 再开启，必须还是 800。

    旧行为：关闭时按 preset_key 重建，回到预设 60ms，用户刚调的值被静默覆盖。
    """
    async def go():
        await W.set_limit(True)
        await W.set_profile(_prof(latency_down_ms=800, name="调过"), "4g")
        assert W.G.profile["latency_down_ms"] == 800
        await W.set_limit(False)
        await W.set_limit(True)
        return W.G.profile["latency_down_ms"]

    assert run_async(go()) == 800


def test_switching_to_direct_scene_turns_switch_off():
    """运行中点「直连」这一档：开关必须关掉，而不是显示开启 + 零限制。"""
    async def go():
        await W.set_limit(True)
        await W.select_scene(_prof(name="直连（不限制）"), "direct")
        return W.G.limit_on, W.G.profile["latency_down_ms"]

    on, delay = run_async(go())
    assert on is False
    assert delay == 0


def test_enable_with_missing_combo_and_no_history_stays_off():
    """选中的组合被删、又没有历史场景可回落：开关不能停在「已开启」。"""
    W.G.preset_key = W.COMBO_KEY_PREFIX + "99"
    W.G.last_profile = None

    async def go():
        await W.set_limit(True)
        return W.G.limit_on

    assert run_async(go()) is False


def test_select_while_stopped_only_keeps_draft():
    """停止态选场景：只记草稿，不碰流量（这是「不偷偷开始测试」的底线）。"""
    async def go():
        await W.select_scene(_prof(latency_down_ms=650, name="草稿"), "4g")
        return (W.G.limit_on, W.G.profile["latency_down_ms"],
                dict(W.G.pending_profile or {}), W.G.pending_key)

    on, live_delay, draft, key = run_async(go())
    assert on is False
    assert live_delay == 0          # 引擎参数没动
    assert draft["latency_down_ms"] == 650
    assert key == "4g"


def test_stopped_draft_survives_restart_with_version(tmp_store):
    """W4/W12：停止态草稿带版本落 settings，冷启动恢复，开启时按草稿生效。

    用户停止后把延迟调到 800、**没点开启**就关程序，下次启动仍保留这份草稿，
    点「开启限速」应施加 800 而不是直连默认值。旧版本/坏结构的草稿一律丢弃，
    不让坏存档进引擎（版本化迁移策略）。
    """
    async def go(profile, key):
        await W.select_scene(profile, key)
        return dict(W.G.pending_profile or {})

    assert run_async(go(_prof(latency_down_ms=800, name="未开启"), "custom"))["latency_down_ms"] == 800

    d = W.load_settings()
    d["user_name"] = "tester"
    assert W.save_settings(d) is True
    saved = W.load_settings()
    assert saved["user_name"] == "tester"
    draft = saved.get("stopped_draft")
    assert isinstance(draft, dict) and draft.get("version") == 1
    assert draft["key"] == "custom" and draft["profile"]["latency_down_ms"] == 800

    # 冷启动：G 回到默认（真实进程重启就是这个效果），再走 serve() 的启动装载
    reset_engine_state()
    assert W.G.pending_profile is None and W.G.pending_key == ""
    assert W.G.profile["latency_down_ms"] == 0
    W.init_identity()
    assert W.G.pending_key == "custom" and W.G.preset_key == "custom"
    assert W.G.pending_profile["latency_down_ms"] == 800
    assert W.load_settings()["user_name"] == "tester", "设置本身仍应保留"

    # 恢复后点「开启限速」按草稿落地，并清理已落地的草稿
    assert run_async(W.set_limit(True)) is True
    assert W.G.profile["latency_down_ms"] == 800
    assert "stopped_draft" not in W.load_settings()


def test_stopped_draft_bad_version_is_discarded(tmp_store):
    """版本不符/结构损坏的草稿必须安全丢弃，不能把坏数据灌进引擎。"""
    d = W.load_settings()
    d["user_name"] = "keep"
    d["stopped_draft"] = {"version": 0, "key": "custom",
                          "profile": {"latency_down_ms": 99999}}
    assert W.save_settings(d) is True
    assert W.init_identity() is None
    assert W.G.pending_profile is None and W.G.pending_key == ""
    assert "stopped_draft" not in W.load_settings()
    assert W.load_settings()["user_name"] == "keep"


def test_stop_while_combo_does_not_cache_step_profile():
    """组合播放中关闭：当前段参数不能存成草稿，否则下次开启会盖掉播放器。"""
    ckey = W.COMBO_KEY_PREFIX + "1"

    async def go():
        await W.set_limit(True)
        await W.set_profile(_prof(latency_down_ms=300, name="组合段"), ckey)
        await W.set_limit(False)
        return W.G.pending_profile

    assert run_async(go()) is None


def test_stopped_draft_combo_key_is_discarded(tmp_store):
    """手改 settings 把草稿 key 改成 c: 组合 key 时，load_draft 必须丢弃。"""
    d = W.load_settings()
    d["user_name"] = "keep"
    d["stopped_draft"] = {"version": 1, "key": "c:abc123",
                          "profile": {"latency_down_ms": 800}}
    assert W.save_settings(d) is True
    assert W.init_identity() is None
    assert W.G.pending_profile is None and W.G.pending_key == ""
    assert "stopped_draft" not in W.load_settings()
    assert W.load_settings()["user_name"] == "keep"
