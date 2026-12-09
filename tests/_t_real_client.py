# -*- coding: utf-8 -*-
"""真实客户端穿代理：用 curl.exe / Edge 走一遍，补裸 socket 测不到的行为。

为什么需要这一层
----------------
`fetch_via_proxy` 是裸 socket 发 absolute-URI，字节级可控但**不是真实客户端**。
真实客户端会带来几类手写请求不会有的行为：

  * curl 的 HTTP/1.1 keep-alive、分块响应、gzip、100-continue；
  * Edge 在代理下对 HTTPS 走 CONNECT、对 H2 的协商、证书固定；
  * 客户端按系统代理 / 环境变量选路（ProxyOverride 绕过）。

这些恰恰是「脚本测都通过、浏览器一开就白屏」的高发区。这里用系统自带
curl.exe 穿代理跑一轮真实流量，断言字节完整、状态正确、限速确实生效。
Edge 相关项单独放在 --browser 模式（会弹窗、需要人看着，不进默认测试）。

用法：
    py tests/_t_real_client.py            # curl 真客户端，全自动
    py tests/_t_real_client.py --browser  # 额外跑 Edge headless 穿代理

文件名不以 test_ 开头：依赖系统 curl.exe，不进默认 pytest。
退出码：0 通过；1 有失败；2 环境起不来。
"""
import argparse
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

from e2e_proc import Proc, fetch_via_proxy  # noqa: E402
from support import wait_until  # noqa: E402

CURL = "curl.exe"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# 沙箱环境可能注入 http_proxy 变量；curl 的 --proxy 显式指定优先级最高，
# 但清掉更保险（见 _t_usb_proxy_e2e.py 的注释）。
CURL_ENV = {k: v for k, v in os.environ.items()
            if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}

_ok = _fail = 0


def rec(name, ok, detail=""):
    global _ok, _fail
    if ok:
        _ok += 1
    else:
        _fail += 1
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""),
          flush=True)


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


class Origin:
    """本地源站：/blob 返回定长字节支持 Range，/chunk 用分块传输。"""

    def __init__(self):
        self.body = bytes(range(256)) * 512          # 128 KiB

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(inner):
                if inner.path.startswith("/page"):
                    inner.send_response(200)
                    inner.send_header("Content-Type", "text/html; charset=utf-8")
                    inner.send_header("Content-Length", str(len(b"<h1>weaknet-ok</h1>")))
                    inner.end_headers()
                    inner.wfile.write(b"<h1>weaknet-ok</h1>")
                    return
                if inner.path.startswith("/chunk"):
                    inner.send_response(200)
                    inner.send_header("Transfer-Encoding", "chunked")
                    inner.end_headers()
                    for part in (b"chunk-a-", b"chunk-b-", b"chunk-c"):
                        inner.wfile.write(("%X\r\n" % len(part)).encode() + part + b"\r\n")
                    inner.wfile.write(b"0\r\n\r\n")
                    return
                data = self.body
                if inner.headers.get("Range"):
                    inner.send_response(206)
                    inner.send_header("Content-Range", "bytes 0-1023/%d" % len(data))
                    data = data[:1024]
                else:
                    inner.send_response(200)
                inner.send_header("Content-Length", str(len(data)))
                inner.end_headers()
                inner.wfile.write(data)

            def do_POST(inner):
                n = int(inner.headers.get("Content-Length", "0"))
                data = inner.rfile.read(n)
                inner.send_response(200)
                inner.send_header("Content-Length", str(len(data)))
                inner.end_headers()
                inner.wfile.write(data)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self.srv.server_address[1]

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


def curl(proxy_port, url, extra=(), output=None, timeout=30):
    cmd = [CURL, "-s", "-S", "--max-time", str(timeout),
           "--noproxy", "", "-x", "http://127.0.0.1:%d" % proxy_port]
    cmd += list(extra)
    if output:
        cmd += ["-o", str(output)]
    cmd.append(url)
    p = subprocess.run(cmd, capture_output=True, env=CURL_ENV, timeout=timeout + 5)
    return p


