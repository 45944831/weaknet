# -*- coding: utf-8 -*-
"""控制接口契约用例（进程内真实服务）：基础契约 / 收敛契约。

契约的意义：同一份脚本改个 host/port 要能在 Windows 与 Android 上跑。
这里只断言「状态码 + 顶层字段 + 关键语义」，不依赖机器上的具体数据。

畸形/超限请求与 C1/C2 在 `test_integration_ctrl_malformed.py`，C4/C5/S3 与
GET 写操作守卫在 `test_integration_ctrl_regress.py`；参数表 CASES 在
`tests/_ctrl_support.py`。
"""

import socket
import threading
import time

import pytest

import weaknet as W
from _ctrl_support import CASES  # noqa: F401,E402

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("method,path,body,want,keys", CASES,
                         ids=["%s %s" % (c[0], c[1]) for c in CASES])
def test_contract(engine, method, path, body, want, keys):
    r = engine.api.request(method, path, body)
    assert r.status == want, (r.status, r.body)
    if keys:
        assert isinstance(r.body, dict), r.body
        missing = [k for k in keys if k not in r.body]
        assert not missing, "缺少顶层字段：%r（实际：%r）" % (missing, sorted(r.body))


def test_status_reports_current_spec_hash(engine):
    body = engine.status()
    assert body["spec_hash"] == W.SPEC_HASH
    assert body["limit_on"] is False
    assert body["preset_key"] == "direct"


def test_params_payload_is_the_spec_itself(engine):
    r = engine.api.get("/api/params")
    assert r.status == 200
    assert r.body["spec_hash"] == W.SPEC_HASH
    assert r.body["items"] == W.PARAM_SPECS


def test_selecting_preset_does_not_start_throttling(engine):
    r = engine.api.post("/api/preset", {"key": "wifi"})
    assert r.status == 200 and r.body["ok"] is True
    body = engine.status()
    assert body["preset_key"] == "wifi"
    assert body["limit_on"] is False, "选个场景就把流量限住了"
    assert W.has_limits(body["profile"]) is False


def test_run_toggles_limit_and_applies_preset(engine):
    assert engine.api.post("/api/preset", {"key": "wifi"}).status == 200
    r = engine.api.post("/api/run", {"enable": True})
    assert r.status == 200 and r.body["limit_on"] is True
    body = engine.status()
    assert body["limit_on"] is True
    assert body["profile"] == W.build_preset_profile("wifi")

    r = engine.api.post("/api/run", {"enable": False})
    assert r.status == 200 and r.body["limit_on"] is False
    body = engine.status()
    assert body["limit_on"] is False
    assert body["profile"] == W.default_profile(), "停止后参数应回到直连"
    assert body["preset_key"] == "wifi", "停止不该丢掉用户选的场景"


def test_run_rejects_non_boolean_enable(engine):
    r = engine.api.post("/api/run", {"enable": "false"})
    assert r.status == 400
    assert engine.status()["limit_on"] is False


def test_custom_profile_is_clamped_and_enables(engine):
    r = engine.api.post("/api/profile", {"down_kbps": -5, "latency_up_ms": 123})
    assert r.status == 200
    body = engine.status()
    assert body["profile"]["down_kbps"] == 0
    assert body["profile"]["latency_up_ms"] == 123
    assert body["limit_on"] is True
    assert body["preset_key"] == "custom"

# ---------------------------------------------------------------- 收敛契约
# 2026-11-14 全面检测发现：`/api/profile` 是**唯一直接接收外部任意 JSON 的入口**，
# 却没有复用 `_norm_user_profile()`（保存/应用用户预设都走那一个），而是自己写了
# 一份只做 `max(0, v)` 的简化版。上面那条用例只测了「负数」，恰好漏掉两个真陷阱：
#
#   {"down_kbps": true} → True 落库。isinstance(True, int) 为真、max(0, True) 仍是
#                          True，/api/status 于是返回 "down_kbps": true，前端读不懂；
#   {"down_kbps": 1e18} → 原样落库，而 Android 侧同一请求会被 Profile.apply() 的
#                          num(v, SpecGen.paramMax(...)) 夹到 spec 上限 —— 两端对
#                          同一份配置给出不同状态，违反「双端同构」。
#
# 教训：单测覆盖了正确函数（test_unit_profile.py 有 bool/上限用例），但没覆盖
# **调用点**，于是缺陷从两条用例的缝里漏过去了。下面把端到端行为钉死。

