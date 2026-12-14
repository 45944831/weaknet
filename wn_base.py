# -*- coding: utf-8 -*-
"""Win32 底座：平台开关、ctypes 绑定、TCP 连接表与进程快照、时钟。

**本模块零兄弟依赖**——只 import 标准库，不 import `weaknet`、不 import 任何
`wn_*`。它和 `wn_conf` 一起构成解环的两块地基：

    wn_conf.py / wn_base.py      零依赖
      ↑
    wn_spec.py（规格）/ wn_state.py（全局状态 G）
      ↑
    wn_proc.py（进程名反查）
      ↑
    weaknet.py                   门面，re-export 全部符号

**为什么打桩目标要从门面改成这里**：`setattr(W, "IS_WIN", False)` 只能改
`weaknet.__dict__`，改不到本模块的 `__dict__`；而 `wn_proc` 的裸名 `IS_WIN`
查的是**本模块**的 `__dict__`。符号搬到哪，打桩就得打到哪 —— 这是 Python
`LOAD_GLOBAL` 的语义，不是设计选择。测试侧已同步改成
`setattr(wn_base, "IS_WIN", ...)`，`tests/_engine_modules.PATCHED` 里这些符号的
归属块也改到了本模块。

**为什么用 `import wn_base as B` 而不是 `from wn_base import _kernel32`**：
`if IS_WIN:` 块在非 Windows 上不执行，`_kernel32` / `wt` / `_tcp_rows` /
`_snapshot_proc_names` / `_MAX_PATH` / `_PROCESS_QUERY_LIMITED_INFORMATION`
**在那些平台上根本不存在**。`from ... import` 会在 import 期就 ImportError，
而属性访问只在使用时抛 `AttributeError`，能被调用点的 `except Exception` 兜住
（`_pid_exe_name` 正是靠这个在非 Windows 上返回 None）。
"""
import asyncio
import os
import socket
import sys
import threading
import time
from pathlib import Path

IS_WIN = (os.name == "nt")

FROZEN = getattr(sys, "frozen", False)   # True = 以 EXE 方式运行

# 进程名缓存（pid -> exe 名，带 TTL）挂在 G 上，见 wn_state.G.proc_name_cache。
_PROC_CACHE_TTL = 5.0                        # 定期刷新间隔
_PROC_MISS_GAP = 0.25                        # 因「查不到」触发的刷新最小间隔（防抖）
_TCP_LOOKUP_RETRIES = 4                      # 连接表里查不到这行时最多重试几次
_TCP_LOOKUP_GAP = 0.015                      # 每次重试的间隔（总计最多约 45ms）