def check_curl(tmp, origin, wn):
    """curl 的常规 GET / Range / 分块 / POST 经代理都正确。"""
    url = "http://127.0.0.1:%d" % origin[0]

    out = tmp / "get.bin"
    p = curl(wn.proxy_port, url + "/blob", ["-w", "%{http_code}"], output=out)
    body = out.read_bytes() if out.exists() else b""
    ok = p.returncode == 0 and p.stdout.strip() == b"200" and body == origin[1]
    rec("curl 常规 GET 字节完整", ok,
        "rc=%d status=%s bytes=%d/%d" % (p.returncode, p.stdout.strip(), len(body), len(origin[1])))

    out2 = tmp / "range.bin"
    p = curl(wn.proxy_port, url + "/blob", ["-H", "Range: bytes=0-1023",
                                             "-w", "%{http_code}"], output=out2)
    body2 = out2.read_bytes() if out2.exists() else b""
    ok = p.returncode == 0 and p.stdout.strip() == b"206" and body2 == origin[1][:1024]
    rec("curl Range 请求经代理正确", ok,
        "status=%s bytes=%d" % (p.stdout.strip(), len(body2)))

    p = curl(wn.proxy_port, url + "/chunk", ["-w", "%{http_code}"])
    ok = p.returncode == 0 and p.stdout.endswith(b"200") and \
        b"chunk-a-chunk-b-chunk-c" in p.stdout
    rec("curl 分块响应正确重组", ok, "out=%r" % p.stdout[-80:])

    payload = b"curl-post-body" * 100
    post_in = tmp / "post.bin"
    post_out = tmp / "echo.bin"
    post_in.write_bytes(payload)
    p = curl(wn.proxy_port, url + "/echo", ["--data-binary", "@" + str(post_in),
                                             "-w", "%{http_code}"], output=post_out)
    echo = post_out.read_bytes() if post_out.exists() else b""
    ok = p.returncode == 0 and p.stdout.strip() == b"200" and echo == payload
    rec("curl POST 请求体完整转发", ok,
        "status=%s bytes=%d/%d" % (p.stdout.strip(), len(echo), len(payload)))


def check_throttle_with_curl(origin, wn):
    """限速开启后，curl（真客户端）实测耗时必须显著变长。"""
    url = "http://127.0.0.1:%d/blob" % origin[0]
    out = tmp_out = None

    def timed():
        with tempfile.NamedTemporaryFile(delete=False) as f:
            path = f.name
        t0 = time.monotonic()
        p = curl(wn.proxy_port, url, output=path, timeout=30)
        dt = time.monotonic() - t0
        n = os.path.getsize(path) if os.path.exists(path) else 0
        os.unlink(path)
        return p.returncode, dt, n

    rc0, direct, n0 = timed()
    wn.api.post("/api/profile", {"down_kbps": 256})
    wn.api.post("/api/run", {"enable": True})
    wait_until(lambda: wn.status().get("limit_on") is True, timeout=10)
    rc1, slowed, n1 = timed()
    wn.api.post("/api/run", {"enable": False})

    ok = rc0 == 0 and rc1 == 0 and n0 == n1 == len(origin[1]) and slowed > direct * 1.5
    rec("curl 真客户端限速生效", ok,
        "直连 %.2fs / 限速 %.2fs / 字节 %d" % (direct, slowed, n1))


def check_browser(origin, wn):
    """Edge headless 穿代理取一次页面（可选，会起浏览器进程）。"""
    if not os.path.isfile(EDGE):
        rec("Edge 穿代理", False, "Edge 不存在：" + EDGE)
        return
    with tempfile.TemporaryDirectory(prefix="wn_edge_") as d:
        url = "http://127.0.0.1:%d/page" % origin[0]
        # --headless=new：老 --headless 在本机某些版本下 --dump-dom 会挂住；
        # user-data-dir 用短 ASCII 路径，Edge 对中文/空格路径敏感。
        cmd = [EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check",
               "--user-data-dir=" + str(Path(d) / "profile"),
               "--proxy-server=http://127.0.0.1:%d" % wn.proxy_port,
               "--dump-dom", url]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=60, env=CURL_ENV)
            ok = p.returncode == 0 and b"weaknet-ok" in p.stdout
            rec("Edge headless 穿代理取到页面", ok,
                "rc=%d bytes=%d body=%r" % (p.returncode, len(p.stdout), p.stdout[-120:]))
        except subprocess.TimeoutExpired:
            rec("Edge headless 穿代理取到页面", False, "超时 60s")


def main():
    global _ok, _fail
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", action="store_true", help="额外跑 Edge headless")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="wn_real_client_") as d:
        tmp = Path(d)
        origin = Origin()
        op = origin.start()
        wn = Proc(tmp, proxy_port=free_port(), ctrl_port=free_port())
        try:
            wn.wait_ready()
            check_curl(tmp, (op, origin.body), wn)
            check_throttle_with_curl((op, origin.body), wn)
            if args.browser:
                check_browser((op, origin.body), wn)
        finally:
            wn.stop()
            origin.stop()

    print("\n%d 通过 / %d 失败" % (_ok, _fail), flush=True)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
