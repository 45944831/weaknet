# -*- coding: utf-8 -*-
"""真进程跑 WeakNet 的公共脚手架：起进程、等就绪、经代理取一次响应。

为什么要单独一个模块
--------------------
「起一个真的 weaknet.py 进程」这件事，单实例用户旅程（test_e2e_journey.py）
与双开 / 端口冲突（test_integration_multi_instance.py）都要做。脚手架里有几处
不显眼但必须逐字一致的细节：

  * 子进程覆盖率必须在 `import weaknet` **之前**接上，晚一行模块级代码就漏；
  * 存档 / 日志路径要重定向到临时目录，否则跑一次测试就把开发者自己的
    weaknet_settings.json 改了；
  * `terminate()` 在 Windows 上是 TerminateProcess，不给 atexit 任何机会，
    所以覆盖率数据要定时落盘。

复制一份必然漂移，而漂移的表现是「其中一个文件偶尔挂住」或「跑完发现配置
被改过」，都属于很难查的那类。抽出来之后两个文件共用同一条启动路径。

为什么子进程要经一层 launch 脚本
--------------------------------
`weaknet.py` 的存档 / 日志路径由 `_app_dir()` 决定，源码运行时就是仓库根。
直接起会写仓库里的 weaknet_settings.json 与 weaknet.log。launch 脚本只改这几条
路径再调真正的 `W.main()`，被测代码本身一行没改 —— 测的仍是用户双击后跑的
那条路径（argparse、端口顺延、serve、日志落盘全都在）。
"""
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import support  # noqa: E402
from support import CtrlClient, wait_until  # noqa: E402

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

import wn_preset as P
import wn_base as WB  # 日志层已下沉：log() 读的是 wn_base 的全局

P._PRESET_FILES = [tmp / "weaknet_presets.json"]
W._settings_file = lambda: tmp / "weaknet_settings.json"
W.LOG_FILE = tmp / "weaknet.log"
W._LOG_SINK = None
WB.LOG_FILE = tmp / "weaknet.log"
WB._LOG_SINK = None

# 剩下的参数原样交给 main() 的 argparse
sys.argv = [sys.argv[0]] + sys.argv[3:]
try:
    asyncio.run(W.main())
finally:
    subcov_end(_cov)
'''

# 启动横幅里那行 `控制接口 :  http://127.0.0.1:8899/`。端口顺延之后，命令行给的
# 那个不再是真实端口，横幅是唯一能拿到真值的地方 —— 用户看到的也是这一行。
BANNER_CTRL = re.compile(r"控制接口\s*:\s+http://127\.0\.0\.1:(\d+)/")


# ---------------------------------------------------------------- 小工具

def free_port(host="127.0.0.1"):
    """向系统要一个当前空闲的端口（拿到后立刻释放，存在极小的被抢窗口）。"""
    s = socket.socket()
    try:
        s.bind((host, 0))
        return s.getsockname()[1]
    finally:
        s.close()


def can_connect(port, host="127.0.0.1", timeout=0.3):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return False
    s.close()
    return True


def fetch_via_proxy(proxy_port, origin_port, path="/blob", timeout=30.0):
    """经代理取一次 origin 的响应，返回 (字节数, 耗时秒)。

    发的是 absolute-URI（`GET http://host:port/path`），也就是浏览器配了
    显式代理时发出的形态。响应按 Content-Length 读完，读不满算失败。
    """
    req = ("GET http://127.0.0.1:%d%s HTTP/1.1\r\n"
           "Host: 127.0.0.1:%d\r\n"
           "Accept: */*\r\n"
           "Connection: close\r\n\r\n"
           % (origin_port, path, origin_port)).encode("ascii")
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


def subcov_target(tag, disable_env="WN_E2E_NO_SUBCOV"):
    """父进程正在测覆盖率时，给子进程分配一个数据文件；否则返回 None。

    `WN_E2E_NO_SUBCOV=1` 可关闭，用于排查「子进程覆盖率拖慢限速」这类问题。
    """
    return support.subcov_target(tag, disable_env=disable_env)


# ---------------------------------------------------------------- 进程

class Proc:
    """一个跑着的 WeakNet 进程 + 指向它控制口的客户端。"""

    def __init__(self, tmp_path, proxy_port=None, ctrl_port=None, extra=(),
                 launch_code=None):
        """`launch_code` 只给需要在 W.main() 前加引导代码的用例用（如自触发信号）。

        默认仍写共用 LAUNCH，逐字保持原有启动路径，避免常规用例被引导代码影响。
        """
        self.tmp = Path(tmp_path)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.proxy_port = int(proxy_port or free_port())
        self.ctrl_port = int(ctrl_port or free_port())
        self.out_path = self.tmp / "stdout.txt"
        launch = self.tmp / "launch.py"
        launch.write_text(LAUNCH if launch_code is None else launch_code,
                          encoding="utf-8")
        self._out = open(self.out_path, "wb")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        subcov = subcov_target("e2e.%d_%d" % (os.getpid(), self.proxy_port))
        if subcov:
            env[support.SUBCOV_ENV] = subcov
        else:
            env.pop(support.SUBCOV_ENV, None)
        argv = [sys.executable, str(launch), str(ROOT), str(self.tmp),
                "--proxy-port", str(self.proxy_port),
                "--ctrl-port", str(self.ctrl_port)]
        argv.extend(extra)
        self.proc = subprocess.Popen(
            argv, cwd=str(self.tmp), stdout=self._out, stderr=subprocess.STDOUT,
            env=env)
        self.api = CtrlClient("127.0.0.1", self.ctrl_port, timeout=10.0)

    # -- 状态 ----------------------------------------------------------

    def status(self):
        return self.api.get("/api/status").body

    def stdout(self):
        try:
            self._out.flush()
            return self.out_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return "(读不到)"

    def wait_ready(self, timeout=30.0):
        """轮询控制口直到它返回一份带 profile 的状态。"""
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
                % (timeout, self.proc.poll(), self.stdout()[-2000:]))
        return self.status()

    def wait_ctrl_port(self, timeout=30.0):
        """从启动横幅里读出**实际**控制口，并把客户端指过去。

        端口顺延（被别的程序占 / 双开）之后，命令行给的那个不再是真实端口。
        """
        def find():
            if self.proc.poll() is not None:
                return -1              # 进程已经退了，别白等满整个超时
            m = BANNER_CTRL.search(self.stdout())
            return int(m.group(1)) if m else None

        port = wait_until(find, timeout=timeout, interval=0.1)
        if not port or port < 0:
            raise AssertionError(
                "启动横幅里没出现控制口（进程 rc=%s）\n--- stdout ---\n%s"
                % (self.proc.poll(), self.stdout()[-2000:]))
        self.ctrl_port = int(port)
        self.api = CtrlClient("127.0.0.1", self.ctrl_port, timeout=10.0)
        return self.ctrl_port

    # -- 收尾 ----------------------------------------------------------

    def wait_exit(self, timeout=30.0):
        """等进程自己退出，返回退出码；超时返回 None（调用方据此判失败）。"""
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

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
