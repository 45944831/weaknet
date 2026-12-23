# -*- coding: utf-8 -*-
"""GUI 动作入口 → 系统代理接管 → 真实请求耗时 → 代理还原 的跨层闭环（artifact 层）。

补的是现有门禁的接缝，不是重复测某一层：
  * GUI 探针（_gui_cb_sections/_sec_11.py）把 set_limit / sysproxy_owned /
    toggle_sysproxy 全换成桩，只观测「点了按钮调用了谁」，看不到数据面；
  * _t_closed_loop_live.py / _t_exit_residue_win.py 从控制口 API 起手，
    绕过了 GUI 动作入口。

本脚本不 stub 任何引擎/系统代理函数，只把 askyesno 自动答「是」，从真实
App.toggle_run() 起手，贯穿到「遵循系统代理的 HTTP 请求真的变慢」与「关闭后还原」。

判定口径（四道断言，缺一不可，防止假绿）：
  1. 基线：不接管时请求快，且 W.G.bytes_down 不增长（未进代理）；
  2. 接管：GUI 动作后 ProxyEnable=1 且指向本实例代理端口，owned 记账成立；
  3. 数据面：请求耗时显著高于基线，且 W.G.bytes_down 增长（逐连接归因：
     证明请求确实穿过 WeakNet 代理，而不是直连后刚好慢了）；
  4. 还原：关闭后注册表逐字段回到原始快照，耗时回到基线水平。

请求目标选本机局域网 IP 上的本地 HTTP 端点：既不经 ProxyOverride 回环绕过，
也不依赖外网；WeakNet 代理绑 127.0.0.1 时允许转发到该地址（wn_http.py）。
会临时改系统代理，故只进 artifact 层，不进 local。try/finally 保证还原。
"""
import asyncio
import http.server
import os
import socket
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import weaknet as W  # noqa: E402
import weaknet_gui as GUI  # noqa: E402
import gui.actionbar as AB  # noqa: E402
import wn_preset as P  # noqa: E402

IEP = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
SNAP_KEYS = ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL", "AutoDetect")
BLOB = b"w" * (256 * 1024)  # congestion 512 kbps ≈ 64 KiB/s → 理论约 4s


def _snapshot():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, IEP) as k:
        out = {}
        for name in SNAP_KEYS:
            try:
                out[name] = winreg.QueryValueEx(k, name)
            except OSError:
                out[name] = None
        return out


def _set_reg_enable(enable):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, IEP, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, int(bool(enable)))


PROXY_ENV = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
             "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY")


def _clean_proxy_env():
    """浏览器不看 Python 的 http_proxy 环境变量，只读系统代理；测试必须对齐这一口径。

    否则宿主环境（如沙箱）注入的 http_proxy 会抢在注册表前面，导致「已接管但请求
    没进 8888」的假绿/假红。返回原值用于 finally 还原。
    """
    saved = {k: os.environ.get(k) for k in PROXY_ENV}
    for k in PROXY_ENV:
        os.environ.pop(k, None)
    return saved


def _restore_proxy_env(saved):
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def _free_port(host="127.0.0.1"):
    s = socket.socket()
    s.bind((host, 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _BlobHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(BLOB)))
        self.end_headers()
        self.wfile.write(BLOB)

    def log_message(self, *_args):
        pass


def _start_origin():
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", 0), _BlobHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def _request_via_system_proxy(url, timeout=30):
    """遵循 Windows 系统代理，等价于浏览器/普通客户端。

    必须用 build_opener() 而不是 urlopen()：urlopen 用的是模块导入时创建的
    _opener，ProxyHandler 会在那一刻缓存 http_proxy 环境变量（沙箱注入的 1894/
    13384），之后改系统代理它根本不看 —— 会造出「接管成功但请求没进 8888」的假绿。
    """
    opener = urllib.request.build_opener()
    t0 = time.monotonic()
    with opener.open(url, timeout=timeout) as r:
        data = r.read()
    return time.monotonic() - t0, len(data)


