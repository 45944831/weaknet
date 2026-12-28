# -*- coding: utf-8 -*-
"""USB 接管记录「设备重连自动还原」后台轮询（T10 方案 2）。

物理拔线时手机侧端口守护随 adbd 的 cgroup 被一并结束，手机保留
`http_proxy=127.0.0.1:<端口>` 而断网（真机 D13 已实测）。方案 2 由 PC 侧
兜底：后台线程低频率轮询 `adb devices`，当账本里存在「本进程」或「已死进程」
的接管记录、且对应设备重新上线时，自动调用 `usb_phone.disconnect` 还原手机
代理并撤销自己建的反向映射。

归属铁律（与 `gui/usb._usb_collect_targets` 一致）：
  * 绝不碰 pid 属于**另一个还活着的进程**的记录——那可能是另一个 WeakNet
    窗口正在接管的手机；
  * 每次动手前重读账本复核归属，且与 `usb_phone.connect` / `disconnect`
    共用跨进程文件锁（`@serialized`），避免和用户手动连接竞态；
  * 只下发还原，绝不弹模态框；结果经回调交给 GUI 主线程落到状态行与事件环；
  * `adb devices` 失败时不清空/不更新离线集合，避免把一次 adb 抖动误判成
    「离线→重上线」而误拆正常接管。
"""
import os
import sys
import threading
import traceback

import usb_phone as UP

POLL_INTERVAL = 5.0
ERROR_INTERVAL = 15.0
DISCONNECT_TIMEOUT = 8.0


def restore_targets(records, online_serials, my_pid, alive_fn,
                    seen_offline=None, include_stale_online=True):
    """算出本轮应自动还原的 `(serial, port)` 有序去重列表（纯逻辑，可单测）。

    - 死进程 / 无 pid 的残留记录：设备在线即还原（`include_stale_online=True`），
      覆盖「上次进程崩溃/强杀、重开 WeakNet 时手机已插着」的场景；
    - 本进程 pid 的活记录：只有**此前观测到该机离线、现在重新上线**才还原，
      覆盖「接管中物理拔线 → 插回」的场景；设备一直在线时绝不乱动；
    - 其它存活进程的记录：永远跳过。
    """
    online = set(str(s) for s in (online_serials or ()))
    offline = set(str(s) for s in (seen_offline or ()))
    targets, seen = [], set()
    for serial in sorted(str(s) for s in (records or {})):
        if serial in seen or serial not in online:
            continue
        rec = (records or {}).get(serial)
        if not isinstance(rec, dict):
            continue
        pid = rec.get("pid")
        if pid and int(pid) != int(my_pid):
            try:
                if alive_fn(pid):
                    continue
            except Exception:
                # 判活异常时宁可不动，也不冒险拆别的实例
                continue
            own = False
        elif pid:
            own = True
            if serial not in offline:
                continue
        else:
            own = False
        if not own and not include_stale_online:
            continue
        seen.add(serial)
        targets.append((serial, rec.get("port")))
    return targets


class AutoRestorer:
    """后台轮询器：一个daemon线程，可随时 stop，不阻塞窗口关闭。"""

    def __init__(self, adb_fn, list_devices=None, disconnect=None, load_state=None,
                 alive_fn=None, interval=POLL_INTERVAL, on_done=None, log_fn=None,
                 enabled_fn=None, my_pid=None):
        self.adb_fn = adb_fn
        self.list_devices = list_devices or UP.list_devices
        self.disconnect = disconnect or UP.disconnect
        self.load_state = load_state or UP.load_state
        self.alive_fn = alive_fn or UP._pid_alive
        self.interval = float(interval)
        self.on_done = on_done
        self.log_fn = log_fn
        self.enabled_fn = enabled_fn
        self.my_pid = os.getpid() if my_pid is None else my_pid
        self.seen_offline = set()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="weaknet-usb-autorestore")
            self._thread.start()
            return True

    def stop(self, timeout=3.0):
        self._stop.set()
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout)
        return self._thread is None or not self._thread.is_alive()

    def _log(self, msg):
        if self.log_fn is not None:
            try:
                self.log_fn(msg)
            except Exception:
                # 日志回调本身失败不能炸掉后台轮询；但必须留痕，不许静默吞
                traceback.print_exc(file=sys.stderr)

    def _emit(self, serial, res):
        if self.on_done is not None:
            try:
                self.on_done(serial, res)
            except Exception:
                # 主线程落地回调失败同样不能让轮询停摆，但要留痕
                traceback.print_exc(file=sys.stderr)

    def _loop(self):
        wait = self.interval
        while not self._stop.is_set():
            if self._stop.wait(wait):
                break
            if self.enabled_fn is not None:
                try:
                    if not self.enabled_fn():
                        continue
                except Exception:
                    continue
            try:
                items = self.poll_once()
                wait = self.interval if items is not None else ERROR_INTERVAL
            except Exception as e:
                self._log("后台轮询异常：%s: %s" % (type(e).__name__, e))
                wait = ERROR_INTERVAL

    def poll_once(self):
        """跑一轮检测；返回本轮还原结果列表，adb 读失败时返回 None。"""
        records = (self.load_state() or {}).get("devices") or {}
        if not records:
            self.seen_offline.clear()
            return []
        adb = self.adb_fn()
        if not adb:
            self._log("后台轮询：找不到 adb.exe，暂时无法自动还原")
            return None
        try:
            res = self.list_devices(adb)
        except Exception as e:
            self._log("后台轮询：读取设备列表失败：%s" % e)
            return None
        if not isinstance(res, dict) or "devices" not in res:
            self._log("后台轮询：设备列表返回异常，未做任何自动还原")
            return None
        online = set(str(d.get("serial")) for d in (res.get("devices") or [])
                     if isinstance(d, dict) and d.get("serial"))
        # 用上一轮的离线集合判「重上线」，再刷新本轮观测；adb 失败时不更新
        targets = restore_targets(records, online, self.my_pid, self.alive_fn,
                                  self.seen_offline)
        self.seen_offline = set(str(s) for s in records if str(s) not in online)
        if not targets:
            return []

        items = []
        for serial, port in targets:
            # 动手前重读账本复核归属：用户可能刚好手动连上了这台手机
            now = (self.load_state() or {}).get("devices") or {}
            rec = now.get(serial)
            if not isinstance(rec, dict):
                continue
            pid = rec.get("pid")
            if pid and int(pid) != int(self.my_pid):
                try:
                    if self.alive_fn(pid):
                        continue
                except Exception:
                    continue
            if port is None:
                port = rec.get("port")
            try:
                out = self.disconnect(adb, serial, port, timeout=DISCONNECT_TIMEOUT)
            except Exception as e:
                out = {"ok": False, "state": "failed",
                       "msg": "%s: %s" % (type(e).__name__, e)}
            if not isinstance(out, dict):
                out = {"ok": False, "state": "failed", "msg": "adb 返回了意外结果"}
            self._log("设备 %s 重连后自动还原：%s" % (serial, out.get("msg") or out.get("state")))
            self._emit(serial, out)
            items.append((serial, out))
        return items
