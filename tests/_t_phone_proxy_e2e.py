# -*- coding: utf-8 -*-
"""真机 ProxyServer 数据面实测（adb reverse 回连环，不依赖跨网路由）。

拓扑：
  PC ──adb forward 18888──> 手机 ProxyServer:8888 ──> 127.0.0.1:9126
  PC ──adb reverse 9126────> 手机 127.0.0.1:9126 ──(USB)──> PC HTTP 服务

VPN 路径（tun0）需要手机与 PC 三层可达，当前手机在隔离 Wi-Fi 上做不到，
故本脚本专测 ProxyServer -> Pipe 这条数据面（延迟/限速/丢包/切场景立即生效）。
"""
import os
import sys

# 仓库根：本文件在 <repo>/tests/ 下，向上两级即仓库根。
# 用相对定位而不是写死绝对路径，换机器/换目录也能直接跑。
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

import http.server
import json
import shutil
import socketserver
import socket
import subprocess
import threading
import time
import urllib.request

from _device_awake import keep_awake

EXIT_SKIP = 77
ADB = (os.environ.get("WEAKNET_ADB") or shutil.which("adb")
       or r"C:\Program Files (x86)\Android\android-sdk\platform-tools\adb.exe")
SERIAL = os.environ.get("ANDROID_SERIAL", "").strip()
CTRL = "http://127.0.0.1:18899"          # 运行时改为动态空闲端口 -> 手机 8899
PROXY = ("127.0.0.1", 18888)             # 运行时改为动态空闲端口 -> 手机 8888
SRV_PORT = 9126                          # 运行时改为动态空闲端口（adb reverse 回环到手机）
RESULTS = []


def adb_cmd(*args):
    """所有 adb 调用显式带 -s SERIAL，杜绝多设备连接时打错机器或仅靠环境变量隐式选择。"""
    prefix = [ADB] + (["-s", SERIAL] if SERIAL else [])
    return prefix + list(args)


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ("  | " + detail if detail else ""),
          flush=True)


def sh(cmd, t=30):
    p = subprocess.run(adb_cmd("shell", cmd), capture_output=True, text=True,
                       encoding="utf-8", errors="ignore", timeout=t)
    return p.stdout.strip()


def _distinct_ports(n):
    socks = []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            socks.append(s)
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


def _device_online():
    if not os.path.isfile(ADB) and not shutil.which(ADB):
        return False
    out = subprocess.run([ADB, "devices"], capture_output=True, text=True,
                         timeout=20).stdout or ""
    return any(len(l.split()) >= 2 and l.split()[0] == SERIAL and l.split()[1] == "device"
               for l in out.splitlines())


def api(path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(CTRL + path, data=body,
                                 method=("POST" if body else "GET"))
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=10) as r:
            return json.loads(r.read() or b"{}")
    except Exception as e:
        return {"error": str(e)}


