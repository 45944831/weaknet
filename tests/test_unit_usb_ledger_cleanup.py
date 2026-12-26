# -*- coding: utf-8 -*-
"""USB 换机清理失败与多设备账本残留回归测试（2026-12-26 双机补测 D3 / D4）

对应报告《双机全覆盖补测报告_2026-12-26》：
- D3（§4.1 P1）：换机 `prev-cleanup failed` 后 `_usb_on_connect` 清掉槽位，
  用户按弹窗指引点「断开」时 `usb_disconnect` 回退用下拉框 `usb_serial`（B），
  结果 B 被断开、界面显示「已断开，手机恢复直连」，而 A 的代理与账本仍残留。
- D4（§4.1 P1 / §#8 第 3、5 条）：`_usb_restore_on_close` 与 `usb_disconnect`
  只清单槽当前 1 台，账本里本进程其它设备（如 prev-cleanup pending 遗留的 A）
  或上次死进程留下的残留记录不会一起清理；部分失败也不能报纯成功。

隔离方式：
- `UP._state_file` 重定向到 `tmp_path`，账本 JSON 的读写/删除全走真实
  `UP.save_state` / `UP.load_state` / `UP.forget`，绝不碰真实 `~/.weaknet`。
- 只替换 adb 命令层入口 `UP.disconnect` / `UP.connect`（不启动任何子进程），
  其中返回 restored 的假实现会调用真实 `UP.forget(serial)`，与产品行为一致。
"""
import os

import pytest

import gui.usb as USB
import usb_phone as UP
import weaknet as W

pytestmark = pytest.mark.unit

A = "SERIAL_A_PHONE1"
B = "SERIAL_B_PHONE2"
OTHER = "SERIAL_OTHER_INSTANCE"
OWN_PID = os.getpid()
OTHER_LIVE_PID = 424242001
DEAD_PID = 999999001


class _Lab:
    def __init__(self, text=""):
        self.text = text
        self.fg = None

    def config(self, text=None, fg=None, **_kw):
        if text is not None:
            self.text = text
        if fg is not None:
            self.fg = fg

    configure = config

    def cget(self, key):
        return self.text if key == "text" else self.fg


class _FakeMB:
    def __init__(self):
        self.calls = []

    def showerror(self, title, body, **_kw):
        self.calls.append(("error", title, body))

    def showwarning(self, title, body, **_kw):
        self.calls.append(("warning", title, body))

    def showinfo(self, title, body, **_kw):
        self.calls.append(("info", title, body))


class _SyncUsbApp(USB.UsbMixin):
    """最小同步版 App：继承真实 UsbMixin，只把后台队列与控件依赖换成本地替身。"""

    def __init__(self):
        self.usb_adb = "adb.exe"
        self.usb_devices = []
        self.usb_serial = None
        self.usb_on = False
        self.usb_conn_serial = None
        self.usb_conn_port = None
        self.usb_busy = False
        self._closing = False
        self.usb_state = _Lab("未连接")
        self.usb_unplug_warn = _Lab("")
        self.btn_usb_scan = None
        self.btn_usb_conn = None
        self.btn_usb_cut = None
        self.btn_usb_adb = None
        self.usb_q = None

    def _usb_load_adb(self):
        return self.usb_adb

    def _set(self, w, **opts):
        if w is not None:
            w.config(**opts)

    def _usb_run(self, fn, done):
        done(fn())


def _rec(port, pid=OWN_PID, pending=False):
    r = {"port": port, "proxy": "127.0.0.1:%d" % port,
         "prev": {"http_proxy": "", "global_http_proxy_host": "",
                  "global_http_proxy_port": ""},
         "reverse_created": True, "at": 1700000000.0, "pid": pid}
    if pending:
        r["pending"] = True
    return r


