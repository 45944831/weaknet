# -*- coding: utf-8 -*-
"""T10 方案 2：PC 侧后台轮询「接管记录存在 + 设备重连」自动还原。

真值来源：`usb_autorestore.py` 的归属铁律（绝不碰其它存活实例的记录）与
`docs/handoff-tasks.md` T10 方案 2（需线程与并发/多实例保护）。
"""
import time

import pytest

import usb_autorestore as AR
from gui.usb import UsbMixin

pytestmark = pytest.mark.unit

MY_PID = 10001
OTHER_PID = 20002
DEAD_PID = 30003


def _rec(pid, port=18931):
    return {"pid": pid, "port": port, "proxy": "127.0.0.1:%d" % port,
            "prev": {"http_proxy": ""}}


def _alive(pid):
    return int(pid) == OTHER_PID


# ---------------------------------------------------------------- 纯决策

def test_stale_dead_pid_online_is_target():
    recs = {"A": _rec(DEAD_PID), "B": _rec(OTHER_PID), "C": _rec(MY_PID)}
    got = AR.restore_targets(recs, ["A", "B", "C"], MY_PID, _alive,
                             seen_offline={"C"})
    assert got == [("A", 18931), ("C", 18931)]


def test_other_live_instance_never_touched():
    recs = {"B": _rec(OTHER_PID)}
    assert AR.restore_targets(recs, ["B"], MY_PID, _alive,
                              seen_offline={"B"}) == []


def test_own_live_record_only_after_offline_transition():
    recs = {"C": _rec(MY_PID)}
    assert AR.restore_targets(recs, ["C"], MY_PID, _alive) == []
    assert AR.restore_targets(recs, ["C"], MY_PID, _alive,
                              seen_offline=set()) == []
    assert AR.restore_targets(recs, ["C"], MY_PID, _alive,
                              seen_offline={"C"}) == [("C", 18931)]


def test_offline_device_is_not_target():
    recs = {"A": _rec(DEAD_PID), "C": _rec(MY_PID)}
    assert AR.restore_targets(recs, [], MY_PID, _alive,
                              seen_offline={"A", "C"}) == []


def test_alive_check_exception_fails_closed():
    def selective(pid):
        if int(pid) == OTHER_PID:
            raise RuntimeError("pid 查询失败")
        return False

    def boom(pid):
        raise RuntimeError("pid 查询失败")

    recs = {"A": _rec(DEAD_PID), "B": _rec(OTHER_PID)}
    assert AR.restore_targets(recs, ["A", "B"], MY_PID, selective) == [("A", 18931)]
    assert AR.restore_targets(recs, ["A", "B"], MY_PID, boom) == []


def test_no_pid_legacy_record_treated_as_stale():
    assert AR.restore_targets({"A": _rec(None)}, ["A"], MY_PID, _alive) == [("A", 18931)]
    assert AR.restore_targets({"A": _rec(None)}, ["A"], MY_PID, _alive,
                              include_stale_online=False) == []


def test_targets_sorted_and_deduped():
    recs = {"b": _rec(DEAD_PID, 18932), "a": _rec(DEAD_PID, 18931)}
    assert AR.restore_targets(recs, ["b", "a"], MY_PID, _alive) == [
        ("a", 18931), ("b", 18932)]


# ---------------------------------------------------------------- 轮询器

def _make(records, online, calls, adb="adb", devices_error=None,
          disconnect_impl=None, alive_fn=None):
    state = {"devices": dict(records)}
    events = []
    logs = []

    def load_state():
        return {"devices": dict(state["devices"])}

    def list_devices(_adb):
        if devices_error is not None:
            raise devices_error
        return {"devices": [{"serial": s} for s in online]}

    def disconnect(_adb, serial, port=None, timeout=None):
        calls.append((serial, port, timeout))
        if disconnect_impl is not None:
            return disconnect_impl(serial, port)
        state["devices"].pop(serial, None)
        return {"ok": True, "state": "restored", "msg": "已恢复手机直连"}

    ar = AR.AutoRestorer(
        adb_fn=lambda: adb,
        list_devices=list_devices,
        disconnect=disconnect,
        load_state=load_state,
        alive_fn=alive_fn or _alive,
        interval=0.02,
        on_done=lambda s, r: events.append((s, r)),
        log_fn=logs.append,
        my_pid=MY_PID)
    return ar, state, events, logs


def test_poll_once_restores_stale_and_emits():
    ar, state, events, logs = _make({"A": _rec(DEAD_PID), "B": _rec(OTHER_PID)},
                                    ["A", "B"], [])
    items = ar.poll_once()
    assert len(items) == 1 and items[0][0] == "A"
    assert "A" not in state["devices"] and "B" in state["devices"]
    assert events and events[0][0] == "A" and events[0][1]["state"] == "restored"
    assert any("自动还原" in m for m in logs)


def test_poll_once_no_records_clears_offline():
    ar, _state, _events, _logs = _make({}, [], [])
    ar.seen_offline.add("A")
    assert ar.poll_once() == [] and ar.seen_offline == set()


