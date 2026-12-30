# -*- coding: utf-8 -*-
"""闭环触发的真实流量全链路验证（EXE + APK）。

控制口保存/回读闭环规则已由 `_t_behavior_parity.py` 覆盖；这里补的是它测不到的
一段：**组合真的在播，真实 socket 流量真的把丢包命中打上去，播放器真的提前切段**。

观测口径刻意选 `loss_hits` 而不是 `rtt_ms`：Android 代理没有明文响应头解析，
RTT 采的是上游建连耗时，实测注入延迟不会反映到这个指标；丢包命中则是两端
数据面各自在丢包分支真实记账，适合做跨端一致的闭环真值。

用法：
    ANDROID_SERIAL=<serial> py -3 tests/_t_closed_loop_live.py

退出码：0 通过；1 有失败；77 环境不满足（显式 SKIP，不算产品失败）。
"""
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _t_behavior_parity import (  # noqa: E402
    EXIT_SKIP, Side, adb_online, isolated_exe_copy, wait_ready)
from e2e_proc import fetch_via_proxy  # noqa: E402

EXE = ROOT / "WeakNet.exe"
PKG = "com.weaknet.app"
ORIGIN_PORT = 0  # 运行时由 main 动态分配空闲端口，避免多脚本/并行残留撞端口
COMBO_NAME = "闭环实流量验证"
TRIGGER = {"metric": "loss_hits", "op": ">=", "threshold": 3,
           "action": "next", "window_sec": 10, "min_samples": 3,
           "cooldown_sec": 0}
STEPS = [{"key": "high_loss", "minutes": 0, "seconds": 60},
         {"key": "direct", "minutes": 0, "seconds": 30}]

OK = FAIL = 0


def rec(name, ok, detail=""):
    global OK, FAIL
    if ok:
        OK += 1
    else:
        FAIL += 1
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""),
          flush=True)


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def distinct_ports(n):
    """同时持有 n 个监听 socket 再释放，保证拿到的 n 个端口互不相同。"""
    socks = []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            socks.append(s)
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