@pytest.fixture
def env(tmp_path, monkeypatch):
    """隔离账本文件、事件日志、adb 调用与弹窗，返回可编程的 adb 行为记录器。"""
    state_path = tmp_path / "weaknet_usb_state.json"
    monkeypatch.setattr(UP, "_state_file", lambda: str(state_path))
    # 双保险：直接改路径字符串常量缓存也不影响，因为 _state_file() 每次调用上面的 lambda
    monkeypatch.setattr(UP, "STATE_NAME", "weaknet_usb_state.json")
    events = []
    monkeypatch.setattr(W, "log_event", lambda *a, **k: events.append(a))
    mb = _FakeMB()
    monkeypatch.setattr(USB, "messagebox", mb)

    alive_pids = {OTHER_LIVE_PID}
    monkeypatch.setattr(UP, "_pid_alive", lambda pid: pid in alive_pids)

    class FakeAdb:
        def __init__(self):
            self.disconnect_calls = []       # [(serial, port, timeout)]
            self.connect_calls = []
            self.disconnect_results = {}     # serial -> dict 或 list[dict]（按次弹出）
            self.connect_results = {}
            self.log = []                    # 按先后顺序记录 ("disconnect"/"connect", serial)

        def _next_res(self, serial, default):
            spec = self.disconnect_results.get(serial, default)
            if isinstance(spec, list):
                return spec.pop(0) if spec else default
            return spec

        def disconnect(self, adb, serial, port=None, timeout=UP.ADB_TIMEOUT):
            self.disconnect_calls.append((serial, port, timeout))
            self.log.append(("disconnect", serial))
            res = self._next_res(serial, {"ok": True, "state": "restored",
                                          "msg": "已恢复手机直连", "port": port})
            if res.get("state") == "restored":
                UP.forget(serial)
            return dict(res)

        def connect(self, adb, serial, port):
            self.connect_calls.append((serial, port))
            self.log.append(("connect", serial))
            return self.connect_results.get(
                serial, {"ok": True, "stage": "done", "serial": serial,
                         "port": port, "proxy": "127.0.0.1:%d" % port, "watch": True})

    fake = FakeAdb()
    monkeypatch.setattr(UP, "disconnect", fake.disconnect)
    monkeypatch.setattr(UP, "connect", fake.connect)
    return {"fake": fake, "mb": mb, "events": events,
            "save": lambda devs: UP.save_state({"version": UP.STATE_VERSION, "devices": devs}),
            "devices": lambda: (UP.load_state().get("devices") or {})}


def _connect_prev_failed(app, port_a=18000):
    """走真实 usb_connect：当前接管 A、下拉框选 B，A 还原返回 failed。"""
    app.usb_on = True
    app.usb_conn_serial = A
    app.usb_conn_port = port_a
    app.usb_serial = B


# ---------------------------------------------------------------- D3


def test_prev_cleanup_failed_remembers_A_even_after_failure_ui_reset(env):
    _connect_prev_failed(app := _SyncUsbApp(), port_a=18000)
    env["save"]({A: _rec(18000)})
    env["fake"].disconnect_results[A] = {"ok": False, "state": "failed",
                                         "stage": "cleanup", "msg": "settings 权限被拒"}

    app.usb_connect()

    assert env["fake"].connect_calls == [], "A 没还原就不该去连 B"
    assert app.usb_on is False, "保持既有契约：新机未接管时 usb_on=False"
    assert getattr(app, "_usb_prev_failed", None) == (A, 18000), \
        "必须记住没还原成功的上一台 A（含原端口），供随后点「断开」使用"
    titles = [c[1] for c in env["mb"].calls]
    assert "上一台手机未还原" in titles, env["mb"].calls
    assert A in env["mb"].calls[-1][2], "弹窗必须写明是哪台手机没还原"


