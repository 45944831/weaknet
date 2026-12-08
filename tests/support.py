# -*- coding: utf-8 -*-
"""pytest 共用小工具：事件循环、HTTP 读取、经代理的隧道、控制接口客户端。

不依赖 pytest-asyncio：夹具与用例各自用 run_async() 起一个独立事件循环，
这样「进程内引擎线程」和「单条链路的白盒用例」互不共享 loop，也就不会
出现「任务挂在别人的循环上，销毁时报警告」这类难查的串扰。
"""
import asyncio
import http.client
import json
import os
import socket
import time
from collections import namedtuple


def run_async(coro, timeout=None):
    """在新事件循环里跑完一个协程，退出前取消所有残留任务。

    `WN_TEST_TIMEOUT` 可覆盖默认 30s：变异测试里大量「改坏后死循环」的变异体
    每个都等 30s，一轮要跑一小时；收到 5s 只影响变异探测，正常测试仍用 30s。

    残留任务必须显式取消：DelayLine 的投递协程、nap 的等待者若还挂着，
    关闭循环时会留下「Task was destroyed but it is pending」噪音，
    而这些噪音恰好会盖住真正的失败信息。
    """
    if timeout is None:
        timeout = float(os.environ.get("WN_TEST_TIMEOUT", "30"))
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(asyncio.wait_for(coro, timeout))
    finally:
        try:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            asyncio.set_event_loop(None)
            loop.close()


def wait_until(pred, timeout=5.0, interval=0.05):
    """轮询直到 pred() 为真，返回它的值；超时返回最后一次的结果"""
    end = time.monotonic() + timeout
    value = pred()
    while not value and time.monotonic() < end:
        time.sleep(interval)
        value = pred()
    return value


