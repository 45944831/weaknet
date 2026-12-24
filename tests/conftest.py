# -*- coding: utf-8 -*-
"""pytest 夹具。

设计要点
--------
* 每个用例都有自己的临时存储目录：自定义场景 / 设置 / 日志一律写 tmp_path，
  绝不动仓库里的 weaknet_presets.json 与 weaknet_settings.json。
* engine 在独立线程里跑自己的事件循环（端口传 0，随机分配），用例通过 HTTP
  访问它 —— 与 GUI/脚本用的是同一条路径，测的是真实管道而不是 mock。
* 共享服务默认关闭：共享会绑定 0.0.0.0 并广播 UDP，CI 里既慢又容易被防火墙拦，
  需要它的用例自己起 handle_share（见 test_integration_share.py）。
* GUI 回调探针的 `cb` 夹具也在这里，但它只跑一次子进程探针 —— 放 conftest 是
  为了不让 9 个 test_gui_cb_*.py 各自 import 一个同名 fixture（那会撞 ruff 的
  F811）。实现见 tests/_cb_probe.py，理由见那个文件的头。
"""
import asyncio
import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import weaknet as W
import wn_identity as I  # noqa: E402
import wn_preset as P  # noqa: E402
import wn_base as WB  # noqa: E402  —— 日志底座：log() 读的是 wn_base 的 _LOG_SINK
import wn_share as SH  # noqa: E402  —— 共享真正起在 wn_share，serve() 调的是 SH.start_sharing
from _cb_probe import run_probe  # noqa: E402
from support import CtrlClient  # noqa: E402

try:                        # Windows 控制台是 GBK：中文用例名打印不能炸
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ---------------------------------------------------------------- GUI 回调探针

@pytest.fixture(scope="session")
def cb():
    """跑一次 GUI 回调探针（子进程），把 185 步的观察结果交给回调用例读。

    session 作用域：探针几十秒一次，9 个 test_gui_cb_*.py 各跑一次纯属浪费。
    见 `tests/_cb_probe.py` 的 `run_probe()`。
    """
    return run_probe()


# ---------------------------------------------------------------- 状态复位

def reset_engine_state():
    """把模块级 G 复位成「刚启动、直连」的样子。

    profile 原地 clear/update 而不是换 dict：在途连接持有的是同一个 dict 引用，
    换掉的话上一个用例的连接会继续按旧参数跑（真机上这就是「点了停止还是慢」）。
    """
    prof = W.G.profile
    prof.clear()
    prof.update(W.default_profile())
    W.G.preset_key = "direct"
    W.G.limit_on = False
    W.G.last_profile = None
    W.G.gate_open = True
    W.G.gen = 0
    W.G.wake = None
    W.G.profile_gen = 0
    W.G.proc_name_cache = {"at": 0.0, "map": {}}
    W.G.sysproxy_prev = None
    W.G.sysproxy_written = None
    W.G.sysproxy_on = False
    W.G.flap_task = None
    W.G.combo_task = None
    W.G.combo_id = None
    W.G.combo_step = -1
    W.G.combo_deadline = 0
    W.G.rtt_samples.clear()
    W.G.loss_hits.clear()
    W.G.combo_trigger_last = 0.0
    W.G.combo_trigger_armed = True
    W.G.combo_trigger_fired = False
    # 接管范围：漏了这两行，任何把范围改成「只接管 / 排除」的用例都会泄漏给
    # 后面的用例（表现为 /api/scope 返回 exclude，而它自己没设过）
    W.G.scope_mode = "all"
    W.G.scope_list = []
    W.G.active.clear()
    W.G.contexts.clear()
    W.G.events.clear()
    W.G.inbox.clear()
    W.G.peers.clear()
    W.G.conns_total = 0
    W.G.conns_active = 0
    W.G.bytes_up = 0
    W.G.bytes_down = 0
    W.G.bytes_bypass = 0
    # 测试会话：不复位的话上例的基线和累计故障会算进下例的报告
    W.G.test_seq = 0
    W.G.test_open = False
    W.G.test_started_at = 0.0
    W.G.test_base = {}
    W.G.test_fault_base = {}
    W.G.test_started_mono = 0.0
    W.G.test_final = None
    W.G.test_scenes = []
    W.G.test_participants = set()
    W.G.test_event_base = 0
    W.G.metrics = {}
    W.G.test_metrics_base = {}
    W.G.fault_cum.clear()
    W.G.pending_profile = None
    W.G.pending_key = ""
    W.G.share_pin = ""
    W.G.allow_legacy = False
    W.G.share_fail.clear()   # PIN 失败计数：上例遗留的锁定会污染下例
    W.G.share_port = 0
    W.G.share_server = None
    # 代理 / 控制口全局端口：engine 夹具用 port=0 起真实服务，serve() 会把
    # 实际分配到的随机端口回写进 G。不复位的话，上一条 engine 用例用过
    # 34567 这类随机端口后，后续「代理自身端口必须拒」的用例会按
    # G.proxy_port 去判，结果取决于用例顺序（单独跑绿、全量跑红）。
    W.G.proxy_port = W.DEFAULT_PROXY_PORT
    W.G.ctrl_port = W.DEFAULT_CTRL_PORT
    W.G.proxy_host = "127.0.0.1"
    # ---- 以下字段原先没复位，用例顺序会决定结果 ----
    # 令牌桶：上例限速后残留的桶会让下例「刚开启就按旧速率跑」；
    # 用户预设/组合缓存：残留会让「空存档」用例读到上例写入的项；
    # 共享身份与发现开关：残留会让广播相关用例误判「已经监听」。
    W.G.snapshot_seq = 0
    W.G.event_seq = 0
    W.G.proxy_server = None
    W.G.lan_ip = "127.0.0.1"
    W.G.started_at = time.time()
    W.G.started_mono = time.monotonic()
    W.G.scope_seen = {}
    W.G.bucket_up = None
    W.G.bucket_down = None
    W.G.user_presets = None
    W.G.combos = None
    W.G.self_id = ""
    W.G.user_name = ""
    W.G.discover_listen = False