def test_disconnect_after_prev_cleanup_failed_cleans_A_not_dropdown_B(env):
    app = _SyncUsbApp()
    _connect_prev_failed(app)
    env["save"]({A: _rec(18000)})
    env["fake"].disconnect_results[A] = [
        {"ok": False, "state": "failed", "stage": "cleanup", "msg": "settings 权限被拒"},
        {"ok": True, "state": "restored", "msg": "已恢复手机直连"},
    ]

    app.usb_connect()           # 触发 prev-cleanup failed
    app.usb_serial = B          # 用户随后在下拉框里改选了 B
    app.usb_disconnect("手动断开")   # 用户按弹窗指引点「断开」

    serials_called = [s for s, _p, _t in env["fake"].disconnect_calls]
    # 第一次是换机前清理 A，第二次必须是点「断开」清理 A，绝不能是 B
    assert serials_called == [A, A], \
        "点「断开」断的是 %r，应当只针对未还原的 A，而不是下拉框 B" % serials_called
    assert A not in env["devices"](), "A 还原成功后账本记录应清掉"
    assert app.usb_state.text == "已断开，手机恢复直连"
    assert app.usb_on is False
    assert app.usb_unplug_warn.text == ""
    assert getattr(app, "_usb_prev_failed", "unset") is None


def test_disconnect_retry_when_A_still_fails_never_reports_direct_connection(env):
    app = _SyncUsbApp()
    _connect_prev_failed(app)
    env["save"]({A: _rec(18000)})
    env["fake"].disconnect_results[A] = {"ok": False, "state": "failed",
                                         "stage": "cleanup", "msg": "settings 权限被拒"}
    app.usb_connect()
    app.usb_serial = B
    env["mb"].calls.clear()

    app.usb_disconnect("手动断开")

    serials_called = [s for s, _p, _t in env["fake"].disconnect_calls]
    assert serials_called == [A, A]
    assert "还原手机失败" in app.usb_state.text, app.usb_state.text
    assert "请手动检查手机代理" in app.usb_state.text
    assert "已断开，手机恢复直连" not in app.usb_state.text
    assert app.usb_unplug_warn.text != "", "A 还没恢复直连，不能清掉风险提示"
    assert A in env["devices"](), "还原失败必须保留 A 的账本记录供下次重试"
    assert any(c[1] == "还原手机失败" for c in env["mb"].calls), env["mb"].calls

    # 再点一次「断开」：仍然清 A（不能退回下拉框 B），成功后清账本并恢复正常提示
    env["fake"].disconnect_results[A] = {"ok": True, "state": "restored",
                                         "msg": "已恢复手机直连"}
    app.usb_serial = B
    app.usb_disconnect("手动断开")
    serials_called = [s for s, _p, _t in env["fake"].disconnect_calls]
    assert serials_called == [A, A, A], serials_called
    assert A not in env["devices"]()
    assert app.usb_state.text == "已断开，手机恢复直连"


def test_connect_again_retries_unresolved_prev_phone_before_taking_new_one(env):
    """prev-cleanup failed 后用户不改点「断开」而是再点一次「连接手机」：也要先清 A。"""
    app = _SyncUsbApp()
    _connect_prev_failed(app)
    env["save"]({A: _rec(18000)})
    env["fake"].disconnect_results[A] = [
        {"ok": False, "state": "failed", "stage": "cleanup", "msg": "权限被拒"},
        {"ok": True, "state": "restored", "msg": "已恢复手机直连"},
    ]
    app.usb_connect()
    assert app.usb_on is False

    app.usb_connect()           # 下拉框仍是 B，再点连接手机

    assert [s for s, _p, _t in env["fake"].disconnect_calls] == [A, A], \
        "再次连接 B 之前必须先重试清理上次没还原的 A"
    assert env["fake"].log[-2:] == [("disconnect", A), ("connect", B)], env["fake"].log
    assert app.usb_on is True and app.usb_conn_serial == B
    assert A not in env["devices"]()
    assert getattr(app, "_usb_prev_failed", None) is None


# ---------------------------------------------------------------- D4 与换机 pending 遗留


def test_disconnect_also_cleans_this_process_leftover_pending_ledger(env):
    """报告 §#8 第 5 条：A 清理 pending 留下账本，B 接管成功后点「断开」不能只清 B。"""
    app = _SyncUsbApp()
    env["save"]({A: _rec(18000, pending=True), B: _rec(18888)})
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888
    app.usb_serial = B

    app.usb_disconnect("手动断开")

    called = set(s for s, _p, _t in env["fake"].disconnect_calls)
    assert called == {A, B}, "本进程账本里的 A 与当前 B 都要清理，实际只调了 %r" % called
    assert env["devices"]() == {}, env["devices"]()
    assert app.usb_on is False


