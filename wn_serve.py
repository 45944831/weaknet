# -*- coding: utf-8 -*-
"""L5 入口：serve 启动/关闭、慢回调探针、main CLI。

从 weaknet.py 拆出。依赖全部是已下沉底座；**不 import weaknet**。
门面 re-export 保持 W.serve / W.main 旧路径，`__main__` 仍留在门面。
"""
import argparse
import asyncio
import atexit
import os
import signal
import sys

import wn_state as S
import wn_data as D
import wn_proxy as PX
import wn_loops as LO
import wn_share as SH
import wn_identity as ID
import wn_ctrl_api as API
import wn_sysproxy as SY
import wn_tun as TUN
import wn_netutil as NU
import wn_ports as WP
from wn_base import (FROZEN, _log_flush_loop, flush_logs, log)
from wn_conf import DEFAULT_CTRL_PORT, DEFAULT_PROXY_PORT
from wn_scope import log_event

G = S.G

async def serve(host, proxy_port, ctrl_port):
    """启动代理 + 控制台服务（CLI 与 GUI 共用），返回 (proxy_server, ctrl_server)"""
    G.wake = asyncio.Event()          # 供 nap() 打断挂起连接使用
    # 全局令牌桶必须在事件循环里创建（内部有 asyncio.Lock），且要先于任何连接建立
    G.bucket_up = D.Bucket(0)
    G.bucket_down = D.Bucket(0)
    ID.init_identity()                   # 「我是谁」——局域网共享要用
    # 慢回调探针放在这里而不是只在 CLI 入口：GUI、测试夹具、嵌入式调用
    # 都走 serve()，探针才真正覆盖到运行中的那条事件循环。
    _enable_slow_callback_probe()
    # GC 参数与慢回调探针同理：谁启动服务谁生效。启动期一次性调用，
    # 之后进程内的 gen0 阈值/freeze 状态固定。
    _gc_thr = NU._tune_gc()
    if _gc_thr:
        log("GC 参数：gen0 阈值 %s（默认 700）" % (_gc_thr,))
    # 上次异常退出（崩溃 / taskkill）不会走 atexit，注册表里的系统代理会
    # 一直指向已经没人监听的端口 —— 启动时先还原，别让用户带着断网去排查。
    # 必须放在 start_server 之前：端口还被别人占着时函数内部会跳过。
    SY.release_stale_sysproxy(proxy_port)
    proxy = await asyncio.start_server(PX.handle_proxy, host, proxy_port, limit=1 << 20)
    try:
        ctrl = await asyncio.start_server(API.handle_ctrl, "127.0.0.1", ctrl_port)
    except BaseException:
        proxy.close()
        await proxy.wait_closed()
        raise
    G.proxy_host = host
    # port=0 由系统分配：必须回读实际端口，否则 G.proxy_port 停在 0，
    # 后续 restart_proxy 会绑到一个随机端口，调用方却仍以为在原端口。
    G.proxy_port = (proxy_port if proxy_port
                    else proxy.sockets[0].getsockname()[1])
    G.ctrl_port = (ctrl_port if ctrl_port
                   else ctrl.sockets[0].getsockname()[1])
    G.proxy_server = proxy
    if host not in ("127.0.0.1", "localhost", "::1"):
        log_event("config", "局域网代理已开启（同网段设备可直连 %s:%d）"
                  % (host, G.proxy_port))
    asyncio.get_running_loop().create_task(LO.idle_reap_loop())   # 空闲连接回收
    asyncio.get_running_loop().create_task(_log_flush_loop())  # 缓冲日志定期落盘
    try:
        await SH.start_sharing()         # 共享端口 + 局域网发现（失败不影响弱网本身）
    except Exception as e:
        log_event("share", "环境共享启动异常：" + str(e)[:80])
    return proxy, ctrl


def _enable_slow_callback_probe():
    """诊断用：把事件循环里「堵了超过 N 毫秒」的回调打印出来（默认关闭）。

    用法：`WN_SLOW_CB_MS=50`（配合 PYTHONASYNCIODEBUG=1），_perf_profile.py
    的 --slow-cb 会自动设置。这是「切场景不即时 / 界面卡顿」最直接的证据 ——
    py-spy 只能看到 CPU 热点，看不到「谁把 200ms 的同步调用塞进了事件循环」。

    为什么不常开：asyncio 的 debug 模式要记录每个协程的来源栈，吞吐会明显下降。
    """
    raw = (os.environ.get("WN_SLOW_CB_MS") or "").strip()
    if not raw:
        return
    try:
        sec = max(1, int(raw)) / 1000.0
    except ValueError:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    # asyncio 只有在 debug 模式下才会把「慢回调」打印出来，光设阈值没有用。
    # 这里一并打开 debug（仅在显式设置 WN_SLOW_CB_MS 时，默认为关闭）。
    try:
        loop.set_debug(True)
    except Exception:
        pass
    loop.slow_callback_duration = sec
    try:
        log("[perf] 慢回调告警阈值 %.0f ms（仅诊断使用，勿用于正式运行）" % (sec * 1000))
    except Exception:
        pass


