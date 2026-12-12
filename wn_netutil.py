# -*- coding: utf-8 -*-
"""L0 网络工具：TCP_NODELAY、GC 调优、端口顺延与本机实例探测。

从 weaknet.py 拆出。跨模块引用用 `import wn_ports as WP` + 属性访问，
保证 setattr 打到 wn_ports 时生效。
"""
import socket
import urllib.request

import wn_ports as WP

def _tcp_nodelay(writer):
    """给被动 accept 侧的连接补 TCP_NODELAY。

    asyncio 只在 `_set_nodelay()` 里设 NODELAY，而它的条件要求
    `sock.proto == IPPROTO_TCP`：出站（open_connection）的套接字是显式创建的、
    proto=6，满足；accept 进来的套接字 proto 被推断成 0，条件不成立 ——
    本机实测 start_server 接受侧 NODELAY=0。Nagle + 延迟 ACK 的组合会让
    「小请求-小响应」的交互路径多等 40~200ms，控制接口与代理入口正是这种
    小包高频路径。放在 handler 入口统一补；对 64KB 的大块转发无副作用。
    """
    try:
        s = writer.get_extra_info("socket")
        if s is not None:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass


def _tune_gc():
    """延迟敏感长跑进程的 GC 参数：降低 gen0 回收频率，消除随机毫秒级停顿。

    gen0 阈值默认 700，代理这类对象流转密集的负载下每秒触发多次全链回收
    （Close.com 实测：阈值提到 2 万后 p95 少 80~100ms、GC CPU 3%→0.5%）。
    freeze() 把启动期常驻对象（导入的模块、配置表）钉在老年代，不再陪跑。
    不做「关 GC」那种激进方案：asyncio 流与异常链确实产生循环引用。
    """
    try:
        import gc
        gc.collect(2)
        if hasattr(gc, "freeze"):
            gc.freeze()
        gc.set_threshold(20000, 50, 100)
        return gc.get_threshold()
    except Exception:
        return None


# 日志层（log / _LogSink / LOG_FILE / _LOG_SINK / flush_logs / _log_flush_loop）
# 已下沉到 wn_base.py（零依赖底座），由文件顶部 re-export。为什么必须下沉：
# 本模块 54 处裸名 log(...) 调用，任何职责块要搬出去都会为此反向 import 门面。

def find_free_port(start, host="127.0.0.1", limit=200, exclude=()):
    """从 start 开始找到第一个可监听的端口。

    `exclude` 是「本次启动已经要用的端口」。端口顺延有可能正好落到另一个
    服务的端口上：控制口 8899 被别的软件占着、顺延到 8900，而代理恰好被
    配置成 8900 —— 两个都绑同一个端口时，后绑的那个 EADDRINUSE 直接崩，
    用户看到的是「双击没反应」。这条判据必须在选端口时就带上，绑完再发现
    已经来不及了。
    """
    skip = {int(x) for x in exclude}
    p = int(start)
    fallback = None
    for _ in range(limit):
        if p not in skip:
            if fallback is None:
                fallback = p
            if WP.can_bind(p, host):
                return p
        p += 1
    # 一个都绑不上：返回「第一个没被排除的候选」而不是 start，至少不会
    # 跟自己抢端口，失败原因也能落到真正的 bind 上（有异常可看）。
    return fallback if fallback is not None else int(start)


def is_weaknet_running(port):
    """目标端口上是否已经在跑一个 WeakNet 控制台"""
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/status", method="GET")
        # URL 由本函数写死成 127.0.0.1（B310 只认 urlopen 这个函数名，不看实参）
        # 系统代理可能指向自身，所以下面还要用直连 opener 再试一次
        urllib.request.urlopen(req, timeout=1.5)   # nosec B310
    except Exception:
        # 连不上也可能是因为本机系统代理指向了失效端口，用直连再试一次
        try:
            import urllib.request as u2
            op = u2.build_opener(u2.ProxyHandler({}))
            with op.open(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as r:
                body = r.read(200).decode("utf-8", "ignore")
                return "profile" in body or "vpn_active" in body
        except Exception:
            return False
    else:
        return True
    return False