def test_disconnect_never_touches_other_living_instance_ledger(env):
    """另一个还活着的 WeakNet 实例正在接管的设备，绝不能被本实例的「断开」拆掉。"""
    app = _SyncUsbApp()
    env["save"]({B: _rec(18888), OTHER: _rec(19000, pid=OTHER_LIVE_PID)})
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888
    app.usb_serial = B

    app.usb_disconnect("手动断开")

    called = set(s for s, _p, _t in env["fake"].disconnect_calls)
    assert called == {B}, "误碰了其它存活实例的设备：%r" % called
    assert OTHER in env["devices"]()
    assert B not in env["devices"]()


def test_disconnect_multi_partial_failure_is_honest_and_keeps_failed_for_retry(env):
    app = _SyncUsbApp()
    env["save"]({A: _rec(18000, pending=True), B: _rec(18888)})
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888
    app.usb_serial = B
    env["fake"].disconnect_results[A] = {"ok": False, "state": "failed",
                                         "stage": "cleanup", "msg": "settings 写入被拒"}

    app.usb_disconnect("手动断开")

    assert set(s for s, _p, _t in env["fake"].disconnect_calls) == {A, B}, \
        "部分目标失败不能中断其余目标的清理"
    assert "还原手机失败" in app.usb_state.text, app.usb_state.text
    assert A in app.usb_state.text, "状态行必须点明是哪台没恢复：%s" % app.usb_state.text
    assert "请手动检查手机代理" in app.usb_state.text
    assert "已断开，手机恢复直连" not in app.usb_state.text, "只恢复了一部分却报了纯直连"
    assert any(c[1] == "还原手机失败" and A in c[2] for c in env["mb"].calls), env["mb"].calls
    devs = env["devices"]()
    assert B not in devs and A in devs, "B 已恢复应销账，A 未恢复应留账"

    # 紧接着再点「断开」：A 仍在重试清单里，A 恢复后才允许报恢复
    env["fake"].disconnect_calls.clear()
    env["fake"].disconnect_results[A] = {"ok": True, "state": "restored", "msg": ""}
    app.usb_disconnect("手动断开")
    assert A in set(s for s, _p, _t in env["fake"].disconnect_calls)
    assert A not in env["devices"]()
    assert "恢复" in app.usb_state.text or "直连" in app.usb_state.text


def test_restore_on_close_cleans_multi_device_ledger_including_stale(env):
    """报告 §#8 第 3 条：账本同时存在两台设备记录时，退出还原不能只清当前槽位。"""
    app = _SyncUsbApp()
    env["save"]({B: _rec(18888), A: _rec(18000, pid=DEAD_PID)})
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888
    app.usb_serial = B

    app._usb_restore_on_close("退出程序", budget=5.0)

    called = set(s for s, _p, _t in env["fake"].disconnect_calls)
    assert called == {B, A}, "退出时只清了 %r，账本里其它设备的记录残留了" % called
    assert env["devices"]() == {}, env["devices"]()
    assert app.usb_on is False


def test_restore_on_close_leaves_other_live_instance_and_never_pops_modal(env):
    app = _SyncUsbApp()
    env["save"]({A: _rec(18000, pid=DEAD_PID), OTHER: _rec(19000, pid=OTHER_LIVE_PID)})
    app.usb_on = False
    app.usb_conn_serial = None
    app.usb_serial = None
    env["fake"].disconnect_results[A] = {"ok": False, "state": "failed",
                                         "stage": "cleanup", "msg": "权限被拒"}

    app._usb_restore_on_close("退出程序", budget=5.0)

    called = set(s for s, _p, _t in env["fake"].disconnect_calls)
    assert called == {A}, "退出还原只能清非其它存活实例接管的记录，实际调了 %r" % called
    assert A in env["devices"]() and OTHER in env["devices"]()
    assert "已断开，手机恢复直连" != app.usb_state.text
    assert A in app.usb_state.text and "还原手机失败" in app.usb_state.text
    assert env["mb"].calls == [], "退出关窗路径绝不弹模态框（会卡住进程退出）"