async def main():
    ap = argparse.ArgumentParser(description="WeakNet —— App 弱网测试工具")
    ap.add_argument("--host", default="127.0.0.1",
                    help="代理监听地址，手机测试用 0.0.0.0（默认 127.0.0.1）")
    ap.add_argument("--proxy-port", type=int, default=DEFAULT_PROXY_PORT,
                    help="代理端口（默认 %d）" % DEFAULT_PROXY_PORT)
    ap.add_argument("--ctrl-port", type=int, default=DEFAULT_CTRL_PORT,
                    help="控制台端口（默认 %d）" % DEFAULT_CTRL_PORT)
    ap.add_argument("--tun", action="store_true",
                    help="启动后开启整机接管（Windows TUN / WinDivert，需管理员与驱动）")
    args = ap.parse_args()

    _enable_slow_callback_probe()

    G.proxy_host = args.host
    G.proxy_port = args.proxy_port
    G.lan_ip = WP.detect_lan_ip()

    # 退出（含 Ctrl+C、被终止）时把缓冲里还没落盘的事件写下去
    atexit.register(flush_logs)

    # ---- 端口冲突处理：避免双击 EXE 时因为端口被占而直接崩溃退出 ----
    ctrl_port = args.ctrl_port
    if not WP.can_bind(ctrl_port, "127.0.0.1"):
        if NU.is_weaknet_running(ctrl_port):
            url = f"http://127.0.0.1:{ctrl_port}/"
            log(f"[WeakNet] 已经有一个实例在运行（控制接口 {url}）")
            log("[WeakNet] 本实例不再重复启动，请直接使用已有的那个界面。")
            if FROZEN:
                try:
                    input("  按回车关闭本窗口...")
                except Exception:
                    pass
            return
        # 顺延要避开代理口：控制口先绑、代理口后绑，两者撞上时后绑的那个
        # EADDRINUSE 崩掉，表现是「双击没反应」，日志里却只写了「自动改用」。
        ctrl_port = NU.find_free_port(ctrl_port, "127.0.0.1",
                                   exclude=(G.proxy_port,))
        log(f"[WeakNet] 控制台端口 {args.ctrl_port} 被其它程序占用，自动改用 {ctrl_port}")

    if not WP.can_bind(G.proxy_port, G.proxy_host):
        newp = NU.find_free_port(G.proxy_port, G.proxy_host, exclude=(ctrl_port,))
        log(f"[WeakNet] 代理端口 {G.proxy_port} 被占用，自动改用 {newp}")
        G.proxy_port = newp

    def _bye(signum, frame):
        sys.exit(0)

    for _sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
        if _sig is not None:
            try:
                signal.signal(_sig, _bye)
            except Exception:
                pass

    G.proxy_server, ctrl = await serve(G.proxy_host, G.proxy_port, ctrl_port)
    # 端口传 0 时 serve() 会从 socket 回读系统分配的实际控制口写回 G.ctrl_port；
    # 这里必须把它同步到局部变量，否则启动横幅仍显示 0，脚本按横幅连不上。
    ctrl_port = G.ctrl_port
    # 退出（含 Ctrl+C、被终止）时自动解除系统代理接管。
    # 必须等端口冲突检查与 serve() 成功之后再注册：重复启动的第二个实例在
    # 冲突检查里就 return 了，提前注册 atexit 会让它退出时替第一个实例把
    # 正在使用的接管解除（复审 02）。
    atexit.register(SY._auto_release_sysproxy)

    # 兼容按旧参数表构造 Namespace 的脚本/测试（没有 tun 字段就当未开启）
    if getattr(args, "tun", False):
        tun_res = TUN.enable()
        atexit.register(TUN.disable)
        if tun_res.get("ok"):
            log("  整机接管 :  已开启（IPv4 TCP/UDP/ICMP 按包损伤；IPv6 不在范围内）")
        else:
            log("  整机接管 :  开启失败 —— " + (tun_res.get("reason") or "未知原因"))

    url = f"http://127.0.0.1:{ctrl_port}/"
    log("=" * 58)
    log("  WeakNet 弱网模拟工具已启动")
    log(f"  控制接口 :  {url}  (HTTP API，供脚本调用；界面请用 WeakNet.exe)")
    log(f"  代理地址 :  {G.proxy_host}:{G.proxy_port}")
    log(f"  局域网 IP:  {G.lan_ip}  (手机测试请在界面里点「开启局域网访问」)")
    log("  限速状态 :  未开启 —— 启动后默认不限制任何流量，请在界面点「▶ 开启限速」")
    log("  关闭本窗口即停止工具（会自动解除系统代理接管）")
    log("=" * 58)

    async with G.proxy_server, ctrl:
        await asyncio.Event().wait()