if IS_WIN:
    import ctypes
    import ctypes.wintypes as wt
    import struct

    _AF_INET = 2
    _TCP_TABLE_OWNER_PID_ALL = 5
    _ERR_INSUFFICIENT_BUFFER = 122
    _TH32CS_SNAPPROCESS = 0x2
    _MAX_PATH = 260

    _iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    # 句柄在 64 位上是 8 字节，不显式声明 restype 会被 ctypes 截成 32 位 int，
    # 高 32 位丢失后 CloseHandle/QueryFullProcessImageName 会失败（表现为「查不到进程名」）。
    _kernel32.OpenProcess.restype = wt.HANDLE
    _kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _kernel32.CloseHandle.restype = wt.BOOL
    _kernel32.CloseHandle.argtypes = [wt.HANDLE]
    # 快照句柄同样是 64 位：不声明 restype 会被截成 32 位 int，高 32 位丢了
    # 之后 Process32FirstW 直接失败，表现为「进程名一个都查不到」。
    _kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    _kernel32.Process32FirstW.restype = wt.BOOL
    _kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    _kernel32.Process32NextW.restype = wt.BOOL
    _kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.c_void_p]

    class _MIB_TCPROW_OWNER_PID(ctypes.Structure):
        _fields_ = [("dwState", wt.DWORD), ("dwLocalAddr", wt.DWORD),
                    ("dwLocalPort", wt.DWORD), ("dwRemoteAddr", wt.DWORD),
                    ("dwRemotePort", wt.DWORD), ("dwOwningPid", wt.DWORD)]

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                    ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * _MAX_PATH)]

    def _tcp_rows():
        """返回 [(local_ip, local_port, remote_ip, remote_port, pid), ...]"""
        size = wt.DWORD(0)
        # 注意：GetExtendedTcpTable 返回的是 DWORD 错误码而非 BOOL。
        # 首次传空缓冲会得到 122(ERROR_INSUFFICIENT_BUFFER) 并把所需大小写进 size，属预期行为。
        rc = _iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), True,
                                           _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
        if rc != 0 and rc != _ERR_INSUFFICIENT_BUFFER:
            return []
        buf = ctypes.create_string_buffer(size.value)
        rc = _iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), True,
                                           _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
        if rc != 0:
            return []
        n = struct.unpack_from("<I", buf, 0)[0]
        rows = (_MIB_TCPROW_OWNER_PID * n).from_buffer_copy(buf, 4)
        out = []
        for r in rows:
            # 端口在结构体里是网络字节序，必须 ntohs 转回主机序
            out.append((socket.inet_ntoa(struct.pack("<I", r.dwLocalAddr)),
                        socket.ntohs(r.dwLocalPort & 0xFFFF),
                        socket.inet_ntoa(struct.pack("<I", r.dwRemoteAddr)),
                        socket.ntohs(r.dwRemotePort & 0xFFFF),
                        r.dwOwningPid))
        return out

    def _snapshot_proc_names():
        """进程快照 {pid: exe 名}。约 10ms，因此带缓存，不要每条连接都调。"""
        snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap == -1:
            return {}
        try:
            pe = _PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(pe)
            m = {}
            ok = _kernel32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                m[pe.th32ProcessID] = pe.szExeFile
                ok = _kernel32.Process32NextW(snap, ctypes.byref(pe))
            return m
        finally:
            _kernel32.CloseHandle(snap)


# ---------------------------------------------------------------- 日志底座
#
# 2026-12-10 从 weaknet.py 下沉。为什么必须放底座：`log` 在 weaknet.py 里有 54
# 处裸名调用，几乎每个职责块都要打日志；只要它还留在门面，任何块搬出去都会为
# 此反向 `import weaknet` —— 而反向边被 tests/_t_import_order.py 的 I2 判红。
# 日志是「所有模块都向下依赖」的东西，只能在零依赖层。
#
# **打桩目标随之下沉**：`log()` 读的是本模块的 `_LOG_SINK` / `LOG_FILE` /
# `_LogSink`，所以 `setattr(W, "_LOG_SINK", ...)` 从此无效，要打到 `wn_base`
# （tests/conftest.py、test_fault_injection.py、test_report_render_log.py 已改）。
# 这与本模块顶部那段「符号搬到哪，打桩就得打到哪」是同一条规则。
#
# 函数体与 weaknet.py 原版**逐字节一致**（含 `global _LOG_SINK`），只是所在
# 模块的 `__dict__` 变了。

def _app_dir():
    """EXE 所在目录（源码运行时为脚本目录），用于放日志文件"""
    if FROZEN:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


LOG_FILE = _app_dir() / "weaknet.log"


def _warn_stderr(msg):
    """日志系统自身的失败：不能再走 log()（会递归），只打 stderr。

    完全静默是更坏的选择——历史上「日志不轮转」就是被 `except: pass`
    藏了整整一个版本，直到有人发现 weaknet.log 涨到几百 MB。
    """
    try:
        sys.stderr.write("[log] " + msg + "\n")
    except Exception:
        pass