@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    """把落盘位置全部指到 tmp_path，并装上假身份。"""
    store = tmp_path / "weaknet_presets.json"
    monkeypatch.setattr(P, "_PRESET_FILES", [store], raising=False)
    monkeypatch.setattr(I, "_settings_file",
                        lambda: tmp_path / "weaknet_settings.json")
    # 日志层已下沉到 wn_base（2026-12-10）：log() 在本模块内读 _LOG_SINK /
    # LOG_FILE，打门面无效。两处都要打，W 侧留给仍按老路径读取的代码。
    monkeypatch.setattr(WB, "LOG_FILE", tmp_path / "weaknet.log", raising=False)
    monkeypatch.setattr(WB, "_LOG_SINK", None, raising=False)
    monkeypatch.setattr(W, "LOG_FILE", tmp_path / "weaknet.log", raising=False)
    monkeypatch.setattr(W, "_LOG_SINK", None, raising=False)
    monkeypatch.setattr(W.G, "user_presets", None)
    monkeypatch.setattr(W.G, "combos", None)
    # 一般用例要的是「空存档」；出厂默认注入只在 test_unit_defaults.py 里
    # 显式把 _seeded 置 False 后再验，别让 5+5 默认项混进老断言。
    monkeypatch.setattr(P, "_seeded", True, raising=False)
    W.G.inbox.clear()
    W.G.peers.clear()
    # 共享鉴权状态是模块级全局，用例里直接赋值（含 API 写入）会泄漏给后续
    # 用例。进入/退出都钉成默认值，保证用例顺序无关；这里用直接赋值而不是
    # monkeypatch，是因为退出时要还原成「默认值」而不是「进入时的残留值」。
    W.G.share_pin = ""
    W.G.allow_legacy = False
    W.G.share_fail.clear()   # PIN 失败计数同样会跨用例泄漏（reset_engine_state 也复位它）
    W.ensure_identity()
    try:
        yield tmp_path
    finally:
        W.G.share_pin = ""
        W.G.allow_legacy = False
        W.G.share_fail.clear()


# ---------------------------------------------------------------- 进程内引擎

class Engine:
    """在别的事件循环里跑着的 WeakNet，用例只通过 socket 和它说话。"""

    def __init__(self, proxy_port, ctrl_port):
        self.proxy_port = proxy_port
        self.ctrl_port = ctrl_port
        self.proxy = ("127.0.0.1", proxy_port)
        self.api = CtrlClient("127.0.0.1", ctrl_port)
        # 引擎自己那条事件循环。诊断用（例如确认慢回调探针是否真的生效）需要它。
        self.loop = None

    def apply(self, **params):
        """下发自定义参数（会顺带打开限速）"""
        return self.api.post("/api/profile", params)

    def status(self):
        r = self.api.get("/api/status")
        assert r.status == 200, r.body
        return r.body

    def wait_status(self, pred, timeout=10.0):
        from support import wait_until
        return wait_until(lambda: pred(self.status()) or False, timeout)


class _EngineThread(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="weaknet-engine")
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.error = None
        self.proxy = None
        self.ctrl = None
        self.proxy_port = 0
        self.ctrl_port = 0

    def run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._boot())
            self.ready.set()
            self.loop.run_forever()
        except BaseException as e:          # 启动失败要在主线程里报出来
            self.error = e
            self.ready.set()
        finally:
            try:
                self.loop.close()
            except Exception:
                pass

    async def _boot(self):
        self.proxy, self.ctrl = await W.serve("127.0.0.1", 0, 0)
        self.proxy_port = self.proxy.sockets[0].getsockname()[1]
        self.ctrl_port = self.ctrl.sockets[0].getsockname()[1]

    async def _shutdown(self):
        for srv in (self.proxy, self.ctrl):
            if srv is not None:
                srv.close()
        for srv in (self.proxy, self.ctrl):
            if srv is not None:
                await srv.wait_closed()
        for w in list(W.G.active):
            try:
                w.close()
            except Exception:
                pass
        me = asyncio.current_task()
        pending = [t for t in asyncio.all_tasks() if t is not me]
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.sleep(0)

    def stop(self):
        """在引擎自己的循环里优雅收尾，再停循环、关循环。

        不能在别的线程直接 loop.stop() 然后 run_until_complete(_shutdown())：
        Windows 的 proactor 在仍有未完成的 overlapped I/O 时被重新驱动，
        会直接 access violation（进程崩溃，而不是用例失败）。
        """
        if not self.ready.is_set():
            return
        if self.error is None and self.loop.is_running():
            try:
                fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)
                fut.result(timeout=10)
            except Exception:
                pass
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.join(timeout=15)