def test_restore_on_close_only_other_live_instance_is_noop(env):
    app = _SyncUsbApp()
    env["save"]({OTHER: _rec(19000, pid=OTHER_LIVE_PID)})
    app.usb_on = False
    app.usb_conn_serial = None
    app.usb_serial = None
    before = app.usb_state.text

    app._usb_restore_on_close("退出程序", budget=5.0)

    assert env["fake"].disconnect_calls == []
    assert env["devices"]() == {OTHER: _rec(19000, pid=OTHER_LIVE_PID)}
    assert app.usb_state.text == before


def test_restore_on_close_single_pending_says_recheck_without_modal(env):
    app = _SyncUsbApp()
    env["save"]({A: _rec(18000)})
    app.usb_on = True
    app.usb_conn_serial = A
    app.usb_conn_port = 18000
    app.usb_serial = A
    env["fake"].disconnect_results[A] = {"ok": False, "state": "pending",
                                         "msg": "无法回读确认"}

    app._usb_restore_on_close("退出程序", budget=5.0)

    assert app.usb_on is False
    assert "无法回读确认" in app.usb_state.text
    assert "再点一次「断开」" in app.usb_state.text
    assert env["mb"].calls == [], "退出路径即使是 pending 也不弹模态框"


def test_on_close_triggers_usb_restore_when_prev_failed_despite_usb_on_false(env, monkeypatch):
    from gui.actionbar import ActionBarMixin

    calls = []

    class _Root:
        def after_cancel(self, _aid):
            pass

        def destroy(self):
            pass

    class _Loop:
        def call_soon_threadsafe(self, fn):
            fn()

    fake = type("CloseFake", (), {})()
    fake._closing = False
    for name in ("close_share", "close_preset_notes", "close_param_note",
                 "close_combo_editor", "close_shortcuts"):
        setattr(fake, name, lambda: None)
    fake.usb_busy = False
    fake._usb_pump = lambda: None
    fake.usb_on = False                     # prev-cleanup failed 后 usb_on 已被清成 False
    fake.usb_conn_serial = None
    fake._usb_prev_failed = (A, 18000)      # 但 A 还挂着代理没还原
    fake._usb_restore_on_close = lambda reason: calls.append(reason)
    fake._after_id = None
    fake.root = _Root()
    fake.loop = _Loop()

    from types import SimpleNamespace
    import gui.actionbar as AB
    fake_w = SimpleNamespace(
        G=SimpleNamespace(sysproxy_on=False),
        sysproxy_owned_by_this_process=lambda: False,
        set_sysproxy=lambda _on: True,
        tun_is_active=lambda: False,
        tun_disable=lambda: True,
        log=lambda *_a, **_k: None,
        log_event=lambda *_a, **_k: None,
    )
    monkeypatch.setattr(AB, "W", fake_w)
    ActionBarMixin.on_close(fake)

    assert calls == ["退出程序"], \
        "prev-cleanup failed 后 usb_on=False，on_close 也必须触发 _usb_restore_on_close"
    assert fake._closing is True


# ---------------------------------------------------------------- 分支补全与容错边界（覆盖率守卫）


def test_collect_targets_skips_bad_records_and_survives_alive_probe_error():
    def _boom(_pid):
        raise RuntimeError("pid probe broken")

    devs = {"BAD": "not-a-dict", "LIVE_OTHER": _rec(19000, pid=OTHER_LIVE_PID)}
    got = USB._usb_collect_targets(
        devs, False, None, None, None, (A, 18000), OWN_PID, _boom, True)
    # prev_failed 优先于下拉框；非 dict 账本记录与判活异常的记录都不动
    assert got == [(A, 18000)], got

    got2 = USB._usb_collect_targets(
        {}, False, None, None, B, None, OWN_PID, _boom, False)
    assert got2 == [(B, None)], got2


