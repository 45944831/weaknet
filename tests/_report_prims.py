# -*- coding: utf-8 -*-
"""实测报告脚本的纯原语：计时、采样统计、环回源站、时间窗速率。

从 `_report_20261028_weak.py` 外提出来的原因：这 6 个定义（约 112 行）
**不依赖任何模块状态**（不碰 ENGINE / ORIGIN / TMP），却承担了整个脚本
最容易出错的两处口径：

1. `now()` 用 `perf_counter` 而不是 `monotonic` —— 后者在 Windows 上只有
   15.6ms 分辨率，小请求会被量化成 0.0ms；
2. `_rate()` 先把统计窗夹到 timeline 实际覆盖区间 —— 短连接里握手占了 95%
   时长，不夹取会整段落在握手上、两端取到 0，产出「假 0」。

主脚本仍 `from _report_prims import ...` 回导，调用点零改动。
"""
import io
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def now():
    # 必须用 perf_counter：这台 Windows 上 time.monotonic() 只有 15.6ms 分辨率，
    # 小请求会被量化成 0.0ms，毫秒级恢复时延也测不准。
    return time.perf_counter()


def stat(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return {}
    s = sorted(vals)

    def q(p):
        if len(s) == 1:
            return s[0]
        i = (len(s) - 1) * p
        lo = int(i)
        hi = min(lo + 1, len(s) - 1)
        return s[lo] + (s[hi] - s[lo]) * (i - lo)

    return {"n": len(s), "min": round(s[0], 1), "p50": round(q(.5), 1),
            "p95": round(q(.95), 1), "max": round(s[-1], 1),
            "mean": round(sum(s) / len(s), 1)}


# ---------------------------------------------------------------- 本地源站

class _OriginHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/small":
            body = b'{"ok":true,"n":1}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/big":
            total = max(1, int(q.get("kb", "512"))) * 1024
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(total))
            self.end_headers()
            left = total
            chunk = b"x" * 65536
            try:
                while left > 0:
                    n = min(len(chunk), left)
                    self.wfile.write(chunk[:n])
                    self.wfile.flush()
                    left -= n
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        left = n
        try:
            while left > 0:
                d = self.rfile.read(min(65536, left))
                if not d:
                    break
                left -= len(d)
        except (BrokenPipeError, ConnectionResetError):
            return
        body = ('{"n":%d}' % (n - left)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Origin(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    @property
    def port(self):
        return self.server_address[1]


def _rate(tl, t_a, t_b):
    """时间窗内的速率（kbps，1 kbps = 1024 bit/s，与工具口径一致）。

    窗口先夹到「timeline 实际覆盖」的区间再算：timeline 的 t 从发起连接前
    起算，但首个采样点要等 CONNECT + TTFB 之后才写入。短连接（并发流里
    连接占了 95% 时长）若不夹取，统计窗会整段落在握手阶段，两端都取到 0，
    产出「假 0」。夹完窗宽不足 50ms 时返回 None —— 表示「这段算不出稳态」，
    与「确实没有流量」的 0.0 严格区分。
    """
    if not tl:
        return None
    t_a = max(t_a, tl[0][0])
    t_b = min(t_b, tl[-1][0])
    # 5ms 是可可靠测量的下限：环回 4MB 只要 ~10ms，若卡到 50ms 会把正常
    # 样本也判成「算不出」，反而掩盖真实数据。
    if t_b - t_a < 0.005:
        return None

    def at(t):
        lo, hi = 0, len(tl)
        while lo < hi:
            mid = (lo + hi) // 2
            if tl[mid][0] <= t:
                lo = mid + 1
            else:
                hi = mid
        return tl[lo - 1][1] if lo else 0

    return round((at(t_b) - at(t_a)) * 8.0 / 1024.0 / (t_b - t_a), 1)