def test_poll_once_without_adb_does_nothing():
    calls = []
    ar, _state, events, logs = _make({"A": _rec(DEAD_PID)}, ["A"], calls, adb="")
    assert ar.poll_once() is None
    assert calls == [] and events == [] and any("adb.exe" in m for m in logs)


def test_poll_once_adb_error_does_not_update_offline():
    calls = []
    ar, _state, _events, _logs = _make({"C": _rec(MY_PID)}, [], calls,
                                       devices_error=RuntimeError("adb server 挂了"))
    ar.seen_offline.add("C")
    assert ar.poll_once() is None
    assert "C" in ar.seen_offline and calls == []


def test_poll_once_bad_device_list_does_nothing():
    calls = []
    ar = AR.AutoRestorer(adb_fn=lambda: "adb",
                         list_devices=lambda _a: {"msg": "boom"},
                         disconnect=lambda *a, **k: calls.append(a),
                         load_state=lambda: {"devices": {"A": _rec(DEAD_PID)}},
                         my_pid=MY_PID)
    assert ar.poll_once() is None and calls == []


def test_poll_once_waits_for_offline_then_online_for_own_record():
    calls = []
    ar, state, events, _logs = _make({"C": _rec(MY_PID)}, [], calls)
    assert ar.poll_once() == []
    assert "C" in ar.seen_offline and calls == []
    ar.list_devices = lambda _a: {"devices": [{"serial": "C"}]}
    items = ar.poll_once()
    assert len(items) == 1 and items[0][0] == "C"
    assert "C" not in state["devices"] and ar.seen_offline == set()


def test_poll_once_rechecks_ownership_before_disconnect():
    """轮询判 stale 之后、下发还原之前若另一实例接管了这台机，必须收手。"""
    calls = []
    recs = {"A": _rec(DEAD_PID)}
    claimed = []

    def load_state():
        return {"devices": {"A": _rec(OTHER_PID if claimed else DEAD_PID)}}

    ar = AR.AutoRestorer(
        adb_fn=lambda: "adb",
        list_devices=lambda _a: {"devices": [{"serial": "A"}]},
        disconnect=lambda *a, **k: calls.append(a),
        load_state=load_state,
        alive_fn=_alive,
        my_pid=MY_PID)
    ar.list_devices = lambda _a: (claimed.append(1), {"devices": [{"serial": "A"}]})[1]
    assert ar.poll_once() == [] and calls == []


def test_poll_once_disconnect_exception_is_reported():
    calls = []
    ar, state, events, logs = _make(
        {"A": _rec(DEAD_PID)}, ["A"], calls,
        disconnect_impl=lambda *a: (_ for _ in ()).throw(RuntimeError("adb 崩了")))
    items = ar.poll_once()
    assert "A" in state["devices"], "失败必须保留账本供下次重试"
    assert items[0][1]["state"] == "failed" and "adb 崩了" in items[0][1]["msg"]
    assert events and any("自动还原" in m for m in logs)


def test_poll_once_disconnect_non_dict_normalized():
    ar, state, _events, _logs = _make(
        {"A": _rec(DEAD_PID)}, ["A"], [],
        disconnect_impl=lambda *a: "unexpected")
    items = ar.poll_once()
    assert items[0][1]["state"] == "failed" and "意外结果" in items[0][1]["msg"]
    assert "A" in state["devices"]


def test_start_stop_lifecycle():
    ar = AR.AutoRestorer(adb_fn=lambda: "adb",
                         list_devices=lambda _a: {"devices": []},
                         load_state=lambda: {"devices": {}},
                         interval=0.02, my_pid=MY_PID)
    assert ar.start() is True
    assert ar.start() is False, "不得重复起线程"
    assert ar._thread is not None and ar._thread.is_alive()
    assert ar.stop(timeout=2.0) is True
    assert not ar._thread.is_alive()


def test_loop_respects_enabled_fn():
    calls = []
    ar = AR.AutoRestorer(adb_fn=lambda: "adb",
                         list_devices=lambda _a: {"devices": [{"serial": "A"}]},
                         disconnect=lambda *a, **k: calls.append(a),
                         load_state=lambda: {"devices": {"A": _rec(DEAD_PID)}},
                         enabled_fn=lambda: False,
                         interval=0.01, my_pid=MY_PID)
    assert ar.start() is True
    time.sleep(0.05)
    assert ar.stop(timeout=2.0) is True and calls == []


def test_loop_survives_poll_exception():
    """后台线程绝不能因为一次异常死掉，否则方案 2 静默失效。"""
    ar = AR.AutoRestorer(adb_fn=lambda: "adb",
                         list_devices=lambda _a: {"devices": []},
                         load_state=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                         interval=0.01, my_pid=MY_PID)
    assert ar.start() is True
    time.sleep(0.05)
    assert ar._thread.is_alive()
    assert ar.stop(timeout=2.0) is True


# ---------------------------------------------------------------- GUI 落地

