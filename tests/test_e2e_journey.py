# -*- coding: utf-8 -*-
"""端到端用户旅程：把 WeakNet 当成普通用户那样真的跑一遍。

覆盖链条
--------
1. 起一个真实的 WeakNet 进程（走 `weaknet.py` 的 `main()`：argparse、端口占用
   处理、`serve()`、日志落盘全都在）；
2. 控制口就绪（轮询 `/api/status`）；
3. 像配了显式代理的浏览器那样，发一个 absolute-URI 的 HTTP 请求穿过代理，
   拿到本地 origin 的完整响应；
4. 下发带宽参数并开启限速 → 同一个请求被压到设定速率；
5. 停止限速 → 同一个请求立刻回到直连速度；
6. 结束进程 → 端口释放。

为什么不用 conftest 的进程内 engine 夹具
----------------------------------------
进程内夹具直接调 `W.serve()`，跳过了只有真进程才会跑的那一段：参数解析、
端口冲突顺延、atexit 注册、`weaknet.log` 落盘、`G.lan_ip` 探测。这一层要的
正是「用户双击之后到底发生了什么」，所以必须真起进程。

为什么用裸 socket 而不是 urllib 发代理请求
------------------------------------------
`urllib` 的 `ProxyHandler` 会对 127.0.0.1 / localhost 调 `proxy_bypass()`
（Windows 走注册表 ProxyOverride），请求被**绕过代理直连**——测出来永远是
「不慢」，而且是假绿。裸 socket 发 `GET http://host:port/path HTTP/1.1`
正是 RFC 9112 §3.2.2 规定、浏览器配了显式代理时发出的第一个请求，字节级一致。

为什么子进程要经一层 launch 脚本
--------------------------------
`weaknet.py` 的存档 / 日志路径由 `_app_dir()` 决定，源码运行时就是仓库根。
直接起会写仓库里的 `weaknet_settings.json` 与 `weaknet.log`（那是本机开发者
自己的配置）。launch 脚本只改这三条路径再调真正的 `W.main()`，被测代码本身
一行没改。
"""
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import support  # noqa: E402
from support import CtrlClient, wait_until  # noqa: E402

pytestmark = pytest.mark.integration

# 256 KiB / 1024 kbps = 2.0 秒。选这个量级是因为：
#   太小时突发额度（0.25s 满速）会把总时长吃掉一半，测不出斜率；
#   太大时单条用例要 5 秒以上，日常回归变慢。
PAYLOAD = 256 * 1024
THROTTLE_KBPS = 1024
EXPECT_SEC = PAYLOAD * 8 / 1024.0 / THROTTLE_KBPS      # 2.0

LAUNCH = '''\
import asyncio
import os
import pathlib
import sys
import threading
import time

root, tmp = sys.argv[1], pathlib.Path(sys.argv[2])
sys.path.insert(0, root)
sys.path.insert(0, os.path.join(root, "tests"))

from support import subcov_begin, subcov_end

# 父进程在测覆盖率时，把本进程也接进同一条数据流（实现见 support.subcov_*）。
# 必须在 import weaknet 之前启动，否则模块级代码不会被记到。
_cov = subcov_begin(root)
if _cov is not None:
    # Proc.stop() 走 terminate()，Windows 上是 TerminateProcess，不给 atexit
    # 也不给 finally 任何机会。所以定时落盘：最多丢最后 1 秒，而这些行下一秒
    # 还会再执行一遍，对覆盖率统计没有影响。
    def _keep_saving():
        while True:
            time.sleep(1.0)
            try:
                _cov.save()
            except Exception:
                pass

    threading.Thread(target=_keep_saving, daemon=True).start()

import weaknet as W

W._PRESET_FILES = [tmp / "weaknet_presets.json"]
W._settings_file = lambda: tmp / "weaknet_settings.json"
W.LOG_FILE = tmp / "weaknet.log"
W._LOG_SINK = None

# 剩下的参数原样交给 main() 的 argparse
sys.argv = [sys.argv[0]] + sys.argv[3:]
try:
    asyncio.run(W.main())
finally:
    subcov_end(_cov)
'''


