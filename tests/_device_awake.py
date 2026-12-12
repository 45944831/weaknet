# -*- coding: utf-8 -*-
"""真机测试期间的屏幕常亮守卫。

背景：ColorOS 在锁屏后会冻结后台 App 的网络线程 —— 8899 还在 LISTEN 却
完全不回包，或者正在进行的下载直接 Read timed out。实测屏幕超时 60s、
设备 Asleep 时，MTU 16384 档 1 MiB 下载只有 3/6 成功。

为什么不用 `settings put system screen_off_timeout`：
    ColorOS 不给 shell WRITE_SETTINGS 权限，直接抛 SecurityException
    （com.android.shell was not granted android.permission.WRITE_SETTINGS）。
    改用后台心跳每 20s 发一次 KEYCODE_WAKEUP —— 不写任何系统设置、无残留，
    退出时停线程即可，系统超时原值完全不动。

用法（上下文管理器）：
    with keep_awake(adb, serial):
        ...  # 真机测试
"""
from contextlib import contextmanager
import subprocess
import threading

KEYCODE_WAKEUP = 224
HEARTBEAT_SEC = 20.0  # 远小于常见 60s 屏幕超时，留足冗余


def adb_run(adb, serial, *args, timeout=15):
    """adb 调用统一入口：stdin 接 DEVNULL，避免 Windows 上挂起。"""
    return subprocess.run(
        [adb, "-s", serial, *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        timeout=timeout,
    )


def _wake(adb, serial):
    try:
        adb_run(adb, serial, "shell", "input", "keyevent", str(KEYCODE_WAKEUP))
    except (subprocess.SubprocessError, OSError):
        pass


class _Heartbeat:
    """后台定时唤醒；第一次立即执行，之后按 HEARTBEAT_SEC 重复。"""

    def __init__(self, adb, serial, interval=HEARTBEAT_SEC):
        self.adb, self.serial, self.interval = adb, serial, interval
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        _wake(self.adb, self.serial)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            _wake(self.adb, self.serial)

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        _wake(self.adb, self.serial)  # 收尾再点亮一次，避免恰在锁屏瞬间退出


@contextmanager
def keep_awake(adb, serial, interval=HEARTBEAT_SEC):
    """测试期间保持屏幕常亮；不改系统设置，退出即停心跳。"""
    beat = _Heartbeat(adb, serial, interval)
    beat.start()
    try:
        yield
    finally:
        beat.close()