class Origin(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_origin(port):
    body = b"x" * (64 * 1024)

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    srv = Origin(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def start_exe(tmp):
    if not EXE.is_file():
        return None, None, 0
    ctrl, proxy = free_port(), free_port()
    ready = tmp / "ready.json"
    exe_path = isolated_exe_copy(tmp)
    argv = [str(exe_path), "--headless", "--proxy-port", str(proxy),
            "--ctrl-port", str(ctrl), "--ready-file", str(ready)]
    proc = subprocess.Popen(argv, cwd=str(tmp), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc, Side("http://127.0.0.1:%d" % ctrl), proxy


def stop_exe(proc):
    if proc is None:
        return
    # onefile 的引导进程退出后实体进程可能变成孤儿：单杀 proc.pid 会留残骸。
    # Windows 上按进程树杀，和 artifact 层的「退出无残留」口径一致。
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=20)
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def setup_android(adb, serial, ctrl_port, proxy_port, origin_port):
    for cmd in (["shell", "input", "keyevent", "KEYCODE_WAKEUP"],
                ["shell", "input", "keyevent", "82"],
                ["shell", "am", "start", "-n", PKG + "/.MainActivity"],
                ["forward", "tcp:%d" % ctrl_port, "tcp:8899"],
                ["forward", "tcp:%d" % proxy_port, "tcp:8888"],
                ["reverse", "tcp:%d" % origin_port, "tcp:%d" % origin_port]):
        subprocess.run([adb, "-s", serial] + cmd, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=20)
    side = Side("http://127.0.0.1:%d" % ctrl_port)
    return side if wait_ready(side) else None


def teardown_android(adb, serial, ctrl_port, proxy_port, origin_port):
    for cmd in (["forward", "--remove", "tcp:%d" % proxy_port],
                ["forward", "--remove", "tcp:%d" % ctrl_port],
                ["reverse", "--remove", "tcp:%d" % origin_port]):
        try:
            subprocess.run([adb, "-s", serial] + cmd, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=20)
        except Exception:
            pass


def reset(side):
    side.request("POST", "/api/run", {"enable": False})
    side.request("POST", "/api/preset", {"key": "direct"})


def count_trigger_events(status):
    return sum(1 for e in (status.get("events") or [])
               if "闭环触发" in str(e.get("msg") or "") and "loss_hits" in str(e.get("msg") or ""))


def run_side(label, side, proxy_port, origin_port):
    reset(side)
    _code, before = side.request("GET", "/api/status")
    base_triggers = count_trigger_events(before)

    code, saved = side.request("POST", "/api/combo", {
        "name": COMBO_NAME, "loop": False, "steps": STEPS, "trigger": TRIGGER})
    if code != 200 or not str((saved or {}).get("id") or ""):
        rec("%s 组合保存" % label, False, "status=%d body=%r" % (code, saved))
        return
    cid = str(saved["id"])
    rec("%s 组合保存" % label, True, "id=%s" % cid)

    try:
        side.request("POST", "/api/preset", {"key": "c:" + cid})
        side.request("POST", "/api/run", {"enable": True})
        _code, st = side.request("GET", "/api/status")
        first_profile = str(((st or {}).get("profile") or {}).get("name") or "")
        rec("%s 首段应用高丢包" % label, "高丢包" in first_profile, first_profile)

        triggered = stepped = False
        last_err = ""
        deadline = time.time() + 75
        while time.time() < deadline and not stepped:
            try:
                fetch_via_proxy(proxy_port, origin_port, "/live?n=65536", timeout=20)
            except Exception as exc:                 # 高丢包下个别连接失败属预期
                last_err = str(exc)[:120]
            try:
                _code, st = side.request("GET", "/api/status")
            except Exception as exc:
                last_err = str(exc)[:120]
                time.sleep(0.3)
                continue
            if count_trigger_events(st) > base_triggers:
                triggered = True
            name = str(((st or {}).get("profile") or {}).get("name") or "")
            if triggered and "直连" in name:
                stepped = True
            time.sleep(0.2)

        rec("%s 真实流量触发闭环" % label, triggered, last_err or "loss_hits 命中达阈值")
        rec("%s 触发后提前切到下一段" % label, stepped,
            "首段=%s；75s 内未切段算失败（正常定时切段需 60s）" % first_profile)
    finally:
        reset(side)
        side.request("POST", "/api/combo/delete", {"id": cid})


def main():
    global ORIGIN_PORT
    adb = os.environ.get("WEAKNET_ADB") or shutil.which("adb")
    serial = os.environ.get("ANDROID_SERIAL", "")
    if not adb or not serial or not adb_online(adb, serial):
        print("SKIP：需 ANDROID_SERIAL 对应在线设备与 adb（环境限制）", flush=True)
        return EXIT_SKIP
    if not EXE.is_file():
        print("SKIP：缺 WeakNet.exe（先重打包）", flush=True)
        return EXIT_SKIP

    ctrl_port, proxy_port, origin_port = distinct_ports(3)
    ORIGIN_PORT = origin_port
    origin = start_origin(origin_port)
    (ROOT / "_tmp").mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="closed_loop_live_", dir=str(ROOT / "_tmp")))
    proc = win_side = apk_side = None
    android_ready = False
    try:
        print("== EXE：真实流量闭环跳段 ==", flush=True)
        proc, win_side, proxy = start_exe(tmp)
        if win_side is None:
            print("SKIP：缺 WeakNet.exe（先重打包）", flush=True)
            return EXIT_SKIP
        if not wait_ready(win_side):
            # EXE 产物存在却起不来控制口是产品/启动失败，不能当环境 SKIP 放过
            rec("EXE 环境就绪", False, "EXE 已存在但控制口未就绪")
            return 1
        run_side("EXE", win_side, proxy, origin_port)

        print("\n== APK：真实流量闭环跳段 ==", flush=True)
        apk_side = setup_android(adb, serial, ctrl_port, proxy_port, origin_port)
        android_ready = apk_side is not None
        if android_ready:
            rec("APK 环境就绪", True, "control=http://127.0.0.1:%d" % ctrl_port)
            run_side("APK", apk_side, proxy_port, origin_port)
        else:
            print("SKIP：APK 控制口未就绪（App 未启动或被冻结，环境限制）", flush=True)
            return EXIT_SKIP
    finally:
        stop_exe(proc)
        if win_side is not None:
            try:
                reset(win_side)
            except Exception:
                pass
        if apk_side is not None:
            try:
                reset(apk_side)
            except Exception:
                pass
        teardown_android(adb, serial, ctrl_port, proxy_port, origin_port)
        origin.shutdown()
        shutil.rmtree(str(tmp), ignore_errors=True)

    print("\n===== 闭环实流量验证：%d 通过 / %d 失败 =====" % (OK, FAIL), flush=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
