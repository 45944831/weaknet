# -*- coding: utf-8 -*-
"""本地固定源站（支持 HTTP Range），给真机参数采集用。

为什么需要它
------------
`tests/_t_20261116_param.py` 的 rate / integrity 相位需要一个能稳定返回
大文件（8MB）+ Range 的源站。外网镜像（USTC/TUNA）在设备网络出口下会被
403 或跳走，导致参数采集拿不到真实字节 —— 这是环境限制，不是产品缺陷。
本工具在 PC 起一个确定性源站（字节由 seed 推导，SHA 可复现），配合
`adb reverse tcp:<port> tcp:<port>` 暴露给设备，参数采集就能用
`WN_TUN_HOST=127.0.0.1 WN_TUN_PORT=<port>` 走本地可控源，不依赖外网。

用法：
    py -3 tools/local_origin.py --port 18080
    # 另开终端：adb reverse tcp:18080 tcp:18080
    # WN_TUN_HOST=127.0.0.1 WN_TUN_PORT=18080 WN_TUN_PATH=/data.bin \
    #   py -3 tests/_t_20261116_param.py all --rounds 3
"""
import argparse
import http.server
import socketserver
import sys


SEED = 0x5A17C0DE
SIZE = 16 * 1024 * 1024


def byte_at(i):
    """确定性伪随机字节：同一 offset 永远同一值，SHA 可复现。"""
    x = (i * 2654435761 + SEED) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 1274126177) & 0xFFFFFFFF
    return (x ^ (x >> 16)) & 0xFF


class RangeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        start, end = 0, SIZE - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            part = rng[6:].split(",", 1)[0].strip()
            if "-" in part:
                a, _, b = part.partition("-")
                if a:
                    start = int(a)
                if b:
                    end = int(b)
                start = max(0, min(start, SIZE - 1))
                end = max(start, min(end, SIZE - 1))
        n = end - start + 1
        self.send_response(206 if "Range" in self.headers else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(n))
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, SIZE))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        chunk = 64 * 1024
        pos = start
        while pos <= end:
            take = min(chunk, end - pos + 1)
            buf = bytes(byte_at(i) for i in range(pos, pos + take))
            try:
                self.wfile.write(buf)
            except (BrokenPipeError, ConnectionResetError):
                return
            pos += take


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser(description="本地 Range 源站（真机参数采集用）")
    ap.add_argument("--port", type=int, default=18080)
    args = ap.parse_args()
    print("local-origin ready on 127.0.0.1:%d size=%d" % (args.port, SIZE), flush=True)
    Server(("127.0.0.1", args.port), RangeHandler).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