@pytest.fixture
def engine(tmp_store, monkeypatch):
    reset_engine_state()

    async def _skip_sharing():
        return None

    # 门面那份也打，但真正的调用点在 wn_serve.serve() → SH.start_sharing()：
    # 只打门面只改了副本，真共享照样绑定 0.0.0.0 广播（已用插桩实测）。
    monkeypatch.setattr(W, "start_sharing", _skip_sharing)
    monkeypatch.setattr(SH, "start_sharing", _skip_sharing)
    th = _EngineThread()
    th.start()
    if not th.ready.wait(20) or th.error is not None:
        th.stop()
        pytest.fail("进程内引擎启动失败：%r" % (th.error,))
    try:
        eng = Engine(th.proxy_port, th.ctrl_port)
        eng.loop = th.loop
        yield eng
    finally:
        th.stop()
        reset_engine_state()


# ---------------------------------------------------------------- 本地源站

class Origin:
    def __init__(self, server):
        self.server = server
        self.host = "127.0.0.1"
        self.port = server.server_address[1]
        # keep-alive 用例要判「三个请求只建一条上游连接」。客户端数不出来：
        # 连接被复用时段口不变，只有源站自己按 peer 端口记账才看得见。
        self.state = {"requests": 0, "conns": {}}
        server.origin = self

    def reset(self):
        self.state["requests"] = 0
        self.state["conns"].clear()

    def url(self, path):
        return "http://%s:%d%s" % (self.host, self.port, path)


class _OriginHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def log_error(self, fmt, *args):
        # 弱网用例会故意掐断连接，源站写失败是预期内的，不该在测试输出里
        # 打一整段 traceback 把真正的失败信息淹掉
        pass

    def _track(self):
        """按上游连接端口计数；/stats 自己不算，否则「3 请求」会读成 4。"""
        if self.path.startswith("/stats"):
            return
        st = self.server.origin.state
        st["requests"] += 1
        port = self.connection.getpeername()[1]
        st["conns"][port] = st["conns"].get(port, 0) + 1

    def _send_bytes(self, body, ctype="application/octet-stream"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_GET(self):
        self._track()
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/small":
            self._send_bytes(b"weaknet-origin-small", "text/plain")
            return
        if u.path == "/cl":
            # 精确匹配：/close 也以 /cl 开头，用前缀判断会被这条抢走
            self._send_bytes(b"y" * (max(1, int(q.get("n", "1"))) * 1024))
            return
        if u.path == "/chunked":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in (b"aaaa", b"bbbbbb", b"c" * 100):
                self.wfile.write(b"%x\r\n" % len(part) + part + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            return
        if u.path == "/close":
            # 上游声明 Connection: close：代理应当主动重连，客户端无感
            body = b"bye"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")   # 自动置 close_connection
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            return
        if u.path == "/silent-close":
            # 发完整响应后直接关连接，但**不**声明 Connection: close。
            # 代理会以为这条上游还能复用，下一个请求才撞上 EOF ——
            # keep-alive 复用最经典的竞态，必须能重连重试而不是回 502。
            self._send_bytes(b"bye", "text/plain")
            self.close_connection = True
            return
        if u.path == "/interim":
            # 1xx 只是过渡：代理要原样转给客户端，然后继续读最终响应
            body = b"after-interim"
            self.wfile.write(b"HTTP/1.1 103 Early Hints\r\n"
                             b"Link: </a.css>; rel=preload\r\n\r\n")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            return
        if u.path == "/stats":
            self._send_bytes(json.dumps(self.server.origin.state).encode(),
                             "application/json")
            return
        if u.path == "/big":
            kb = max(1, int(q.get("kb", "512")))
            self._send_bytes(b"x" * (kb * 1024))
            return
        if u.path == "/slow":
            total = max(1, int(q.get("kb", "64"))) * 1024
            chunk = max(1, int(q.get("chunk", "4096")))
            delay = float(q.get("delay", "0.02"))
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(total))
            self.end_headers()
            sent = 0
            try:
                while sent < total:
                    n = min(chunk, total - sent)
                    self.wfile.write(b"s" * n)
                    self.wfile.flush()
                    sent += n
                    time.sleep(delay)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        self.send_error(404)

    def do_POST(self):
        # 带回声的 POST：keep-alive 路径遇到带体请求会退回单请求分支，
        # 要能验证「正文完整转发、响应原样回来」。
        self._track()
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()


@pytest.fixture
def http_origin():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _OriginHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True,
                          name="origin-http")
    th.start()
    try:
        yield Origin(srv)
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)