# ---------------------------------------------------------------- 本地 origin

@pytest.fixture
def origin():
    """本地 HTTP 源站：返回固定长度的字节流，不依赖外网。"""
    body = bytes(range(256)) * (PAYLOAD // 256)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield srv.server_address[1], body
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 工具

def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _can_connect(port, timeout=0.3):
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    except OSError:
        return False
    s.close()
    return True


def fetch_via_proxy(proxy_port, origin_port, timeout=30.0):
    """经代理取一次 origin 的响应，返回 (字节数, 耗时秒)。

    发的是 absolute-URI（`GET http://host:port/path`），也就是浏览器配了
    显式代理时发出的形态。响应按 Content-Length 读完，读不满算失败。
    """
    req = ("GET http://127.0.0.1:%d/blob HTTP/1.1\r\n"
           "Host: 127.0.0.1:%d\r\n"
           "Accept: */*\r\n"
           "Connection: close\r\n\r\n" % (origin_port, origin_port)).encode("ascii")
    t0 = time.monotonic()
    s = socket.create_connection(("127.0.0.1", proxy_port), timeout=timeout)
    try:
        s.sendall(req)
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = s.recv(65536)
            if not d:
                raise AssertionError("代理在响应头之前就关了连接：%r" % buf[:200])
            buf += d
        head, _, rest = buf.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 200"), head[:200]
        length = None
        for line in head.split(b"\r\n")[1:]:
            k, _, v = line.partition(b":")
            if k.strip().lower() == b"content-length":
                length = int(v.strip())
        assert length is not None, "响应没有 Content-Length：%r" % head[:200]
        body = bytearray(rest)
        while len(body) < length:
            d = s.recv(65536)
            if not d:
                break
            body += d
    finally:
        s.close()
    return len(body), max(time.monotonic() - t0, 1e-6)


def _subcov_target(tag):
    """父进程正在测覆盖率时，给子进程分配一个数据文件；否则返回 None。

    `WN_E2E_NO_SUBCOV=1` 可关闭，用于排查「子进程覆盖率拖慢限速」这类问题。
    """
    return support.subcov_target(tag, disable_env="WN_E2E_NO_SUBCOV")


class Proc:
    """跑着的 WeakNet 进程 + 它的控制口客户端。"""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.proxy_port = _free_port()
        self.ctrl_port = _free_port()
        self.out_path = tmp_path / "stdout.txt"
        launch = tmp_path / "launch.py"
        launch.write_text(LAUNCH, encoding="utf-8")
        self._out = open(self.out_path, "wb")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        subcov = _subcov_target("e2e.%d_%d" % (os.getpid(), self.proxy_port))
        if subcov:
            env[support.SUBCOV_ENV] = subcov
        else:
            env.pop(support.SUBCOV_ENV, None)
        self.proc = subprocess.Popen(
            [sys.executable, str(launch), str(ROOT), str(tmp_path),
             "--proxy-port", str(self.proxy_port),
             "--ctrl-port", str(self.ctrl_port)],
            cwd=str(tmp_path), stdout=self._out, stderr=subprocess.STDOUT,
            env=env)
        self.api = CtrlClient("127.0.0.1", self.ctrl_port, timeout=10.0)

    def status(self):
        return self.api.get("/api/status").body

    def wait_ready(self, timeout=30.0):
        def ok():
            if self.proc.poll() is not None:
                return False
            try:
                r = self.api.get("/api/status", timeout=1.5)
            except Exception:
                return False
            return r.status == 200 and isinstance(r.body, dict) and "profile" in r.body

        if not wait_until(ok, timeout=timeout, interval=0.1):
            raise AssertionError(
                "控制口 %.0fs 内没就绪（进程 rc=%s）\n--- stdout ---\n%s"
                % (timeout, self.proc.poll(), self.stdout()))
        return self.status()

    def stdout(self):
        try:
            self._out.flush()
            return self.out_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except Exception:
            return "(读不到)"

    def stop(self, timeout=20.0):
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            rc = self.proc.wait(timeout=timeout)
        try:
            self._out.close()
        except Exception:
            pass
        return rc


@pytest.fixture
def wn(tmp_path):
    p = Proc(tmp_path)
    try:
        yield p
    finally:
        p.stop()


# ---------------------------------------------------------------- 主旅程

def test_cli_journey_start_proxy_throttle_stop(wn, origin):
    """一个用户从「启动」到「关掉」的完整路径。"""
    origin_port, body = origin

    # 1) 控制口就绪。状态里的 listen 必须就是命令行给的那两个端口 ——
    #    顺延到别的端口不算错，但用户看到的地址必须与实际一致。
    st = wn.wait_ready()
    assert st["listen"] == {"host": "127.0.0.1", "port": wn.proxy_port}, st["listen"]
    assert st["limit_on"] is False
    assert st["sysproxy"] is False or st["sysproxy"] is True   # 只断言字段存在
    # 真实进程真的打印了启动横幅（log() 里 print(flush=True)）
    assert "127.0.0.1:%d" % wn.ctrl_port in wn.stdout()

    # 2) 直连基线：同样的请求、不限期，应当远快于限速后的预期值
    n, base = fetch_via_proxy(wn.proxy_port, origin_port)
    assert n == len(body), "响应被截断：%d != %d" % (n, len(body))
    assert base < EXPECT_SEC / 2, "本机回环直连不该这么慢：%.2fs" % base

    # 3) 下发参数 + 开启限速（两个入口：/api/profile 写参数，/api/run 开开关）
    r = wn.api.post("/api/profile", {"down_kbps": THROTTLE_KBPS})
    assert r.status == 200, r.body
    r = wn.api.post("/api/run", {"enable": True})
    assert r.status == 200 and r.body["limit_on"] is True, r.body
    assert wn.status()["profile"]["down_kbps"] == THROTTLE_KBPS

    # 4) 限速生效：吞吐落在设定值附近（突发额度 0.25s 会让实测略高于名义值，
    #    所以容差给到 0.6~1.6 倍；关键是它必须与基线拉开一个数量级）
    n2, slow = fetch_via_proxy(wn.proxy_port, origin_port)
    assert n2 == len(body), "限速下响应被截断：%d != %d" % (n2, len(body))
    got_kbps = len(body) * 8 / 1024.0 / slow
    # 容差不是随手给的：令牌桶有 0.25s 的突发额度，256 KiB 走 1024 kbps 时
    # 前 32 KiB 几乎瞬时到账，实测稳定在名义值的 1.09 倍左右。所以窗口取
    # 0.75~1.40 —— 既容得下这个结构性偏高，又能让「限速值写错 2 倍」直接红。
    assert 0.75 * THROTTLE_KBPS <= got_kbps <= 1.40 * THROTTLE_KBPS, (
        "实测 %.0f kbps，设定 %d kbps（耗时 %.2fs）" % (got_kbps, THROTTLE_KBPS, slow))
    assert slow >= base * 3, "限速前后没拉开差距：%.2fs vs %.2fs" % (slow, base)

    # 5) 停止限速：同一个请求必须立刻回到直连速度（不是「下次连接才生效」）
    r = wn.api.post("/api/run", {"enable": False})
    assert r.status == 200 and r.body["limit_on"] is False, r.body
    n3, fast = fetch_via_proxy(wn.proxy_port, origin_port)
    assert n3 == len(body)
    assert fast < EXPECT_SEC / 2, "停止后仍然慢：%.2fs" % fast
    assert fast < slow / 2

    # 6) 结束进程：端口必须真的释放（否则用户下次启动会撞端口）
    rc = wn.stop()
    assert wait_until(lambda: not _can_connect(wn.ctrl_port), timeout=10.0), \
        "控制口 %d 在进程退出后仍然可连" % wn.ctrl_port
    assert wait_until(lambda: not _can_connect(wn.proxy_port), timeout=10.0), \
        "代理口 %d 在进程退出后仍然可连" % wn.proxy_port
    # Windows 没有可捕获的 SIGTERM（terminate 就是 TerminateProcess），
    # 退出码没有语义；POSIX 上则应正常退出。
    if os.name != "nt":
        assert rc == 0, "POSIX 下应正常退出，rc=%s" % rc


def test_stop_keeps_draft_and_resume_reuses_it(wn, origin):
    """停止 → 再开启，参数不能被预设冲掉。

    真机踩过的坑：选 4G → 把延迟调到 800 → 停一下再开，回到预设的 60ms，
    前后两次测的不是同一套参数。这里用带宽复现同一条路径。
    """
    origin_port, _body = origin
    wn.wait_ready()
    wn.api.post("/api/profile", {"down_kbps": THROTTLE_KBPS})
    wn.api.post("/api/run", {"enable": True})
    _n, slow = fetch_via_proxy(wn.proxy_port, origin_port)
    assert slow >= EXPECT_SEC * 0.6

    wn.api.post("/api/run", {"enable": False})
    st = wn.status()
    assert st["limit_on"] is False
    assert st["profile"]["down_kbps"] == 0, "停止后应回到直连参数"

    wn.api.post("/api/run", {"enable": True})
    st = wn.status()
    assert st["limit_on"] is True
    assert st["profile"]["down_kbps"] == THROTTLE_KBPS, "再开启把参数冲掉了"
    _n2, again = fetch_via_proxy(wn.proxy_port, origin_port)
    assert again >= EXPECT_SEC * 0.6


# ---------------------------------------------------------------- 系统代理

REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
REG_NAMES = ("ProxyEnable", "ProxyServer", "ProxyOverride",
             "AutoConfigURL", "AutoDetect")


def _reg_snapshot():
    """读真实注册表：{name: (值, 类型) 或 None（字段不存在）}。"""
    import winreg
    out = {}
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ)
    try:
        for n in REG_NAMES:
            try:
                out[n] = winreg.QueryValueEx(k, n)
            except FileNotFoundError:
                out[n] = None
    finally:
        winreg.CloseKey(k)
    return out