def test_disconnect_sync_handles_exceptions_and_non_dict_results(monkeypatch):
    def fake_disc(_adb, serial, port=None, timeout=None):
        if serial == A:
            raise RuntimeError("adb transport died")
        if serial == B:
            return None
        return {"ok": True, "state": "restored", "msg": "ok", "port": port}

    monkeypatch.setattr(UP, "disconnect", fake_disc)
    items = USB._usb_disconnect_sync(None, [(A, 18000), (B, 18001), ("C", 18002)])
    assert len(items) == 3, "单台抛异常/返回非 dict 不能中断后续设备清理"
    assert items[0][2]["state"] == "failed" and "RuntimeError" in items[0][2]["msg"]
    assert items[1][2]["state"] == "failed" and "意外的结果" in items[1][2]["msg"]
    assert items[2][2]["state"] == "restored"

    items2 = USB._usb_disconnect_sync(None, [(A, 18000)], timeout=3.0)
    assert items2[0][2]["state"] == "failed"


def test_cleanup_targets_for_handles_corrupt_ledger(env, monkeypatch):
    monkeypatch.setattr(UP, "load_state", lambda: (_ for _ in ()).throw(ValueError("bad json")))
    app = _SyncUsbApp()
    app.usb_serial = B
    # 账本读不出来不能崩，回退下拉框设备供手动断开
    assert app._usb_cleanup_targets() == [(B, None)]


def test_usb_disconnect_empty_targets_and_missing_adb_paths(env, monkeypatch):
    app = _SyncUsbApp()
    app.usb_serial = None
    app.usb_on = False
    env["save"]({})
    app.usb_disconnect("空账本")
    assert env["fake"].disconnect_calls == []

    app.usb_serial = B
    app.usb_adb = None
    monkeypatch.setattr(app, "_usb_load_adb", lambda: None)
    app._closing = False
    app.usb_disconnect("adb丢失")
    assert "adb 不见了" in app.usb_state.text
    assert any(c[1] == "无法还原手机" for c in env["mb"].calls)

    env["mb"].calls.clear()
    app._closing = True
    app.usb_disconnect("退出")
    assert env["mb"].calls == [], "关窗过程中找不到 adb 也不能弹模态框"


def test_usb_disconnect_done_handles_missing_items_box(env):
    app = _SyncUsbApp()
    app.usb_serial = B
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888
    # 后台 worker 非 dict 结果会被 _usb_run 转成 {ok: False, msg: ...}，不带 items
    app._usb_run = lambda fn, cb: cb({"ok": False, "msg": "adb 返回了意外的结果"})
    app.usb_disconnect("手动断开", wait=False)
    assert "还原手机失败" in app.usb_state.text
    assert "adb 返回了意外的结果" in app.usb_state.text

    app._usb_run = lambda fn, cb: cb({})
    app.usb_disconnect("手动断开", wait=False)
    assert "没有返回结果" in app.usb_state.text


def test_apply_results_pending_only_and_mixed_with_prior_prev_failed(env):
    app = _SyncUsbApp()
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888

    app._usb_apply_results([])
    assert app.usb_on is True, "空结果不应改变接管状态"

    app._usb_apply_results([
        (A, 18000, {"state": "pending", "msg": "读不回"}),
        (B, 18888, {"ok": False, "state": "pending"}),
    ], reason="手动断开")
    assert "无法回读确认" in app.usb_state.text and A in app.usb_state.text and B in app.usb_state.text
    assert "已断开，手机恢复直连" not in app.usb_state.text
    assert app.usb_on is False, "两台都只是 pending（非 failed）时槽位按既有契约清掉"

    # B 连接当前槽位且 B 清理 failed：不能清 usb_on 槽位；先前遗留 A 的 prev_failed 继续保留
    app.usb_on = True
    app.usb_conn_serial = B
    app.usb_conn_port = 18888
    app._usb_prev_failed = (A, 18000)
    app._closing = True
    app._usb_apply_results([
        (B, 18888, {"state": "failed", "msg": "settings 权限被拒"}),
        ("SERIAL_C", 18900, {"ok": True, "state": "restored", "msg": "ok"}),
    ], reason="手动断开", modal=True)
    assert app.usb_on is True and app.usb_conn_serial == B, "当前连接机没还原成功就不能假装已断开"
    assert app._usb_prev_failed == (A, 18000)
    assert "已处理：SERIAL_C" in app.usb_state.text
    assert env["mb"].calls == [], "_closing=True 时多目标失败也不能弹窗"