def test_profile_rejects_bool_as_number(engine):
    """`true` 不是带宽：必须被忽略，不能变成 1。"""
    assert engine.api.post("/api/profile", {"down_kbps": True}).status == 200
    body = engine.status()
    assert body["profile"]["down_kbps"] == 0
    assert body["limit_on"] is False


def test_profile_clamps_to_spec_max(engine):
    """超大值夹到 spec 上限，与 Android 的 num(v, paramMax) 同语义。"""
    assert engine.api.post("/api/profile", {"down_kbps": 1e18}).status == 200
    assert engine.status()["profile"]["down_kbps"] == W.PROF_LIMITS["down_kbps"]


def test_profile_ignores_string_and_unknown_key(engine):
    r = engine.api.post("/api/profile", {"down_kbps": "4000", "foo": 1})
    assert r.status == 200
    body = engine.status()
    assert body["profile"]["down_kbps"] == 0      # 字符串不是「差不多能用」
    assert "foo" not in body["profile"]


def test_profile_percent_fields_clamped(engine):
    """丢包 999% 与 100% 等价；-5% 就是 0。别让状态里出现 999。"""
    engine.api.post("/api/profile", {"loss_pct": 999, "disconnect_pct": -5})
    body = engine.status()
    assert body["profile"]["loss_pct"] == 100
    assert body["profile"]["disconnect_pct"] == 0


def test_profile_uses_the_same_norm_as_user_presets(engine):
    """同一份畸形输入，`/api/profile` 与「保存用户预设」必须给出同一份结果。

    这是防止两套实现再次分叉的核心断言：正确函数只该有一个。
    """
    payload = {"down_kbps": True, "loss_pct": 999, "up_kbps": 1e18, "foo": 1}
    expect = W._norm_user_profile("自定义", payload)
    engine.api.post("/api/profile", payload)
    got = engine.status()["profile"]
    for k in ("down_kbps", "up_kbps", "loss_pct"):
        assert got[k] == expect[k], "%s 两条路径不一致：%r vs %r" % (
            k, got[k], expect[k])


def test_stop_endpoint_is_idempotent(engine):
    engine.apply(latency_up_ms=200)
    for _ in range(2):
        r = engine.api.get("/api/stop")
        assert r.status == 200 and r.body["ok"] is True
    assert engine.status()["limit_on"] is False


def test_bad_preset_key_returns_400(engine):
    assert engine.api.post("/api/preset", {"key": "no-such"}).status == 400


def test_status_stays_responsive_while_pushes_stall(engine):
    """4 个推送卡在对端（对方 accept 后不回包）时，/api/status 仍要秒回。

    旧实现把推送放在控制线程里 join，4 条并发就能占满处理线程，
    GUI 每 500ms 的轮询会表现为「推送时界面卡住」。
    """
    preset = engine.api.post("/api/upreset",
                             {"name": "卡推送", "profile": {"down_kbps": 300}})
    assert preset.status == 200
    pid = preset.body["id"]

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    stalled = []
    stop = threading.Event()

    def acceptor():
        while not stop.is_set():
            try:
                c, _ = srv.accept()
            except OSError:
                return
            stalled.append(c)

    threading.Thread(target=acceptor, daemon=True).start()
    push_port = srv.getsockname()[1]

    def push():
        try:
            engine.api.post("/api/push",
                            {"peer": {"ip": "127.0.0.1", "share": push_port},
                             "ids": [pid]}, timeout=10)
        except Exception:
            pass

    threads = [threading.Thread(target=push, daemon=True) for _ in range(4)]
    for t in threads:
        t.start()
    try:
        time.sleep(0.4)
        t0 = time.monotonic()
        r = engine.api.get("/api/status", timeout=5)
        elapsed = time.monotonic() - t0
        assert r.status == 200
        assert elapsed < 0.5, "推送进行中 /api/status 用了 %.2fs" % elapsed
    finally:
        stop.set()
        srv.close()
        for c in stalled:
            try:
                c.close()
            except OSError:
                pass
        for t in threads:
            t.join(timeout=3)
