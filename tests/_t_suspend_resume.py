# -*- coding: utf-8 -*-
"""休眠/唤醒后的恢复：半自动脚本（文件名不以 test_ 开头，pytest 不收集）。

为什么不能纯自动
----------------
真正的休眠会冻结整机，测试进程自己也停了，没有「在休眠中观察」的视角。
唯一能自动化的部分是**唤醒之后**：监听还在不在、上游连接死光后能不能恢复、
系统代理有没有被系统还原掉。所以脚本分两种模式：

    py tests/_t_suspend_resume.py            # 自动：杀掉全部上游连接，验证恢复
    py tests/_t_suspend_resume.py --real     # 真休眠：提示合盖，唤醒后回车

`--simulate` 验的是「连接全死」这一半；`--real` 额外验「监听与注册表在冻结
期间没被系统改掉」这一半 —— 后者只能在真机上做。

退出码：0 通过；1 有检查项失败；2 环境起不来。
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from support import CtrlClient  # noqa: E402

LAUNCH = '''\
import asyncio
import pathlib
import sys

root, tmp = sys.argv[1], pathlib.Path(sys.argv[2])
sys.path.insert(0, root)
import weaknet as W
import wn_preset as P
import wn_base as WB  # 日志层已下沉：log() 读的是 wn_base 的全局

P._PRESET_FILES = [tmp / "weaknet_presets.json"]
import wn_identity as ID
ID._settings_file = lambda: tmp / "weaknet_settings.json"
W.LOG_FILE = tmp / "weaknet.log"
W._LOG_SINK = None
WB.LOG_FILE = tmp / "weaknet.log"
WB._LOG_SINK = None

sys.argv = [sys.argv[0]] + sys.argv[3:]
try:
    asyncio.run(W.main())
except SystemExit:
    pass
'''


class Origin(BaseHTTPRequestHandler):
    """最小的 keep-alive 源站：每次响应后可选择主动断开（模拟唤醒后上游全死）。"""

    protocol_version = "HTTP/1.1"
    drop_after = 0          # >0 时，第 N 个请求之后关连接
    served = 0
    keep_sockets = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b"ok"
        type(self).served += 1
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        if self.drop_after and type(self).served >= self.drop_after:
            self.close_connection = True

    def handle_one_request(self):
        type(self).keep_sockets.append(self.connection)
        super().handle_one_request()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_ready(api, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if api.get("/api/status", timeout=2).status == 200:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def http_get(port, target, keep=None):
    """经代理发一个 absolute-URI 请求，返回 (状态码, 正文)。

    keep 传入已建立的连接可复用（keep-alive 场景）。
    """
    s = keep or socket.create_connection(("127.0.0.1", port), timeout=10)
    req = ("GET %s HTTP/1.1\r\nHost: %s\r\nConnection: keep-alive\r\n\r\n"
           % (target, target.split("/")[2]))
    s.sendall(req.encode())
    data = b""
    while b"\r\n\r\n" not in data:
        blk = s.recv(4096)
        if not blk:
            break
        data += blk
    head, _, rest = data.partition(b"\r\n\r\n")
    code = int(head.split(b" ")[1]) if head else 0
    clen = 0
    for line in head.split(b"\r\n")[1:]:
        if line.lower().startswith(b"content-length:"):
            clen = int(line.split(b":")[1])
    body = rest
    while len(body) < clen:
        blk = s.recv(4096)
        if not blk:
            break
        body += blk
    return code, body, s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true",
                    help="真休眠模式：提示合盖，唤醒后回车继续")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="wn_suspend_"))
    proxy, ctrl = free_port(), free_port()
    origin = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    origin_port = origin.server_address[1]

    launch = tmp / "launch.py"
    launch.write_text(LAUNCH, encoding="utf-8")
    out = open(tmp / "sub.log", "wb")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, str(launch), str(ROOT), str(tmp),
         "--proxy-port", str(proxy), "--ctrl-port", str(ctrl)],
        cwd=str(tmp), stdout=out, stderr=subprocess.STDOUT, env=env)
    api = CtrlClient("127.0.0.1", ctrl, timeout=10.0)

    results = []

    def check(name, fn):
        try:
            ok, detail = fn()
        except Exception as e:
            ok, detail = False, "%s: %s" % (type(e).__name__, e)
        results.append((name, ok, detail))
        print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                               "" if ok else "  <- " + detail))
        return ok

    try:
        if not wait_ready(api):
            print("引擎没起来，看 %s" % (tmp / "sub.log"))
            return 2
        before = api.get("/api/status").body
        target = "http://127.0.0.1:%d/x" % origin_port

        code, _body, conn = http_get(proxy, target)
        print("  预热：%d" % code)
        if code != 200:
            print("预热请求就不通，先别测唤醒")
            return 2

        if args.real:
            print("\n现在请合盖休眠（或开始菜单 → 睡眠），等 30 秒以上再唤醒，")
            print("唤醒后回到这个窗口按回车继续……")
            input()
        else:
            print("\n模拟唤醒：杀掉全部上游连接与客户端连接……")
            for s in list(Origin.keep_sockets):
                try:
                    s.close()
                except Exception:
                    pass
            try:
                conn.close()
            except Exception:
                pass

        def ctrl_accepts():
            # 真建一条 TCP：唤醒后监听 socket 若被系统关掉，这里会直接连不上
            sock = socket.create_connection(("127.0.0.1", ctrl), timeout=5)
            sock.close()
            return True, ""

        check("控制口仍在监听（可建连）", ctrl_accepts)
        check("状态接口可读", lambda: (
            api.get("/api/status").status == 200, ""))

        def new_conn_works():
            c, _b, s = http_get(proxy, target)
            s.close()
            return c == 200, "新连接得到 %d" % c

        check("新建代理连接可转发", new_conn_works)

        def keepalive_recovers():
            c1, _b, s = http_get(proxy, target)
            if c1 != 200:
                s.close()
                return False, "首请求 %d" % c1
            # 上游已被杀：同一个客户端连接上的第二个请求必须触发重连
            c2, _b2, s2 = http_get(proxy, target, keep=s)
            s2.close()
            return c2 == 200, "复用连接上的第二个请求 %d" % c2

        check("上游全死后 keep-alive 能重连", keepalive_recovers)

        after = api.get("/api/status").body
        check("监听端口没变", lambda: (
            before["listen"]["port"] == after["listen"]["port"],
            "%s -> %s" % (before["listen"]["port"], after["listen"]["port"])))
        check("系统代理归属没变", lambda: (
            before.get("sysproxy_owned") == after.get("sysproxy_owned"),
            "%s -> %s" % (before.get("sysproxy_owned"),
                          after.get("sysproxy_owned"))))
        check("引擎进程还活着", lambda: (proc.poll() is None, "已退出"))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        origin.shutdown()
        out.close()

    bad = [r for r in results if not r[1]]
    print("\n%d 项检查，%d 项失败" % (len(results), len(bad)))
    if bad:
        print("子进程日志：%s" % (tmp / "sub.log"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
