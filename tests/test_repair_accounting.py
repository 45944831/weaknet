"""Behavioral regressions for stop cutoffs, write outcomes and half-close order."""
import asyncio
import types
import time

import pytest

pytestmark = pytest.mark.unit

import weaknet as W
import wn_data as data
import report_gen as report
from conftest import reset_engine_state


@pytest.fixture(autouse=True)
def fresh():
    reset_engine_state()
    yield
    reset_engine_state()


class Writer:
    def __init__(self, failure=None):
        self.failure = failure
        self.eofs = 0

    def write(self, block):
        if self.failure == "write":
            raise OSError("write failed")

    async def drain(self):
        if self.failure == "drain":
            raise OSError("drain failed")

    def write_eof(self):
        self.eofs += 1


@pytest.mark.parametrize("failure", ["write", "drain", None])
def test_write_outcome_is_counted_after_local_success(failure):
    ctx = data.ConnCtx()
    out = data.MeteredWriter(Writer(failure), ctx, "up")
    async def go():
        out.write(b"abc")
        assert W.G.bytes_up == 0
        await out.drain()
    if failure:
        with pytest.raises(OSError):
            asyncio.run(go())
        assert W.G.bytes_up == 0
        assert W.G.metrics["write_failed"]["up"] == 3
    else:
        asyncio.run(go())
        assert W.G.bytes_up == 3
        assert W.G.metrics["write_succeeded"]["up"] == 3


def test_stop_freezes_export_and_next_session_has_new_baseline():
    async def go():
        p = W.default_profile()
        p["down_kbps"] = 500
        await W.set_profile(p, "custom")
        # This connection already existed when this session began.
        ctx = data.ConnCtx()
        data._record_stage(ctx, "down", 1024, "accepted")
        await data.write_block(Writer(), b"a" * 1024, ctx, "down")
        await W.set_limit(False)
        first = W.test_session_payload()
        assert first["state"] == "closed" and first["down"] == 1024
        assert first["total"] == 0 and first["participants"] == 1
        await data.write_block(Writer(), b"after stop", ctx, "down")
        assert W.test_session_payload() == first
        first["scenes"][0]["profile"]["down_kbps"] = 999
        assert W.test_session_payload()["scenes"][0]["profile"]["down_kbps"] == 500
        payload = W.status_payload()
        assert report.has_controlled_sample(0, payload["session"], payload)
        assert "存量连接" in report.conclusion(payload, {})
        await W.set_limit(True)
        second = W.test_session_payload()
        assert second["seq"] == 2 and second["down"] == 0
        assert second["participants"] == 0
        await W.set_limit(False)
    asyncio.run(go())


def test_scenes_survive_event_ring_and_preserve_revisits():
    W.begin_test_session()
    for i in range(360):
        p = W.default_profile()
        p["name"] = "A" if i % 2 == 0 else "B"
        p["down_kbps"] = i + 1
        W.record_test_scene(p, "custom")
        W.log_event("connect", "noise")
    payload = W.status_payload()
    assert len(payload["events"]) == 60
    assert len(payload["session"]["scenes"]) == 360
    assert len(report.scene_sequence(report.report_events(payload))) == 360


def test_bypass_alone_is_not_a_controlled_sample():
    W.begin_test_session()
    ctx = data.ConnCtx()
    ctx.fixed = True
    data._record_stage(ctx, "down", 99, "accepted")
    data._count_bytes(ctx, "down", 99)
    p = W.status_payload()
    assert p["session"]["bypass"] == 99
    assert not report.has_controlled_sample(0, p["session"], p)


def test_idle_flap_only_is_not_a_controlled_sample():
    """只开周期断网、没有任何连接/字节：空闲切换不是样本，不能判有效（复审 05）。"""
    W.begin_test_session()
    W.log_event("flap", "网络切换：全部连接中断 1s")
    W.log_event("flap", "网络恢复")
    p = W.status_payload()
    sess = p["session"]
    assert sess["total"] == 0 and sess["up"] == 0 and sess["down"] == 0
    assert sess["faults"]["flap"] == 2
    assert not report.has_controlled_sample(0, sess, p)
    assert "尚未捕获" in report.conclusion(p, {})


def test_request_fault_without_bytes_is_still_a_sample():
    """真实请求因拒连/DNS 故障没有传输字节：有请求依据的故障仍算样本（复审 05）。"""
    W.begin_test_session()
    W.log_event("reject", "模拟拒连：http://example.com/")
    p = W.status_payload()
    assert report.has_controlled_sample(0, p["session"], p)


def test_background_write_failure_reaches_close_instead_of_successful_eof():
    async def go():
        ctx = data.ConnCtx()
        dl = data.DelayLine(data.MeteredWriter(Writer("drain"), ctx, "down")).start()
        await dl.submit(b"tail", 0.001, W.G.gen)
        with pytest.raises(OSError, match="drain failed"):
            await dl.aclose(timeout=1)
        assert W.G.bytes_down == 0
        assert W.G.metrics["write_failed"]["down"] == 4
        assert dl.pending == 0
    asyncio.run(go())


def test_abort_accounts_held_queued_and_waiting_current_block():
    async def go():
        ctx = data.ConnCtx()
        dl = data.DelayLine(data.MeteredWriter(Writer(), ctx, "down")).start()
        await dl.submit(b"current", 10, W.G.gen)
        await asyncio.sleep(0)
        assert dl.q.empty() and dl.pending == 7
        await dl.submit(b"queued", 10, W.G.gen)
        await dl.submit(b"held", 10, W.G.gen, reorder=True)
        dl.abort()
        await dl.aclose(timeout=1)
        assert dl.pending == 0
        assert W.G.metrics["discarded"]["down"] == 17
        assert W.G.bytes_down == 0
    asyncio.run(go())


@pytest.mark.parametrize("first", ["up", "down"])
@pytest.mark.parametrize("second_fails", [False, True])
def test_second_completed_direction_gets_same_fin_and_failure_handling(monkeypatch, first, second_fails):
    async def go():
        entered = asyncio.Event()
        async def fake_pipe(reader, writer, prof, direction, ctx):
            if direction == first:
                entered.set()
                return
            await entered.wait()
            await asyncio.sleep(0.01)
            if second_fails:
                raise OSError("second direction failed")
        monkeypatch.setattr(data, "pipe", fake_pipe)
        up, down = Writer(), Writer()
        ctx = types.SimpleNamespace(last_active=time.monotonic())
        await asyncio.wait_for(W.run_tunnel(ctx, None, up, None, down, {}), 2)
        first_writer, second_writer = (up, down) if first == "up" else (down, up)
        assert first_writer.eofs == 1
        assert second_writer.eofs == (0 if second_fails else 1)
    asyncio.run(go())
