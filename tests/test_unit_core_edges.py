# -*- coding: utf-8 -*-
"""核心小模块的异常/边界路径回归：wn_conf / wn_spec / wn_store / wn_proc /
wn_metrics / wn_ctrl_http / wn_ctrl / report_gen。

覆盖的是「出错/坏输入时仍按契约返回」的分支：规格缺失要报可读错误、
锁忙要抛 TimeoutError、坏 burst_len 按 1 处理、组合切换要停旧任务、
报告解读遇到坏数值按 0 兜底。
"""
import asyncio
import os
import shutil
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

import report_gen as R
import weaknet as W
import wn_base as B
import wn_ctrl as CT
import wn_ctrl_http as CH
import wn_metrics as M
import wn_preset as P
import wn_proc as PR
import wn_spec as SP
import wn_store as ST
from _report_gen_support import base_payload
from conftest import reset_engine_state
from support import run_async

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _fresh():
    reset_engine_state()
    try:
        yield
    finally:
        reset_engine_state()


# ---------------------------------------------------------------- wn_conf

def test_missing_spec_file_raises_readable_runtime_error(tmp_path):
    """规格文件缺失时 import 要报「规格文件读取失败」，不能是裸 FileNotFoundError。"""
    shutil.copy(ROOT / "wn_conf.py", tmp_path / "wn_conf.py")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([sys.executable, "-c", "import wn_conf"],
                       cwd=str(tmp_path), env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=30)
    assert p.returncode != 0
    assert "规格文件读取失败" in p.stderr


# ---------------------------------------------------------------- wn_spec

def test_loss_state_reset_clears_bad_flag():
    st = SP.LossState()
    st.bad = True
    st.reset()
    assert st.bad is False


def test_loss_state_hit_tolerates_bad_burst_len():
    """burst_len 传非数字（老存档/坏请求）按 1 处理，不能 ValueError。"""
    st = SP.LossState()
    assert st.hit(100, burst_len="not-a-number") is True


# ---------------------------------------------------------------- wn_metrics

def test_record_stage_ignores_zero_bytes(monkeypatch):
    monkeypatch.setattr(W.G, "metrics", {})
    ctx = types.SimpleNamespace(fixed=False, metric_id=1)
    M._record_stage(ctx, "down", 0, "accepted")
    assert W.G.metrics == {}


# ---------------------------------------------------------------- wn_ctrl_http

def test_ctrl_host_rejects_invalid_ipv6_literal():
    assert CH._ctrl_host_is_loopback("[::zz]") is False
    assert CH._ctrl_host_is_loopback("[::1]") is True


def test_parse_json_returns_none_on_bad_body():
    assert CH._parse_json(b"{not json") is None
    assert CH._parse_json(b'{"a": 1}') == {"a": 1}


# ---------------------------------------------------------------- wn_proc

def test_proc_name_of_peer_returns_none_when_not_windows(monkeypatch):
    monkeypatch.setattr(B, "IS_WIN", False)
    assert PR.proc_name_of_peer(1234, 5678) is None


def test_proc_name_of_peer_returns_none_after_all_retries(monkeypatch):
    """重试期间连接表一直查不到该行：全部重试后返回 None，不能无限等。"""
    monkeypatch.setattr(B, "IS_WIN", True)
    monkeypatch.setattr(B, "_tcp_rows", lambda: [])
    monkeypatch.setattr(B.time, "sleep", lambda _s: None)
    monkeypatch.setitem(PR._TCP_PID_MAP_CACHE, "map", {})
    monkeypatch.setitem(PR._TCP_PID_MAP_CACHE, "at", 0.0)
    assert PR.proc_name_of_peer(1234, 5678) is None


# ---------------------------------------------------------------- wn_store

def test_file_transaction_raises_when_lock_busy(tmp_path):
    """另一线程持有同一路径的事务锁时，timeout 内拿不到要抛 TimeoutError。"""
    target = tmp_path / "busy.lock"
    held = threading.Event()
    release = threading.Event()

    def holder():
        with ST.file_transaction(target, timeout=5):
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    try:
        assert held.wait(3)
        with pytest.raises(TimeoutError, match="存储事务繁忙"):
            with ST.file_transaction(target, timeout=0.05):
                pass
    finally:
        release.set()
        t.join(3)


@pytest.mark.skipif(os.name != "nt", reason="msvcrt 字节锁仅 Windows")
def test_file_transaction_retries_file_lock_until_timeout(tmp_path):
    """文件字节锁被别的句柄占着：要重试到 timeout 再报「其他实例正在操作」。"""
    import msvcrt

    target = tmp_path / "locked.lock"
    with ST.file_transaction(target, timeout=2):
        pass
    holder = open(target, "r+b")
    try:
        holder.seek(0)
        msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1)
        with pytest.raises(TimeoutError, match="其他实例正在操作接管记录"):
            with ST.file_transaction(target, timeout=0.12):
                pass
    finally:
        holder.seek(0)
        try:
            msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        holder.close()


