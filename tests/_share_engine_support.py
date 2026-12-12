# -*- coding: utf-8 -*-
"""共享服务引擎侧用例共享的构造器与桩类。

从 `tests/test_integration_share_engine.py` 原样搬出，函数体未改。
"""
import asyncio
import json
import time

import weaknet as W
from support import run_async

def _inbox(kind="preset", name="场景A", **extra):
    rec = {"from": "对端", "from_id": "p1", "kind": kind, "name": name,
           "at": time.time()}
    rec.update(extra)
    return W._inbox_put(rec)

def _share_call(method, path, body=None, headers=None):
    """起一次真实共享服务，发一个请求，返回原始响应。"""
    async def go():
        srv = await asyncio.start_server(W.handle_share, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        try:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            head = "%s %s HTTP/1.1\r\nHost: 127.0.0.1\r\n" % (method, path)
            for k, v in (headers or {}).items():
                head += "%s: %s\r\n" % (k, v)
            if body is not None:
                head += "Content-Length: %d\r\n" % len(body)
            w.write(head.encode() + b"\r\n" + (body or b""))
            await w.drain()
            data = await r.read(1 << 20)
            w.close()
            return data
        finally:
            srv.close()
            await srv.wait_closed()

    return run_async(go())

class _ShareWriter:
    def __init__(self, close_raises=False):
        self.chunks = []
        self.closed = False
        self.close_raises = close_raises

    def get_extra_info(self, name, default=None):
        return default

    def write(self, b):
        self.chunks.append(bytes(b))

    async def drain(self):
        pass

    def close(self):
        self.closed = True
        if self.close_raises:
            raise OSError("close 失败")

    @property
    def data(self):
        return b"".join(self.chunks)
