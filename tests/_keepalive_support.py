# -*- coding: utf-8 -*-
"""keep-alive 集成用例的连接辅助。

从 `tests/test_integration_keepalive.py` 原样搬出，函数体未改。
`HttpReader` 必须在整条连接上复用（自带读缓冲），这条约束写在 `_get` 的
docstring 里，是「随机少一截正文」类问题的唯一权威说明。
"""
import socket

from support import send_plain

def _open(engine, timeout=15):
    return socket.create_connection(engine.proxy, timeout=timeout)


def _host_of(origin, host=None):
    return "%s:%d" % (host or origin.host, origin.port)


def _get(sock, reader, origin, path, extra=(), host=None):
    """在同一条连接上发一个 GET，读完整条响应。

    reader 必须在整条连接上复用：它自带读缓冲，每次新建会把上一次多读到的
    字节（pipelining 或内核合并）丢掉，表现成「随机少一截正文」。
    """
    send_plain(sock, "GET", origin.url(path) if host is None
               else "http://%s:%d%s" % (host, origin.port, path),
               _host_of(origin, host), extra=extra)
    return reader.response()


def _free_port():
    """拿一个确定没人监听的端口（先绑再放），用来制造「上游连不上」。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
