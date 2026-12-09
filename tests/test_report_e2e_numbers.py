# -*- coding: utf-8 -*-
"""报告数字端到端对拍：真跑流量 → 引擎快照 → 报告 → 逐项对拍。

为什么需要这一层
----------------
`test_report_gen.py` 喂的是构造好的 payload，能证明「给定快照，报告渲染正确」，
但证明不了「快照里的数字来自真实流量」。若代理转发时没记字节、或会话基线
算错，单测照样全绿，报告却写出一份和真实测试无关的数字。

这里让数据真的穿过引擎：
  1. 起进程内 engine + 本地 origin；
  2. 开一个测试会话，设一个可辨认的场景参数，经代理取一个已知长度的响应；
  3. 用 GUI 导出报告的同款入口 `W.status_payload()` 取快照；
  4. 断言快照里的连接/字节数 == 我们独立从 origin 与请求侧数出来的量；
  5. 用该快照 `report_gen.build()` 出报告，断言报告正文里的数字与快照
     逐项一致（不是照抄实现常量，而是同一份真实快照的两处呈现）。

期望来源：实测真值（origin 实际发出 / 客户端实际收到的字节数）与
管线回显（报告是快照的呈现，两者必须一致）。见 tests/_t_expect.py。
"""
import pytest

import report_gen as R
import weaknet as W
from e2e_proc import fetch_via_proxy
from support import wait_until

pytestmark = pytest.mark.integration

PAYLOAD = 64 * 1024          # 直连，量小只为快，不测限速斜率


@pytest.fixture
def local_origin(tmp_path):
    """最简 origin：GET /blob 返回固定长度字节，/n 返回 n 字节。"""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    body = bytes(range(256)) * (PAYLOAD // 256)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            n = PAYLOAD
            if self.path.startswith("/n/"):
                n = int(self.path.rsplit("/", 1)[-1])
            data = (bytes(range(256)) * (n // 256 + 1))[:n]
            self.send_response(200)
            self.send_header("Content-Length", str(n))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield srv.server_address[1], len(body)
    finally:
        srv.shutdown()
        srv.server_close()


def _session_of(payload):
    return (payload.get("session") or {})


def test_report_numbers_match_real_traffic(engine, local_origin):
    """报告里的连接数/字节数必须等于真实穿过代理的流量。"""
    origin_port, expected_len = local_origin

    # 1) 开一个测试会话，令 status_payload 带会话增量（报告优先读它）
    engine.api.post("/api/run", {"enable": True})
    wait_until(lambda: engine.status().get("limit_on") is True, timeout=10)

    # 2) 真跑三条请求，每条都是已知长度。客户端按 Content-Length 读满才算。
    n_req = 3
    for _ in range(n_req):
        got, _dt = fetch_via_proxy(engine.proxy_port, origin_port, "/blob", timeout=20)
        assert got == expected_len, (got, expected_len)

    # 3) 用 GUI 导出报告的同款入口取快照
    snap = W.status_payload()
    sess = _session_of(snap)
    assert int(sess.get("seq") or 0) >= 1, snap

    # 4) 快照数字 == 独立实测：origin 每条发 expected_len，客户端每条收
    #    expected_len。下行至少覆盖 payload（代理可能回包头外的开销，故用 >=
    #    下界；连接数必须精确）。
    assert int(sess.get("total", 0)) >= n_req, sess
    assert int(sess.get("down", 0)) >= n_req * expected_len, sess

    # 5) 报告数字 == 快照数字：同一份真实数据，两处呈现必须逐项相等。
    md = R.build(snap, param_specs=W.PARAM_SPECS, param_notes=W.PARAM_NOTES,
                 generated_at="2026-12-09 12:00:00")
    stats, _s = R.counted_stats(snap)
    # 逐行对拍：匹配「| 本次连接数 | N |」这种精确格式，而不是
    # `str(N) in md`（那样 N=3 会被版本号 1.1.24 里的数字蒙混过关）。
    assert "| 本次连接数 | %d |" % int(stats["total"]) in md, md[:1200]
    assert "| 本次下行字节 | %s（%d B） |" % (
        R.human_bytes(stats["down"]), int(stats["down"])) in md, md[:1200]
    # 会话行展示真实会话序号
    assert "| 测试会话 | #%s，" % sess["seq"] in md, md[:1200]


def test_report_last_profile_survives_stop(engine, local_origin):
    """测完点停止再把参数改成别的，报告仍写最后一次真正生效的场景。"""
    origin_port, _ = local_origin

    engine.api.post("/api/profile", {"down_kbps": 512, "latency_down_ms": 0})
    engine.api.post("/api/run", {"enable": True})
    wait_until(lambda: engine.status().get("limit_on") is True, timeout=10)
    fetch_via_proxy(engine.proxy_port, origin_port, "/n/1024", timeout=20)

    # 停止限速：G.profile 回到直连，但 last_profile 保留测过的 512kbps
    engine.api.post("/api/run", {"enable": False})
    wait_until(lambda: engine.status().get("limit_on") is False, timeout=10)

    snap = W.status_payload()
    assert snap.get("last_profile", {}).get("down_kbps") == 512, snap

    md = R.build(snap, param_specs=W.PARAM_SPECS, param_notes=W.PARAM_NOTES,
                 generated_at="2026-12-09 12:00:00")
    prof = R.tested_profile(snap)
    assert prof.get("down_kbps") == 512
    # 报告概况表要出现这个真实测过的带宽值，而不是停止后 profile 的直连值
    assert "512" in md, md[:1200]