class _LogSink:
    """缓冲日志：攒够一批再落盘（原来是每条一次 open/write/close），超限自动轮转。

    log_event 也走这里。以前连接级事件（建连 / 模拟断连 / DNS 故障）只进内存
    deque，日志文件里什么都没有 —— 事后想排查「哪条连接被掐了」只能重跑。
    轮转只保留一份 .old：排查最近一次问题足够，又不让日志无限涨。
    """
    MAX_BYTES = 4 << 20      # 超过 4MB 轮转
    BATCH = 64               # 攒够 64 条落一次盘
    FLUSH_BYTES = 256 << 10  # 或攒够 256KB 就落

    def __init__(self, path):
        # 归一成 Path：轮转要用 with_suffix()，传 str 会 AttributeError，
        # 而外层 except Exception: pass 会把它吞掉 —— 结果是日志静默不轮转。
        self.path = path if isinstance(path, Path) else Path(path)
        self.buf = []
        self.pending_bytes = 0
        self.lock = threading.Lock()

    def write(self, msg):
        # 一条日志必须是一行：msg 里带 \r\n 会把后续内容挤成新行，
        # 按行解析的排查脚本只能读到半截记录（事件类型与消息被拆开）。
        # 消息来源包含设备名、Host、URL 等外部输入，不能假设它们没有控制字符。
        msg = str(msg).replace("\r", " ").replace("\n", " ")
        line = time.strftime("%H:%M:%S ") + msg + "\n"
        with self.lock:
            self.buf.append(line)
            self.pending_bytes += len(line)
            if len(self.buf) >= self.BATCH or self.pending_bytes >= self.FLUSH_BYTES:
                self._flush_locked()

    def flush(self):
        with self.lock:
            self._flush_locked()

    def _flush_locked(self):
        if not self.buf:
            return
        try:
            try:
                if self.path.exists() and self.path.stat().st_size > self.MAX_BYTES:
                    old = self.path.with_suffix(".old")
                    if old.exists():
                        old.unlink()
                    self.path.replace(old)
            except Exception as e:
                # 轮转失败（占用/权限）不该让整批日志一起丢，也不该静默：
                # 日志无限增长的根因往往就是这里，却从来没有任何痕迹。
                _warn_stderr("日志轮转失败：%r" % (e,))
            with open(self.path, "a", encoding="utf-8") as f:
                f.writelines(self.buf)
        except Exception as e:
            # 日志本身失败不能再走 log()（会递归），但也不能完全静默：
            # 打到 stderr，--console 与调试场景才看得到。
            _warn_stderr("日志写入失败：%r" % (e,))
        self.buf = []
        self.pending_bytes = 0


_LOG_SINK = None


def log(*a):
    """立刻可见的输出（同时进缓冲日志，由 _log_flush_loop / atexit 落盘）
    注意：GUI（--windowed）模式下 sys.stdout 为 None，print 会抛异常，必须吞掉。"""
    msg = " ".join(str(x) for x in a)
    try:
        print(msg, flush=True)
    except Exception:
        pass
    global _LOG_SINK
    try:
        if _LOG_SINK is None:
            _LOG_SINK = _LogSink(LOG_FILE)
        _LOG_SINK.write(msg)
    except Exception:
        pass


def _sink_write(msg):
    """写一条到缓冲日志（懒建 sink）。

    为什么单独抽出来：`log()` 与 `log_event()` 原本各写一份「若 sink 为 None 就
    新建，然后 write」的逻辑。日志层下沉到本模块后，两份逻辑会各自持有**不同
    模块**的 `_LOG_SINK` 全局 —— 结果是同一个 weaknet.log 上挂着两个独立缓冲区，
    落盘顺序错乱、轮转互相踩。统一走这里之后，全进程只有一个 sink。
    """
    global _LOG_SINK
    if _LOG_SINK is None:
        _LOG_SINK = _LogSink(LOG_FILE)
    _LOG_SINK.write(msg)


def flush_logs():
    """把缓冲日志落盘（定时任务与 atexit 调用）；从未记过日志时是空操作"""
    global _LOG_SINK
    if _LOG_SINK is not None:
        try:
            _LOG_SINK.flush()
        except Exception:
            pass


async def _log_flush_loop():
    while True:
        await asyncio.sleep(2)
        flush_logs()