# ---------------------------------------------------------------- wn_ctrl

def test_select_scene_stops_playing_combo():
    """手动点别的场景：正在播放的组合必须先停下，不能到点把场景抢回去。"""
    async def go():
        W.G.combo_task = asyncio.create_task(asyncio.sleep(10))
        W.G.combo_id = 7
        res = await CT.select_scene(W.default_profile(), "custom")
        return res, W.G.combo_task

    res, task = run_async(go())
    assert res is False
    assert task is None


def test_stop_combo_noop_without_task():
    async def go():
        W.G.combo_task = None
        return await CT.stop_combo()

    assert run_async(go()) is None


def test_select_combo_unknown_raises_keyerror(monkeypatch):
    monkeypatch.setattr(P, "find_combo", lambda _cid: None)
    with pytest.raises(KeyError):
        run_async(CT.select_combo(987654321))


def test_stop_combo_swallows_task_exception():
    """组合任务自己抛了普通异常：stop_combo 仍要收干净，不把异常抛给调用方。"""
    async def boom():
        raise RuntimeError("combo broke")

    async def go():
        t = asyncio.create_task(boom())
        await asyncio.sleep(0)
        W.G.combo_task = t
        return await CT.stop_combo()

    assert run_async(go()) is None
    assert W.G.combo_task is None


def test_combo_runner_ends_session_when_last_step_is_direct(monkeypatch):
    """组合播完且末段是直连：要结束本次测试会话，后续直连流量不能再计入。"""
    combo = {"id": "5", "name": "直连收尾", "loop": False,
             "steps": [{"key": "direct", "minutes": 0, "seconds": 0}]}
    monkeypatch.setattr(P, "find_combo", lambda _cid: combo)
    monkeypatch.setattr(P, "scene_profile", lambda _key: W.default_profile())

    async def go():
        W.G.test_seq = 1
        W.G.test_open = True
        W.G.combo_task = asyncio.current_task()
        await CT._combo_runner(combo)
        return W.G.test_open, W.G.combo_task

    test_open, combo_task = run_async(go())
    assert test_open is False
    assert combo_task is None


# ---------------------------------------------------------------- report_gen

def test_redact_keeps_version_like_out_of_range_number():
    """形似 IP 但某段超过 255 的版本号原样保留，不能被掩码。"""
    assert R.redact_text("构建 1.2.3.400") == "构建 1.2.3.400"


def test_scene_name_takes_combo_name_inside_brackets():
    """「播放组合：「名字」：摘要」只取括号里的名字，不把摘要塞进场景名。"""
    assert R.scene_name("播放组合：「三连」：摘要") == "三连"


def test_conclusion_multi_scene_with_faults():
    """依次测过多个场景且注入过故障：结论要同时点出场景序列与故障。"""
    p = base_payload(
        limit_on=True, profile={"name": "4G LTE"},
        events=[{"type": "config", "msg": "切换场景：4G LTE"},
                {"type": "config", "msg": "切换场景：高丢包（30% 丢包）"},
                {"type": "dns", "msg": "模拟 DNS 故障"}],
        stats={"total": 5, "active": 0, "up": 0, "down": 1024,
               "bypass": 0, "uptime": 10})
    c = R.conclusion(p, R.summarize_events(p["events"]))
    assert "本次依次测过" in c and "DNS 故障" in c


def test_interp_validity_tolerates_non_numeric_history_total():
    """payload.stats.total 是坏字符串时按 0 处理，不能崩掉解读。"""
    session = {"seq": 1, "started_at": 1700000000, "elapsed": 1,
               "total": 0, "up": 0, "down": 0}
    verdict, lines = R._interp_validity(0, session, False, [],
                                        {"stats": {"total": "bad"}})
    assert verdict == "empty"
    assert lines and "数据有效性" in lines[0]
    assert all("历史连接" not in line for line in lines)


def test_interp_params_skips_entries_without_key():
    lines = R._interp_params(
        [{"key": None, "label": "坏条目"},
         {"key": "down_kbps", "label": "下行带宽", "default": 0, "unit": " kbps"}],
        {"down_kbps": 8000})
    # _cell 会 strip 掉单位前的空格，所以拼出来是「下行带宽=8000kbps」
    assert lines == ["**参数变更**：下行带宽=8000kbps。"]
