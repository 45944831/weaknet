# -*- coding: utf-8 -*-
"""L0 进程名反查层。

职责：把「连到本代理端口的连接属于哪个进程」从 Win32 TCP 连接表里反查出来，
供「按进程接管」判定使用。

依赖方向：**`wn_base`（Win32 底座与平台开关）+ `wn_state`（全局状态 G），
不 import `weaknet`。** 以前这里写 `import weaknet as W` 反向读门面，而门面又
在模块级 `from wn_proc import ...` —— 谁先被 import 都会撞上
`partially initialized module`。底座与状态各自独立成模块后这个环消失：

    wn_conf → wn_spec → wn_state → wn_proc → weaknet

底座用 `import wn_base as B` 而不是 `from wn_base import _kernel32`：非 Windows
上 `_kernel32` / `wt` / `_tcp_rows` 根本不存在，属性访问只在使用时抛
`AttributeError`（被调用点的 `except Exception` 兜住），`from ... import`
会在 import 期就炸。

门面从本模块 re-export 公开符号，外部 `W.proc_name_of_peer` 等用法不变。
"""
import asyncio
import ctypes

import wn_base as B
from wn_state import G


def _pid_exe_name(pid):
    """只查一个 PID 的 exe 名（OpenProcess + QueryFullProcessImageNameW）。

    比全量快照便宜得多（不需要遍历进程表），所以可以每次 miss 都调、不必限频。
    这正是修下面那个 bug 的关键：两个新程序前后脚发起连接时，
    第一个触发了全量快照刷新，第二个若只能等限频窗口过去才会被认出来，
    于是它就被当成「未识别」放行了 —— 用户看到的现象就是
    「明明加进了接管名单，偏偏这一次没生效」。
    """
    try:
        h = B._kernel32.OpenProcess(B._PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except Exception:
        return None
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(B._MAX_PATH)
        size = B.wt.DWORD(B._MAX_PATH)
        if B._kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return (buf.value or "").rsplit("\\", 1)[-1]
    except Exception:
        return None
    finally:
        try:
            B._kernel32.CloseHandle(h)
        except Exception:
            pass
    return None


def _lookup_proc_name(pid):
    """pid -> exe 名。缓存未命中时先单点查这个 PID，查不到再按限频刷全量快照。

    为什么必须「miss 就查」：进程快照是定时缓存的，而用户往往是
    「先开 WeakNet、再启动要测试的 App」—— 那个 App 是快照之后才出现的新 PID，
    只靠 TTL 定期刷新的话，它在接下来几秒内都会被判成「未识别」，
    表现就是名单外的程序照样被限速 / 名单内的却没被接管。
    全量快照仍需限频（B._PROC_MISS_GAP），它约 10ms，不能每条连接都做。
    """
    c = G.proc_name_cache
    now = B.time.monotonic()
    name = c["map"].get(pid)
    if name is None:
        name = _pid_exe_name(pid)        # 单点查：廉价，不限频
        if name:
            c["map"][pid] = name
            return name
    if name is None and (now - c["at"]) >= B._PROC_MISS_GAP:
        c["map"] = B._snapshot_proc_names()
        c["at"] = now
        name = c["map"].get(pid)
    elif (now - c["at"]) > B._PROC_CACHE_TTL:
        c["map"] = B._snapshot_proc_names()
        c["at"] = now
        name = c["map"].get(pid) or name
    return name


_TCP_PID_MAP_CACHE = {"at": 0.0, "map": {}}   # (local_port, remote_port) -> pid
_TCP_PID_MAP_TTL = 0.3          # 快照复用窗口：300ms 内的并发连接共享一次全表扫描


def _tcp_pid_map(force=False):
    """(local_port, remote_port) -> pid 的索引。

    为什么要缓存：每条新代理连接都要反查「是谁连上来的」，原来的做法是每次
    现扫全张 TCP 表（GetExtendedTcpTable 整表拷贝 + Python 逐行循环）——
    忙时表里有上千行，浏览器开一个 50 资源的页面就是 50 次全表扫描。
    300ms 内的连接共享一份快照；TTL 过期或强制刷新时才真扫。
    扫描结果只影响「是否接管」的判定，短暂陈旧可接受：查不到就实时刷新。
    """
    now = B.time.monotonic()
    c = _TCP_PID_MAP_CACHE
    if not force and c["map"] and (now - c["at"]) < _TCP_PID_MAP_TTL:
        return c["map"]
    rows = B._tcp_rows()
    m = {}
    for _la, lp, _ra, rp, pid in rows:
        m[(lp, rp)] = pid
    c["map"] = m
    c["at"] = now
    return m


def proc_name_of_peer(peer_port, local_port):
    """反查：连到本代理 local_port 的、来自 peer_port 的连接属于哪个进程。
    返回 exe 名（小写）；查不到或非 Windows 返回 None。

    为什么要重试：连接刚被 accept 的瞬间，Windows 的 TCP 连接表偶尔还没登记这一行，
    查不到就会把该连接当「未识别」放行（名单内的程序反而没被接管）。
    只在「表里压根找不到这行」时重试（重试强制刷新快照），找到行就立即返回，
    正常路径不增加任何延迟。

    注意：本函数是**阻塞**的（同步 sleep + GetExtendedTcpTable 全表扫描），
    调用方必须走 `_proc_name_of_peer_async()`，不要在事件循环里直接调。
    """
    if not B.IS_WIN:
        return None
    for attempt in range(B._TCP_LOOKUP_RETRIES):
        pid = _tcp_pid_map(force=(attempt > 0)).get((peer_port, local_port))
        if pid is not None:
            name = _lookup_proc_name(pid)
            return name.lower() if name else None
        if attempt + 1 < B._TCP_LOOKUP_RETRIES:
            B.time.sleep(B._TCP_LOOKUP_GAP)
    return None


async def _proc_name_of_peer_async(peer_port, local_port):
    """把「反查连接属于哪个进程」挪出事件循环。

    实测（tests/perf/test_slow_callbacks.py，阈值 50 ms）：每条新连接会触发
    最多 4 次重试，每次 15 ms 同步 sleep + 一次 GetExtendedTcpTable 全表扫描，
    合计约 94 ms —— 全部发生在事件循环里。也就是说**每来一条连接就把整个代理
    卡住 94 ms**，8 条并发就是将近 0.75 s 的事件循环停顿（这与 P8 并发档
    吞吐只有设定值 0.58 倍的现象高度相关）。

    这里整体丢进执行器线程：函数、参数、返回语义完全不变（还是同一份缓存、
    同一套重试逻辑），只是不再占住事件循环。ctypes 调用与 B.time.sleep 都会
    释放 GIL，放到线程里跑得动，也不会影响其他连接的转发。
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, proc_name_of_peer,
                                      peer_port, local_port)


def list_procs():
    """列出候选进程名（供界面勾选）：当前有 TCP 连接的进程 + 常见浏览器/应用。
    非 Windows 返回空列表（此时只能「接管全部」）。"""
    if not B.IS_WIN:
        return []
    try:
        rows = B._tcp_rows()
        pid2n = {r[4]: G.proc_name_cache["map"].get(r[4]) for r in rows}
        live = {n.lower() for n in pid2n.values() if n and n.lower() != "system"}
        live.discard("")
        common = ["chrome.exe", "msedge.exe", "firefox.exe", "wechat.exe",
                  "weixin.exe", "qq.exe", "postman.exe", "fiddler.exe",
                  "python.exe", "node.exe", "code.exe"]
        out = sorted(live | set(common))
        return out
    except Exception:
        return []


# --------------------------------------------------------------------------
# 规格单一真源
#
# 预置场景、参数上下限/默认值、场景与参数文案、组合规则全部来自
# spec/spec.json；Android 端由 tools/gen_spec.py 生成 SpecGen.java。
# 文件缺失或解析失败直接报错：静默回退到硬编码会让「唯一真源」变成两份，
# 漂移只会更隐蔽（v1.1.x 就出现过两端参数上限各写一套）。
# --------------------------------------------------------------------------
