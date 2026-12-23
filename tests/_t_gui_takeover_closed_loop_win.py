# -*- coding: utf-8 -*-
"""GUI 动作入口 → 系统代理接管 → 真实请求耗时 → 代理还原 的跨层闭环（artifact 层）。

补的是现有门禁的接缝，不是重复测某一层：
  * GUI 探针（_gui_cb_sections/_sec_11.py）把 set_limit / sysproxy_owned /
    toggle_sysproxy 全换成桩，只观测「点了按钮调用了谁」，看不到数据面；
  * _t_closed_loop_live.py / _t_exit_residue_win.py 从控制口 API 起手，
    绕过了 GUI 动作入口。

本脚本不 stub 任何引擎/系统代理函数，只把 askyesno 自动答「是」，从真实
App.toggle_run() 起手，贯穿到「遵循系统代理的 HTTP 请求真的变慢」与「关闭后还原」。

判定口径（缺一不可，防止假绿）：
  0. 归因前置：客户端 getproxies() 确实指向本实例且 proxy_bypass 为假
     （否则客户端绕过代理会让后面所有断言静默失真）；
  1. 基线：不接管时请求快，且 W.G.bytes_down 不增长（未进代理）；
  2. 接管：GUI 动作后 ProxyEnable=1 且指向本实例代理端口，owned 记账成立；
  3. 数据面：耗时显著高于基线、实测带宽落在设定区间（0.45~1.6x，口径同
     _t_win_full.py 稳态判定），且 W.G.bytes_down 增长（逐连接归因）；
  4. 持续持有：隔 4s 再核对注册表/记账并再发一次请求，确认不被第三方抢回；
  5. 还原：关闭后注册表逐字段回到原始快照，观察 2s 仍保持，耗时回到基线。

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
BLOB = b"w" * (1024 * 1024)  # 纯限速 2048 kbps = 256 KiB/s → 理论约 4s
EXP_KBPS = 2048              # 无延迟无丢包的纯下行限速档，用于稳态带宽精度断言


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

        # 前置条件：只选中纯限速档（未开启时限只记 preset_key + 草稿，不碰流量），
        # 不叠加延迟/丢包，让稳态带宽能直接和设定值对照；开启仍完全由 GUI 动作入口驱动。
        prof = P.default_profile("闭环纯限速")
        prof["down_kbps"] = EXP_KBPS
        app._run(W.select_scene(prof, "custom"))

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

        # 0) 归因前置：先证明客户端真的遵循系统代理，再谈数据面
        px = urllib.request.getproxies()
        bypass = urllib.request.proxy_bypass(lan_ip)
        ck("归因前置：客户端确实遵循系统代理",
           px.get("http") == "http://" + expected_server and not bypass,
           "getproxies=%r bypass=%r" % (px, bypass))

        # 3) 数据面：耗时显著高于基线、带宽落在设定区间，且 bytes_down 增量证明穿过代理
        d1 = W.G.bytes_down
        live_dt, live_n = _request_via_system_proxy(url, timeout=60)
        live_bytes = W.G.bytes_down - d1
        kbps = live_n * 8 / 1024 / max(live_dt, 1e-6)
        ck("逐连接归因：请求穿过 WeakNet 代理", live_bytes > 0,
           "bytes_down增量=%d" % live_bytes)
        ck("数据面实测显著变慢",
           live_n == len(BLOB) and live_dt >= max(1.5, base_dt * 3),
           "基线=%.3fs 接管=%.3fs 倍数=%.1fx" % (base_dt, live_dt, live_dt / max(base_dt, 1e-6)))
        ck("稳态带宽落在设定区间（0.45~1.6x）",
           0.45 * EXP_KBPS <= kbps <= 1.6 * EXP_KBPS,
           "实测=%.0f kbps 设定=%d kbps 区间=[%.0f, %.0f]"
           % (kbps, EXP_KBPS, 0.45 * EXP_KBPS, 1.6 * EXP_KBPS))

        # 4) 持续持有：隔 4s 再核对注册表/记账，并再发一次请求确认仍被限速
        time.sleep(4)
        held = _snapshot()
        held_owned = W.sysproxy_owned() or W.sysproxy_owned_by_this_process()
        ck("接管持续 4s 不被抢回",
           held["ProxyEnable"][0] == 1
           and expected_server in str(held["ProxyServer"][0]) and held_owned,
           "ProxyEnable=%s ProxyServer=%s owned=%s"
           % (held["ProxyEnable"], held["ProxyServer"], held_owned))
        d3 = W.G.bytes_down
        held_dt, held_n = _request_via_system_proxy(url, timeout=60)
        ck("4s 后数据面仍被限速",
           held_n == len(BLOB) and held_dt >= max(1.5, base_dt * 3)
           and W.G.bytes_down - d3 > 0,
           "4s后=%.3fs bytes_down增量=%d" % (held_dt, W.G.bytes_down - d3))

        # 5) 还原：关闭限速与接管，核对注册表逐字段 + 观察 2s + 耗时回到基线
        app.toggle_run()
        W.set_sysproxy(False)
        after = _snapshot()
        ck("关闭后系统代理逐字段还原", after == orig,
           "差异=%s" % {k: (orig[k], after[k]) for k in SNAP_KEYS if orig[k] != after[k]})
        # 关闭前的在途限速连接可能还有尾流量晚几帧记账，先等它收尾；
        # 还原阶段以「耗时回基线 + 注册表逐字段还原」判定，不再卡 bytes_down == 0
        # （逐连接归因已由前面接管阶段证明，避免尾流量造成假红）。
        time.sleep(0.6)
        d2 = W.G.bytes_down
        restored_dt, restored_n = _request_via_system_proxy(url)
        ck("关闭后耗时回到基线",
           restored_n == len(BLOB) and restored_dt < max(1.5, base_dt * 3),
           "恢复=%.3fs bytes_down增量=%d" % (restored_dt, W.G.bytes_down - d2))
        time.sleep(2)
        ck("还原后 2s 保持直连", _snapshot() == orig,
           "差异=%s" % {k: (orig[k], _snapshot()[k]) for k in SNAP_KEYS if orig[k] != _snapshot()[k]})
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