class _Stub:
    def __init__(self):
        self.lab = []
        self.usb_on = True
        self.usb_conn_serial = "A"
        self.usb_conn_port = 18931
        self._usb_prev_failed = ("A", 18931)
        self.synced = 0

    def _usb_state(self, text, color=None):
        self.lab.append((text, color))

    def _usb_sync_btns(self):
        self.synced += 1


def test_gui_auto_restore_restored_clears_slot_and_warning():
    s = _Stub()
    UsbMixin._usb_on_auto_restore(s, "A", {"ok": True, "state": "restored"})
    assert s.usb_on is False and s.usb_conn_serial is None
    assert s._usb_prev_failed is None and s.synced == 1
    assert "已自动还原" in s.lab[-1][0]


def test_gui_auto_restore_failed_keeps_slot_and_does_not_pop_modal():
    s = _Stub()
    UsbMixin._usb_on_auto_restore(s, "A", {"ok": False, "state": "failed",
                                           "msg": "写入被拒"})
    assert s.usb_on is True and s.usb_conn_serial == "A"
    assert "自动还原失败" in s.lab[-1][0] and s.synced == 1


def _recheck_ar(load_state, disconnect, alive_fn=_alive):
    return AR.AutoRestorer(
        adb_fn=lambda: "adb",
        list_devices=lambda _a: {"devices": [{"serial": "A"}]},
        disconnect=disconnect,
        load_state=load_state,
        alive_fn=alive_fn,
        my_pid=MY_PID)


def test_poll_once_recheck_missing_or_malformed_record_skips():
    """动手前重读账本条目已消失/损坏时，绝不盲下发还原。"""
    calls = []
    ar = _recheck_ar(lambda: {"devices": {"A": None}}, lambda *a, **k: calls.append(a))
    ar.seen_offline.add("A")
    assert ar.poll_once() == [] and calls == []


def test_poll_once_recheck_other_pid_alive_check_exception_fails_closed():
    """重读 pid 属他实例且判活抛异常时宁可不动，不增加静默 except。"""
    calls = []

    def alive(_pid):
        raise RuntimeError("procfs unavailable")

    ar = _recheck_ar(lambda: {"devices": {"A": _rec(OTHER_PID)}},
                     lambda *a, **k: calls.append(a), alive_fn=alive)
    ar.seen_offline.add("A")
    assert ar.poll_once() == [] and calls == []


def test_poll_once_recheck_other_pid_dead_allows_restore():
    """重读 pid 是他实例但已死：允许接管还原，不误伤存活实例。"""
    calls = []
    state = {"devices": {"A": _rec(OTHER_PID)}}

    def disconnect(_adb, serial, port, **_kw):
        calls.append((serial, port))
        state["devices"].pop(serial, None)
        return {"ok": True, "state": "restored"}

    ar = _recheck_ar(lambda: state, disconnect, alive_fn=lambda _pid: False)
    ar.seen_offline.add("A")
    items = ar.poll_once()
    assert len(items) == 1 and items[0][0] == "A"
    assert calls == [("A", 18931)]


def test_poll_once_recheck_fills_port_from_ledger():
    """重读账本时 port 从缺失变为有效值，按最新账本端口下发还原。"""
    calls = []
    first = {"devices": {"A": {"pid": DEAD_PID, "port": None, "proxy": "",
                               "prev": {"http_proxy": ""}}}}
    second = {"devices": {"A": _rec(DEAD_PID, port=19499)}}
    seq = iter((first, second))

    def disconnect(_adb, serial, port, **_kw):
        calls.append((serial, port))
        first["devices"].pop(serial, None)
        return {"ok": True, "state": "restored"}

    ar = _recheck_ar(lambda: next(seq), disconnect)
    ar.seen_offline.add("A")
    items = ar.poll_once()
    assert len(items) == 1 and items[0][0] == "A"
    assert calls == [("A", 19499)]


def test_own_pid_record_restored_after_offline_transition_without_stale_online():
    """本实例 pid 的离线→在线记录在 include_stale_online=False 时也必须还原。"""
    recs = {"A": _rec(MY_PID, port=19555)}
    got = AR.restore_targets(recs, ["A"], MY_PID, _alive, seen_offline={"A"},
                             include_stale_online=False)
    assert got == [("A", 19555)]
    assert AR.restore_targets(recs, ["A"], MY_PID, _alive, seen_offline=set(),
                              include_stale_online=False) == []


def test_poll_once_disconnect_exception_reports_failed_not_ok():
    """disconnect 抛异常时必须把 ok=False / state=failed 回报给上层，不能假报成功。"""
    def boom(_adb, _serial, _port, **_kw):
        raise RuntimeError("adb gone")

    ar = _recheck_ar(lambda: {"devices": {"A": _rec(DEAD_PID)}},
                     boom, alive_fn=lambda _pid: False)
    ar.seen_offline.add("A")
    items = ar.poll_once()
    assert len(items) == 1
    assert items[0][1]["ok"] is False
    assert items[0][1]["state"] == "failed"
    assert "adb gone" in items[0][1]["msg"]