def _reg_restore(snap):
    """无条件按快照还原（不信被测代码的回滚，测试自己兜一层）。"""
    import winreg
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE)
    try:
        for n, v in snap.items():
            if v is None:
                try:
                    winreg.DeleteValue(k, n)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(k, n, 0, v[1], v[0])
    finally:
        winreg.CloseKey(k)


@pytest.mark.skipif(os.name != "nt", reason="系统代理接管只有 Windows 有")
@pytest.mark.skipif(os.environ.get("WN_E2E_SYSPROXY") != "1",
                    reason="会真的改本机注册表；默认关，CI 用 WN_E2E_SYSPROXY=1 开")
def test_system_proxy_takeover_then_restore(wn, origin):
    """接管 → 经代理仍能上网 → 解除 → 注册表逐字段逐类型回到原样。"""
    origin_port, body = origin
    snap = _reg_snapshot()
    try:
        wn.wait_ready()
        r = wn.api.post("/api/sysproxy", {"enable": True})
        assert r.status == 200 and r.body["ok"] is True, r.body
        cur = _reg_snapshot()
        assert cur["ProxyEnable"][0] == 1
        assert cur["ProxyServer"][0] == "127.0.0.1:%d" % wn.proxy_port
        # PAC 必须被摘掉，否则 WinINET 优先走脚本，静态代理写了也不生效
        assert cur["AutoConfigURL"] is None
        st = wn.status()
        assert st["sysproxy"] is True and st["sysproxy_owned"] is True

        # 接管状态下流量仍然通（这是「一键接管」的全部意义）
        n, _t = fetch_via_proxy(wn.proxy_port, origin_port)
        assert n == len(body)

        r = wn.api.post("/api/sysproxy", {"enable": False})
        assert r.status == 200 and r.body["ok"] is True, r.body
        # 逐字段、逐类型等于接管前 —— 只比数值不比类型会把 DWORD 写成 SZ 也放过
        assert _reg_snapshot() == snap, "系统代理没有被完整还原"
        assert wn.status()["sysproxy_owned"] is False
    finally:
        wn.stop()
        _reg_restore(snap)
