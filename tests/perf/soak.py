# -*- coding: utf-8 -*-
"""Windows 端浸泡测试：长时间运行下的资源泄漏检测。

为什么单独一个脚本、不进 pytest 默认收集
------------------------------------------
浸泡要跑几十分钟到几小时，放进 `pytest -q` 会让日常回归从 30 秒变成一小时。
但「跑一天才崩」的泄漏又必须有人测 —— 代理是常驻进程，泄漏比崩溃更常见。

测什么
------
每隔 N 秒采样被测进程的三项指标，最后对时间做线性回归：

  * 工作集（RSS）   —— 泄漏的直接表现；
  * 句柄数          —— 连接/日志/注册表句柄忘了关；
  * 线程数          —— 每条连接起线程、退出时没回收。

同时持续打流量并反复开关限速，让「连接建立/销毁」「会话起停」这两条
最容易漏资源的路径真正被执行到。

用法
----
    py -3 tests/perf/soak.py --preset 24h     # 全天浸泡（1440 分钟）
    py -3 tests/perf/soak.py --preset short   # 1 分钟自检（验证脚本本身）
    py -3 tests/perf/soak.py --minutes 30     # 自定义时长

`--preset` 会同时设定时长 / 采样间隔 / 每轮请求数；要单独调这些值就别用 preset。

退出码：0 正常；1 判定泄漏；2 环境不支持或启动失败。

判定阈值为什么这么定
--------------------
RSS 在 Python 里本来就会因为 GC 周期、arena 复用而阶梯式上涨，
单看「涨了多少 MB」会误报。这里看**斜率**：> 1.5 MB/min 才报警，
对应一天涨 2GB —— 那个量级已经不是 GC 噪声。
句柄 > 5/min、线程 > 1/min 同理：正常稳态应该接近 0。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import csv
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "_tmp"
# 复用端到端用例那份启动脚本：它会把存档 / 设置 / 日志指到 _tmp，
# 免得一次浸泡把开发者自己的 weaknet_settings.json 与预设改掉。
TESTS = ROOT / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
from e2e_proc import LAUNCH  # noqa: E402

# 判定阈值（斜率，每分钟）
RSS_MB_PER_MIN = 1.5
HANDLES_PER_MIN = 5.0
THREADS_PER_MIN = 1.0
# 绝对值兜底：短跑里斜率噪声大，绝对增长也要看一眼
RSS_MB_TOTAL = 80.0
HANDLES_TOTAL = 400


# ---------------------------------------------------------------- 进程指标


class _PMC(ctypes.Structure):
    """PROCESS_MEMORY_COUNTERS（psapi.h）。"""
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_char * 260),
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)


def _thread_count(pid):
    snap = _k32.CreateToolhelp32Snapshot(0x00000002, 0)
    if not snap:
        return -1
    try:
        e = _PROCESSENTRY32()
        e.dwSize = ctypes.sizeof(_PROCESSENTRY32)
        ok = _k32.Process32First(snap, ctypes.byref(e))
        while ok:
            if e.th32ProcessID == pid:
                return int(e.cntThreads)
            ok = _k32.Process32Next(snap, ctypes.byref(e))
        return -1
    finally:
        _k32.CloseHandle(snap)


def sample(pid):
    """返回 {rss_mb, handles, threads}；进程已退出返回 None。"""
    h = _k32.OpenProcess(0x0410, False, pid)   # QUERY_INFORMATION | VM_READ
    if not h:
        return None
    try:
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        if not _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            return None
        cnt = wt.DWORD()
        _k32.GetProcessHandleCount(h, ctypes.byref(cnt))
        return {
            "rss_mb": pmc.WorkingSetSize / 1048576.0,
            "handles": int(cnt.value),
            "threads": _thread_count(pid),
        }
    finally:
        _k32.CloseHandle(h)


# ---------------------------------------------------------------- 源站 / 流量


class _Origin(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b"x" * 32768
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _post(url, obj, timeout=5):
    req = urllib.request.Request(url, data=json.dumps(obj).encode(),
                                 method="POST")
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(req, timeout=timeout) as r:
        return r.read(200)


def _get_via_proxy(proxy_port, origin_port, timeout=10):
    """明文代理路径取一次 32KB，返回字节数。"""
    s = socket.create_connection(("127.0.0.1", proxy_port), timeout=timeout)
    try:
        s.sendall(("GET http://127.0.0.1:%d/x HTTP/1.1\r\n"
                   "Host: 127.0.0.1:%d\r\nConnection: close\r\n\r\n"
                   % (origin_port, origin_port)).encode("latin1"))
        total = 0
        while True:
            b = s.recv(65536)
            if not b:
                break
            total += len(b)
        return total
    finally:
        s.close()


# ---------------------------------------------------------------- 统计


def slope(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def resource_issues(k_rss, k_handle, k_thread, d_rss, d_handle, smoke=False):
    # short is an infrastructure self-check. Startup allocation over 1 minute
    # cannot establish a sustained trend; absolute runaway limits still apply.
    # Normal/24h runs retain exactly the same trend and absolute thresholds.
    bad = []
    if (not smoke and k_rss > RSS_MB_PER_MIN) or d_rss > RSS_MB_TOTAL:
        bad.append("RSS 增长过快")
    if (not smoke and k_handle > HANDLES_PER_MIN) or d_handle > HANDLES_TOTAL:
        bad.append("句柄增长过快")
    if not smoke and k_thread > THREADS_PER_MIN:
        bad.append("线程增长过快")
    return bad


def main():
    ap = argparse.ArgumentParser(description="WeakNet Windows 浸泡测试")
    ap.add_argument("--preset", choices=("short", "24h"),
                    help="预设档位：short=1 分钟自检，24h=全天浸泡")
    ap.add_argument("--minutes", type=float, default=30,
                    help="浸泡时长（分钟），默认 30")
    ap.add_argument("--interval", type=float, default=15,
                    help="采样间隔（秒），默认 15")
    ap.add_argument("--requests", type=int, default=20,
                    help="每轮流量请求数，默认 20")
    args = ap.parse_args()

    # 24h 用 60s 采样：1440 个点足够做回归，又不会生成几万行 CSV。
    # short 用 5s 采样：1 分钟拿到 12 个点，够短跑自检判定脚本是否活着。
    if args.preset == "24h":
        args.minutes, args.interval, args.requests = 1440.0, 60.0, 20
    elif args.preset == "short":
        args.minutes, args.interval, args.requests = 1.0, 5.0, 5
    if args.minutes <= 0 or args.interval <= 0 or args.requests <= 0:
        ap.error("minutes / interval / requests 必须大于 0")

    if sys.platform != "win32":
        print("浸泡脚本只支持 Windows（依赖 psapi / Toolhelp32）")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    proxy_port = _free_port()
    ctrl_port = _free_port()

    origin = ThreadingHTTPServer(("127.0.0.1", 0), _Origin)
    import threading
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    origin_port = origin.server_address[1]

    log_path = OUT_DIR / ("soak_child_%d.log" % int(time.time()))
    launch_path = OUT_DIR / "soak_launch.py"
    launch_path.write_text(LAUNCH, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    child = subprocess.Popen(
        [sys.executable, str(launch_path), str(ROOT), str(OUT_DIR),
         "--proxy-port", str(proxy_port), "--ctrl-port", str(ctrl_port),
         "--host", "127.0.0.1"],
        cwd=str(OUT_DIR), stdout=open(log_path, "wb"),
        stderr=subprocess.STDOUT, env=env,
    )
    print("被测进程 pid=%d  proxy=%d  ctrl=%d  origin=%d"
          % (child.pid, proxy_port, ctrl_port, origin_port))

    rows = []
    traffic_errors = 0
    try:
        # 等控制口就绪（最多 20 秒）
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with op.open("http://127.0.0.1:%d/api/status" % ctrl_port,
                             timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.3)
        else:
            print("控制口 20 秒内没起来，看 %s" % log_path)
            return 2

        end = time.monotonic() + args.minutes * 60
        i = 0
        t0 = time.monotonic()
        while time.monotonic() < end and child.poll() is None:
            # 一轮流量 + 开关限速：覆盖连接建立/销毁与会话起停
            try:
                _post("http://127.0.0.1:%d/api/run" % ctrl_port, {"enable": True})
                for _ in range(args.requests):
                    if _get_via_proxy(proxy_port, origin_port) < 32768:
                        raise RuntimeError("32KB 响应未收完整")
                _post("http://127.0.0.1:%d/api/run" % ctrl_port, {"enable": False})
            except Exception as e:
                traffic_errors += 1
                print("第 %d 轮流量异常：%r" % (i, e))

            time.sleep(args.interval)
            s = sample(child.pid)
            if s is None:
                print("被测进程已退出")
                break
            s["min"] = (time.monotonic() - t0) / 60.0
            rows.append(s)
            print("  t=%5.2fmin  rss=%7.2fMB  handles=%4d  threads=%3d"
                  % (s["min"], s["rss_mb"], s["handles"], s["threads"]))
            i += 1
    finally:
        try:
            child.terminate()
            child.wait(timeout=10)
        except Exception:
            try:
                child.kill()
            except Exception:
                pass
        origin.shutdown()
        origin.server_close()

    if len(rows) < 3:
        print("采样点不足（%d），无法判定；检查进程是否提前退出" % len(rows))
        return 2

    xs = [r["min"] for r in rows]
    k_rss = slope(xs, [r["rss_mb"] for r in rows])
    k_handle = slope(xs, [r["handles"] for r in rows])
    k_thread = slope(xs, [r["threads"] for r in rows])
    d_rss = rows[-1]["rss_mb"] - rows[0]["rss_mb"]
    d_handle = rows[-1]["handles"] - rows[0]["handles"]

    csv_path = OUT_DIR / ("soak_%s.csv" % time.strftime("%Y%m%d_%H%M%S"))
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["min", "rss_mb", "handles", "threads"])
        w.writeheader()
        w.writerows(rows)

    print("\n=== 结论（%d 个采样点，%.1f 分钟）===" % (len(rows), xs[-1]))
    print("  RSS    斜率 %+.3f MB/min  总变化 %+.2f MB" % (k_rss, d_rss))
    print("  句柄   斜率 %+.2f /min     总变化 %+d" % (k_handle, d_handle))
    print("  线程   斜率 %+.2f /min" % k_thread)
    print("  CSV: %s" % csv_path)

    bad = resource_issues(k_rss, k_handle, k_thread, d_rss, d_handle,
                          smoke=args.preset == "short")
    if traffic_errors:
        bad.append("流量失败 %d 轮" % traffic_errors)

    if bad:
        print("  判定：LEAK  —— " + "；".join(bad))
        return 1
    if args.preset == "short":
        print("  判定：SMOKE_OK（短跑仅验证采集与流量，不作持续泄漏结论；需延长浸泡）")
    else:
        print("  判定：OK（斜率在噪声范围内）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