def set_scene(key, enable=True):
    api("/api/preset", {"key": key})
    api("/api/run", {"enable": enable})


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        n = 0
        if "?" in self.path:
            for kv in self.path.split("?", 1)[1].split("&"):
                if kv.startswith("n="):
                    n = int(kv[2:] or 0)
        n = max(0, min(n, 64 * 1024 * 1024))
        body = b"z" * n
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class S(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def via_proxy(nbytes, timeout=180):
    """经手机代理下载 nbytes，返回 (实收字节, 耗时秒)。"""
    s = socket.create_connection(PROXY, timeout=timeout)
    try:
        req = ("GET http://127.0.0.1:%d/big?n=%d HTTP/1.1\r\n"
               "Host: 127.0.0.1:%d\r\nConnection: close\r\n\r\n"
               % (SRV_PORT, nbytes, SRV_PORT))
        s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = s.recv(1)
            if not d:
                raise OSError("proxy closed during headers")
            buf += d
        head, rest = buf.split(b"\r\n\r\n", 1)
        cl = 0
        for line in head.split(b"\r\n")[1:]:
            if line.lower().startswith(b"content-length:"):
                cl = int(line.split(b":", 1)[1])
        t0 = time.time()
        body = rest
        while len(body) < cl:
            d = s.recv(65536)
            if not d:
                break
            body += d
        return len(body), time.time() - t0
    finally:
        s.close()


def rtt_via_proxy(timeout=60):
    """一次极短请求的往返（代理自身开销 + 注入延迟）。"""
    s = socket.create_connection(PROXY, timeout=timeout)
    try:
        req = ("GET http://127.0.0.1:%d/big?n=0 HTTP/1.1\r\n"
               "Host: 127.0.0.1:%d\r\nConnection: close\r\n\r\n"
               % (SRV_PORT, SRV_PORT))
        t0 = time.time()
        s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = s.recv(1)
            if not d:
                break
            buf += d
        return (time.time() - t0) * 1000.0
    finally:
        s.close()


def via_proxy_raw(req_bytes, timeout=15):
    """把任意原始请求发进代理，返回 (是否连上, 首段响应字节, 异常)。"""
    try:
        s = socket.create_connection(PROXY, timeout=timeout)
    except Exception as e:
        return False, b"", e
    buf = b""
    try:
        s.sendall(req_bytes)
        while b"\r\n\r\n" not in buf and len(buf) < 4096:
            d = s.recv(512)
            if not d:
                break
            buf += d
        return True, buf, None
    except Exception as e:
        return True, buf, e
    finally:
        s.close()


def guard_checks():
    """P1 回归：代理不得把请求转发到本机控制口 / 共享口 / 代理自身。

    这两个端口是管理面，任何能连到 8888 的人（USB 转发、局域网监听开启时
    的整网）都应当被挡住；不加访问码，只做目标拦截。

    判定用「必须拿到 403」而不是「没有 2xx」：拦截分支固定回
    `HTTP/1.1 403 Forbidden` + Content-Length: 0（见 ProxyServer.blockedTarget
    的两处调用），而 502 是「模拟拒连 / 连接失败」，两者在场景开启时可能
    同时出现，只有 403 能证明是目标拦截而不是别的路径。
    """
    cases = [
        ("GET", "127.0.0.1:8899"), ("GET", "127.0.0.1:8900"),
        ("GET", "127.0.0.1:8888"), ("CONNECT", "127.0.0.1:8899"),
        ("CONNECT", "127.0.0.1:8900"), ("CONNECT", "127.0.0.1:8888"),
        ("CONNECT", "[::1]:8899"), ("GET", "[::1]:8899"),
    ]
    set_scene("direct")
    for meth, target in cases:
        if meth == "GET":
            raw = ("GET http://%s/api/status HTTP/1.1\r\nHost: %s\r\n"
                   "Connection: close\r\n\r\n" % (target, target)).encode()
        else:
            raw = ("CONNECT %s HTTP/1.1\r\nHost: %s\r\n\r\n"
                   % (target, target)).encode()
        ok, buf, err = via_proxy_raw(raw)
        head = buf.split(b"\r\n", 1)[0] if buf else b""
        rec("代理拒绝 %s %s" % (meth, target),
            head.startswith(b"HTTP/1.1 403") or head.startswith(b"HTTP/1.0 403"),
            "首行=%r err=%r" % (head[:60], err))


def _print_summary():
    bad = [x for x in RESULTS if not x[1]]
    print("\n===== 真机 ProxyServer 数据面：%d/%d 通过 ====="
          % (len(RESULTS) - len(bad), len(RESULTS)))
    for n, _o, d in bad:
        print("FAILED: %s | %s" % (n, d))


def _adb_quiet(*args):
    """收尾清理用：设备偶发慢/失联时单条失败不阻断其余清理。"""
    try:
        subprocess.run(adb_cmd(*args), capture_output=True, timeout=20)
    except Exception:
        pass


def main():
    global CTRL, PROXY, SRV_PORT
    if not SERIAL or not _device_online():
        print("SKIP：需 ANDROID_SERIAL 对应在线设备（状态为 device）与 adb", flush=True)
        return EXIT_SKIP
    ctrl_port, proxy_port, SRV_PORT = _distinct_ports(3)
    CTRL = "http://127.0.0.1:%d" % ctrl_port
    PROXY = ("127.0.0.1", proxy_port)
    srv = S(("127.0.0.1", SRV_PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("PC 服务 127.0.0.1:%d 就绪" % SRV_PORT, flush=True)

    subprocess.run(adb_cmd("reverse", "tcp:%d" % SRV_PORT, "tcp:%d" % SRV_PORT),
                   capture_output=True, timeout=20)
    subprocess.run(adb_cmd("forward", "tcp:%d" % proxy_port, "tcp:8888"),
                   capture_output=True, timeout=20)
    subprocess.run(adb_cmd("forward", "tcp:%d" % ctrl_port, "tcp:8899"),
                   capture_output=True, timeout=20)
    try:
        # 本脚本要跑一两分钟（含 16s 拥塞档下载、8MB 切档下载），远超本机 60s 息屏超时；
        # ColorOS 一息屏就冻结 App 进程（OplusHansManager freeze uid scene: LcdOff），
        # 8899/8888 仍 LISTEN 却不回包，整段用例会假失败。与 test_device_api 共用守屏。
        with keep_awake(ADB, SERIAL):
            try:
                return _run_checks()
            except Exception as e:
                rec("测试过程无未捕获异常", False, "%s: %s" % (type(e).__name__, e))
                _print_summary()
                return 1
    finally:
        try:
            set_scene("direct", enable=False)
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()
        _adb_quiet("forward", "--remove", "tcp:%d" % proxy_port)
        _adb_quiet("forward", "--remove", "tcp:%d" % ctrl_port)
        _adb_quiet("reverse", "--remove", "tcp:%d" % SRV_PORT)


def _run_checks():
    sh("ls /data/local/tmp", t=10)

    st = api("/api/status")
    rec("控制接口可达", "error" not in st, "vpn_active=%s listen=%s"
        % (st.get("vpn_active"), st.get("listen")))
    rec("ProxyServer 在 8888 监听", (st.get("listen") or {}).get("port") == 8888,
        json.dumps(st.get("listen"), ensure_ascii=False))

    # 回环连通性：直连档拿基线
    set_scene("direct")
    got, el = via_proxy(1024 * 1024)
    base_kbps = got * 8 / 1024 / el if el > 0 else 0
    rec("代理路径回环连通（1MB 收满）", got == 1024 * 1024,
        "%.0f kbps / %.2fs" % (base_kbps, el))
    base_rtt = rtt_via_proxy()
    print("    基线 RTT（代理自身开销）%.0f ms" % base_rtt, flush=True)

    # ---- 限速：4g 20000 kbps ----
    set_scene("4g")
    got, el = via_proxy(4 * 1024 * 1024)
    kbps = got * 8 / 1024 / el
    rec("代理路径 4g 20000kbps 限速", got == 4 * 1024 * 1024 and 0.80 * 20000 <= kbps <= 1.30 * 20000,
        "%.0f kbps（设定 20000）el=%.2fs" % (kbps, el))

    # ---- 低带宽：拥塞 512 kbps（大样本，避开桶突发）----
    set_scene("congestion")
    got, el = via_proxy(1024 * 1024)
    kbps = got * 8 / 1024 / el
    rec("代理路径 拥塞 512kbps 限速", got == 1024 * 1024 and 0.75 * 512 <= kbps <= 1.40 * 512,
        "%.0f kbps（设定 512）el=%.2fs" % (kbps, el))

    # ---- 延迟：卫星 1400ms RTT，短请求 ----
    set_scene("satellite")
    r = rtt_via_proxy()
    inj = max(0.0, r - base_rtt)
    rec("代理路径 卫星档注入延迟", inj >= 1400 * 0.7,
        "往返 %.0f ms，注入 %.0f ms（设定 1400）" % (r, inj))

    # ---- 延迟：高延迟 800ms ----
    set_scene("high_latency")
    r = rtt_via_proxy()
    inj = max(0.0, r - base_rtt)
    rec("代理路径 高延迟档注入延迟", inj >= 800 * 0.7,
        "往返 %.0f ms，注入 %.0f ms（设定 800）" % (r, inj))

    # ---- 切场景立即生效：拥塞档下载中切直连，应立即放行 ----
    set_scene("congestion")
    res = {}

    def worker():
        try:
            res["r"] = via_proxy(8 * 1024 * 1024, timeout=200)
        except Exception as e:
            res["e"] = repr(e)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(2.0)
    t0 = time.time()
    set_scene("direct")
    t.join(timeout=200)
    sw = time.time() - t0
    g2, _e2 = res.get("r", (0, 0))
    rec("代理路径 限速中切直连立即放行", g2 == 8 * 1024 * 1024 and sw < 5.0,
        "切换后 %.2fs 收完 8MB（512kbps 下需 ~125s）got=%d%s"
        % (sw, g2, (" err=%s" % res["e"]) if "e" in res else ""))

    # ---- P1 回归：代理不得转发到控制口 / 共享口 / 自身 ----
    print("\n=== 代理目标拦截（P1）===", flush=True)
    guard_checks()

    # ---- 停止限速后恢复直连 ----
    set_scene("congestion")
    api("/api/run", {"enable": False})
    got, el = via_proxy(2 * 1024 * 1024)
    rec("代理路径 停止后恢复直连", got == 2 * 1024 * 1024 and el < 3.0,
        "2MB 耗时 %.2fs" % el)

    # ---- 丢包：高丢包档 512KB 应仍能收完（停顿但不死）----
    set_scene("high_loss")
    got, el = via_proxy(512 * 1024, timeout=120)
    rec("代理路径 高丢包档传输不停死", got > 0,
        "收到 %d / 524288 B，%.2fs" % (got, el))
    api("/api/run", {"enable": False})

    st = api("/api/status")
    s = st.get("stats") or {}
    print("    引擎统计: %s" % json.dumps(s, ensure_ascii=False), flush=True)
    rec("引擎统计有流量记账", (s.get("up", 0) + s.get("down", 0)) > 0,
        "up=%s down=%s total=%s active=%s" % (s.get("up"), s.get("down"),
                                              s.get("total"), s.get("active")))

    bad = [x for x in RESULTS if not x[1]]
    _print_summary()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