def test_connect_without_adb_and_disconnect_exception_in_prev_cleanup(env, monkeypatch):
    app = _SyncUsbApp()
    app.usb_adb = None
    monkeypatch.setattr(app, "_usb_load_adb", lambda: None)
    app.usb_serial = B
    app.usb_connect()
    assert env["mb"].calls and env["mb"].calls[-1][1] == "连接手机"
    assert "找不到 adb.exe" in env["mb"].calls[-1][2]

    app = _SyncUsbApp()
    app._usb_prev_failed = (A, 18000)
    app.usb_serial = B

    def _raise_disc(*_a, **_k):
        raise RuntimeError("device offline")

    monkeypatch.setattr(UP, "disconnect", _raise_disc)
    app.usb_connect()
    assert app._usb_prev_failed == (A, 18000)
    assert app.usb_state.text.startswith("连接失败（prev-cleanup）"), app.usb_state.text
    assert env["mb"].calls[-1][1] == "上一台手机未还原" and "RuntimeError" in env["mb"].calls[-1][2]


def test_on_connect_prev_cleared_reset_and_prev_serial_none(env):
    app = _SyncUsbApp()
    app._usb_prev_failed = (A, 18000)
    app._closing = True
    app._usb_on_connect({"ok": False, "stage": "reverse", "msg": "端口被占", "prev_cleared": True}, B, 18888)
    assert app._usb_prev_failed is None, "上一台已还原只是新机失败，不应再把 prev_failed 留着"
    assert env["mb"].calls == []

    app._usb_prev_failed = (A, 18000)
    app._usb_on_connect({"ok": False, "stage": "prev-cleanup", "msg": "未知", "prev_serial": None}, B, 18888)
    assert app._usb_prev_failed is None


def test_on_connect_success_not_persisted_with_limit_on(env):
    app = _SyncUsbApp()
    old_lim = W.G.limit_on
    W.G.limit_on = True
    try:
        app._usb_on_connect({
            "ok": True, "proxy": "127.0.0.1:18888", "persisted": False,
            "restore_to": "1.2.3.4:8080", "watch": False, "watch_msg": "权限不足",
        }, serial=B, port=18888)
    finally:
        W.G.limit_on = old_lim
    assert app.usb_on is True and app.usb_conn_serial == B
    assert app.usb_state.text.startswith("已接管 " + B), app.usb_state.text
    assert "限速" not in app.usb_state.text, "limit_on=True 时不应提示限速未开启"


def test_load_adb_settings_error_and_no_label(monkeypatch):
    from types import SimpleNamespace
    fake_w = SimpleNamespace(
        load_settings=lambda: (_ for _ in ()).throw(RuntimeError("settings corrupted")),
    )
    monkeypatch.setattr(USB, "W", fake_w)
    monkeypatch.setattr(UP, "find_adb", lambda saved: "found-adb" if saved == "" else None)
    obj = SimpleNamespace()          # 故意不带 usb_adb_lab 属性
    got = USB.UsbMixin._usb_load_adb(obj)
    assert got == "found-adb" and obj.usb_adb == "found-adb"


def test_stale_hint_handles_query_failure(env, monkeypatch):
    monkeypatch.setattr(UP, "stale_serials", lambda: (_ for _ in ()).throw(RuntimeError("adb down")))
    app = _SyncUsbApp()
    assert app._usb_stale_hint([]) == ("", [])


def test_restore_on_close_invalid_budget_falls_back_to_bval(env):
    app = _SyncUsbApp()
    env["save"]({A: _rec(18000)})
    app.usb_serial = A
    app.usb_on = True
    app.usb_conn_serial = A
    app.usb_conn_port = 18000
    # 非法 budget 字符串不能导致 th.join / %.0f 抛 TypeError，应按默认 bval 正常清理完
    app._usb_restore_on_close("退出程序", budget="not-a-number")
    assert app.usb_on is False
    assert A not in env["devices"]()