def _wait_engine_ready(timeout=15):
    """G.proxy_port 初值就是 8888，必须等 serve() 回写 proxy_server 才算真就绪。"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if W.G.proxy_server is not None and W.G.proxy_port and W.G.ctrl_port:
            return True
        time.sleep(0.05)
    return False


def run():
    if sys.platform != "win32":
        print("SKIP 仅 Windows（需真实系统代理与 WinINet）")
        return 0
    checks = []

    def ck(name, ok, detail=""):
        checks.append((name, bool(ok)))
        print(("PASS  " if ok else "FAIL  ") + name + (" | " + detail if detail else ""))

    orig = _snapshot()
    orig_owned = W.sysproxy_owned() or W.sysproxy_owned_by_this_process()
    if orig_owned:
        print("SKIP 系统代理已被 WeakNet 接管，先关闭再跑本门禁（避免误还原他人状态）")
        return 2

    srv = None
    root = None
    app = None
    loop = None
    engine_thread = None
    asked = []

    def _auto_yes(title="", message="", **_kw):
        asked.append((str(title), str(message)))
        return True

    real_ask = AB.messagebox.askyesno
    saved_env = _clean_proxy_env()
    try:
        AB.messagebox.askyesno = _auto_yes
        proxy_port = _free_port()
        ctrl_port = _free_port()
        loop = asyncio.new_event_loop()

        def engine():
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(W.serve("127.0.0.1", proxy_port, ctrl_port))
                loop.run_forever()
            except Exception as e:
                print("  [engine] %r" % e)

        engine_thread = threading.Thread(target=engine, daemon=True)
        engine_thread.start()
        if not _wait_engine_ready():
            ck("引擎与代理端口就绪", False, "proxy=%s ctrl=%s" % (proxy_port, ctrl_port))
            return 1
        ck("引擎与代理端口就绪", True,
           "proxy=127.0.0.1:%d ctrl=%d" % (W.G.proxy_port, W.G.ctrl_port))

        srv, origin_port = _start_origin()
        lan_ip = W.detect_lan_ip()
        if not lan_ip or lan_ip == "127.0.0.1":
            ck("取得本机局域网地址", False, repr(lan_ip))
            return 1
        url = "http://%s:%d/blob" % (lan_ip, origin_port)
        ck("取得本机局域网地址", True, url)

        root = tk.Tk()
        root.withdraw()
        root.geometry("+-3200+-3200")
        app = GUI.App(root, loop, W.G.ctrl_port)

        # 前置条件：只选中 congestion 档（未开启时限只记 preset_key + 草稿，不碰流量），
        # 保证「开启限速」这一步仍然完全由 GUI 动作入口驱动。
        app._run(W.select_scene(P.build_preset_profile("congestion"), "congestion"))

        # 1) 基线：未接管时请求快，且不经 WeakNet 记账
        d0 = W.G.bytes_down
        base_dt, base_n = _request_via_system_proxy(url)
        base_bytes = W.G.bytes_down - d0
        ck("基线请求成功且不经代理", base_n == len(BLOB) and base_bytes == 0 and base_dt < 1.5,
           "耗时=%.3fs 字节=%d bytes_down增量=%d" % (base_dt, base_n, base_bytes))
        ck("基线态系统代理未指向本实例",
           _snapshot()["ProxyEnable"][0] == 0, repr(_snapshot()["ProxyEnable"]))

        # 2) GUI 动作入口：toggle_run 内部走 _maybe_prompt_takeover → toggle_sysproxy
        asked.clear()
        app.toggle_run()
        cur = _snapshot()
        owned = W.sysproxy_owned() or W.sysproxy_owned_by_this_process()
        expected_server = "127.0.0.1:%d" % W.G.proxy_port
        ck("GUI 开启限速并触发引导接管", W.G.limit_on is True and bool(asked),
           "limit_on=%s 弹窗=%r" % (W.G.limit_on, asked))
        ck("系统代理真实指向本实例",
           cur["ProxyEnable"][0] == 1 and expected_server in str(cur["ProxyServer"][0]),
           "ProxyEnable=%s ProxyServer=%s 期望含=%s owned=%s"
           % (cur["ProxyEnable"], cur["ProxyServer"], expected_server, owned))
        ck("接管记账成立", owned, "owned=%s" % owned)

        # 3) 数据面：遵循系统代理的真实请求被限速，且 bytes_down 增量证明穿过代理
        d1 = W.G.bytes_down
        live_dt, live_n = _request_via_system_proxy(url, timeout=30)
        live_bytes = W.G.bytes_down - d1
        ck("逐连接归因：请求穿过 WeakNet 代理", live_bytes > 0,
           "bytes_down增量=%d" % live_bytes)
        ck("数据面实测显著变慢",
           live_n == len(BLOB) and live_dt >= max(1.5, base_dt * 3),
           "基线=%.3fs 接管=%.3fs 倍数=%.1fx" % (base_dt, live_dt, live_dt / max(base_dt, 1e-6)))

        # 4) 还原：关闭限速与接管，核对注册表逐字段 + 耗时回到基线
        app.toggle_run()
        W.set_sysproxy(False)
        after = _snapshot()
        ck("关闭后系统代理逐字段还原", after == orig,
           "差异=%s" % {k: (orig[k], after[k]) for k in SNAP_KEYS if orig[k] != after[k]})
        d2 = W.G.bytes_down
        restored_dt, restored_n = _request_via_system_proxy(url)
        ck("关闭后耗时回到基线",
           restored_n == len(BLOB) and restored_dt < max(1.5, base_dt * 3) and W.G.bytes_down - d2 == 0,
           "恢复=%.3fs bytes_down增量=%d" % (restored_dt, W.G.bytes_down - d2))
    finally:
        try:
            W.set_sysproxy(False)
        except Exception:
            pass
        # 只有自己写坏了才用原始快照兜底，且不动第三方原有值
        if _snapshot() != orig and not (orig["ProxyEnable"][0] == 1):
            try:
                _set_reg_enable(orig["ProxyEnable"][0])
            except Exception:
                pass
        try:
            if app is not None and getattr(W.G, "limit_on", False):
                app.toggle_run()
        except Exception:
            pass
        AB.messagebox.askyesno = real_ask
        _restore_proxy_env(saved_env)
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        if loop is not None:
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if engine_thread is not None:
            engine_thread.join(timeout=3)

    failed = [n for n, ok in checks if not ok]
    print("\n%d 通过 / %d 失败" % (len(checks) - len(failed), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())
