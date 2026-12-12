# -*- coding: utf-8 -*-
"""控制接口契约用例的参数表与原始 HTTP 辅助。

从 `tests/test_integration_ctrl.py` 原样搬出，函数体未改。
`CASES` 是 spec/spec.json 的镜像表：同一份脚本改个 host/port 就要能在
Windows 与 Android 上跑，所以表里只写「状态码 + 必需顶层字段」。
"""
import socket

CASES = [
    # 方法, 路径, 请求体, 期望状态, 必需顶层字段
    ("GET", "/api/status", None, 200,
     ("version", "build", "profile", "preset_key", "limit_on", "listen",
      "stats", "events", "scope", "me", "spec_hash")),
    ("GET", "/api/presets", None, 200, None),
    ("GET", "/api/params", None, 200, ("spec_hash", "items")),
    ("GET", "/api/me", None, 200,
     ("name", "id", "platform", "share", "share_ver", "pin_len")),
    ("GET", "/api/share/status", None, 200,
     ("name", "id", "share_port", "discover", "lan_ip", "inbox_count",
      "share_ver", "allow_legacy", "inbox_max", "peers", "inbox")),
    ("POST", "/api/share/status", {}, 405, ("error",)),
    ("GET", "/api/peers", None, 200, ("items", "self", "discover")),
    ("GET", "/api/inbox", None, 200, ("items",)),
    ("POST", "/api/inbox/resolve", {"id": "__nope__"}, 200, ("ok",)),
    ("POST", "/api/push", {"peer": "", "ids": []}, 400, ("error",)),
    ("GET", "/api/__nope__", None, 404, ("error",)),
    ("DELETE", "/api/status", None, 405, None),
    ("POST", "/api/vpn", {"enable": False}, 501, ("error",)),
    ("GET", "/api/float", None, 501, ("error",)),
]

def _raw_http(engine, payload, timeout=5.0):
    """直接发原始字节，绕开 http.client 的规范化（这里要测的正是畸形输入）"""
    s = socket.create_connection(("127.0.0.1", engine.ctrl_port), timeout=timeout)
    try:
        s.sendall(payload)
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
        return b"".join(chunks)
    finally:
        s.close()


def _code(raw):
    return int(raw.split(b" ", 2)[1])