def connect_via_proxy(proxy, host, port, timeout=20.0):
    """向代理发 CONNECT 建隧道，返回 (socket, 已读到的剩余字节)。"""
    s = socket.create_connection(proxy, timeout=timeout)
    req = "CONNECT %s:%d HTTP/1.1\r\nHost: %s:%d\r\n\r\n" % (host, port, host, port)
    s.sendall(req.encode("latin1"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        part = s.recv(4096)
        if not part:
            s.close()
            raise RuntimeError("代理在 CONNECT 阶段断开")
        buf += part
    head, _, rest = buf.partition(b"\r\n\r\n")
    if b" 200" not in head.split(b"\r\n")[0]:
        s.close()
        raise RuntimeError("CONNECT 失败：%r" % head[:120])
    return s, rest


def send_plain(sock, method, target, host, extra=(), body=b""):
    """在一条已建好的连接上发明文请求（代理的「绝对 URL」模式）。

    与 connect_via_proxy() 的区别：那条走 CONNECT 隧道，隧道里的请求由
    对端解析；这条走明文代理，只有它才会进 http_keepalive_relay —— 多请求
    复用、_send_down 的下行注入、换目标重连都在那条路径上。
    """
    lines = ["%s %s HTTP/1.1" % (method, target), "Host: %s" % host]
    lines.extend(extra)
    if body:
        lines.append("Content-Length: %d" % len(body))
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin1") + body)


class HttpReader:
    """按 Content-Length 读响应，支持同一条连接连续读多个（keep-alive）。"""

    def __init__(self, sock, pre=b""):
        self.sock = sock
        # 必须用 bytearray：原来 `self.buf += part` 是 O(n^2)，64MB 响应要
        # 复制约 32GB，实测吞吐被压到 5.8 MiB/s（换成 bytearray 是 178.3）。
        # 这会把「测试客户端的开销」误记成产品数据面的性能。
        self.buf = bytearray(pre)

    def _fill(self):
        part = self.sock.recv(65536)
        if not part:
            raise EOFError("连接已关闭（还差 %d 字节）" % len(self.buf))
        self.buf.extend(part)          # 摊销 O(1)

    def _line(self):
        while b"\r\n" not in self.buf:
            self._fill()
        line, _, rest = self.buf.partition(b"\r\n")
        self.buf = bytearray(rest)     # 只在这里复制一次，且通常只有头部大小
        return bytes(line)

    def response(self):
        first = self._line().decode("latin1")
        try:
            status = int(first.split(" ")[1])
        except Exception:
            raise RuntimeError("响应行不合法：%r" % first)
        headers = {}
        while True:
            line = self._line()
            if not line:
                break
            k, _, v = line.partition(b":")
            headers[k.strip().lower().decode("latin1")] = v.strip().decode("latin1")
        if "chunked" in (headers.get("transfer-encoding") or "").lower():
            return status, headers, self._read_chunked()
        n = int(headers.get("content-length") or 0)
        while len(self.buf) < n:
            self._fill()
        body = bytes(self.buf[:n])
        del self.buf[:n]               # 原地摘除，不重建整个缓冲
        return status, headers, body

    def _read_chunked(self):
        """按 chunked 分帧读完整正文，返回解码后的字节（去掉分帧开销）。

        必须解帧而不是原样返回：调用方要判「正文有没有丢字节」，
        把 `4\\r\\naaaa\\r\\n` 一起算进去就看不出丢没丢。
        """
        out = bytearray()
        while True:
            size = int(self._line().split(b";")[0].strip() or b"0", 16)
            if size == 0:
                while self._line():        # 吃掉 trailer，直到空行
                    pass
                return bytes(out)
            while len(self.buf) < size + 2:
                self._fill()
            out += self.buf[:size]
            del self.buf[:size + 2]        # 数据 + 结尾 CRLF


Response = namedtuple("Response", "status body headers")


class CtrlClient:
    """控制接口客户端。用 http.client 而不是 urllib：后者会读取环境里的
    http_proxy，把请求绕到别的代理上去（本机开发环境常被注入）。"""

    def __init__(self, host="127.0.0.1", port=8899, timeout=10.0):
        self.host = host
        self.port = int(port)
        self.timeout = timeout

    def request(self, method, path, body=None, timeout=None):
        conn = http.client.HTTPConnection(self.host, self.port,
                                          timeout=timeout or self.timeout)
        try:
            data = None
            headers = {}
            if body is not None:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read()
            ctype = r.getheader("Content-Type") or ""
            if "json" in ctype:
                obj = json.loads(raw.decode("utf-8")) if raw else None
            else:
                obj = raw.decode("utf-8", "replace")
            return Response(r.status, obj, dict(r.getheaders()))
        finally:
            conn.close()

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body, **kw)


# ---------------------------------------------------------------- 子进程覆盖率
#
# 默认口径只统计 pytest 本进程执行到的行。可 `main()` / GUI 建窗 / adb 这些
# 恰恰只在子进程里跑 —— 于是它们永远显示 0 覆盖，让人误以为「这块没测」。
# 这里把子进程也接进同一条数据流：父进程测覆盖率时给子进程分配一个数据文件，
# pytest-cov 收尾的 `Coverage.combine()` 会把它并进来。

SUBCOV_ENV = "WN_SUBCOV"        # 值为数据文件路径；不设就不采集，零开销


def subcov_target(tag, disable_env="WN_SUBCOV_OFF"):
    """父进程侧：分配一个子进程数据文件；没在测覆盖率时返回 None。

    文件名必须以父进程的 `data_file` 开头 —— `Coverage.combine()` 是按前缀
    glob 找并行数据文件的，换个不相干的名字（哪怕内容是对的）就永远不会被
    合并进来。
    """
    if os.environ.get(disable_env):
        return None
    try:
        import coverage
        cov = coverage.Coverage.current()
    except Exception:
        return None
    if cov is None:
        return None
    return "%s.%s" % (os.path.abspath(cov.config.data_file), tag)


def subcov_begin(root):
    """子进程侧：按 SUBCOV_ENV 启动覆盖率。任何异常都返回 None。

    覆盖率是观测手段，绝不能因为它没装好就把被测旅程弄挂。
    """
    target = os.environ.get(SUBCOV_ENV)
    if not target:
        return None
    try:
        import coverage
        cov = coverage.Coverage(source=[str(root)], branch=True,
                                omit=_subcov_omit(root), data_file=target)
        cov.start()
        return cov
    except Exception:
        return None


def subcov_end(cov):
    """子进程侧：落盘。`terminate()` 杀掉的进程走不到这里，调用方需自行定时 save。"""
    if cov is None:
        return
    try:
        cov.stop()
        cov.save()
    except Exception:
        pass


def _subcov_omit(root):
    """把 `.coveragerc` 的 omit 逐条转成绝对路径。

    子进程的 cwd 不一定是仓库根（GUI 探针在临时目录里跑），配置里的相对模式
    （`_tmp/*`、裸文件名 `gen_icon.py`）会解析到错误位置，于是 launch.py 和
    gen_icon.py 会以 0% 混进报告，看着像凭空多了两个没人测的模块。
    读同一份配置而不是抄第二份清单，免得以后跟主配置漂移。
    """
    import configparser
    cp = configparser.ConfigParser()
    cp.read(os.path.join(str(root), ".coveragerc"), encoding="utf-8")
    out = []
    for pat in cp.get("run", "omit", fallback="").splitlines():
        pat = pat.strip()
        if pat:
            out.append(pat if os.path.isabs(pat)
                       else os.path.join(str(root), pat))
    return out
