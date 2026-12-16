# -*- coding: utf-8 -*-
"""双开：同一台机器上起两个 WeakNet，谁让路、谁顺延、谁都不能把对方搞坏。

用户真的会这么干：双击两次图标、开机自启残留一个、开着主界面又跑一段脚本。
三种碰撞的处理方式各不相同，而它们的失败模式都很吓人：

  * 抢同一个控制口 → 第二个必须**认出**第一个并干净退出。真出事时表现为
    「界面突然连不上，重启一次又好了」，用户根本不会想到是自己开了两个。
  * 抢同一个代理口 → 第二个必须**顺延**到空闲端口，两个都能用。真出事时
    表现为「脚本报端口占用，界面上却没有任何提示」。
  * 控制口被**别的程序**占着 → 不能误判成「已有实例」直接退出，必须顺延后
    正常启动。真出事时表现为「双击没反应，日志里写着已有一个实例在运行」，
    而那个端口上跑的其实是别的软件。

为什么必须起真进程
------------------
这三条都是 `main()` 里的分支：先 `can_bind` 试探、再问对面「你是不是 WeakNet」、
然后 `find_free_port` 顺延。进程内夹具直接调 `serve()`，整段逻辑都被跳过 ——
而那正是用户双击时唯一会走的路。

为什么第二条要断言「两个都还能转发」
----------------------------------
「第二个起来了」不等于「第一个没被搞坏」。曾经出现过第二个实例在启动时把
上一个实例的系统代理接管还原掉、或者把 8899 上的监听顶掉的情况。只验新实例
可用，会让这类互相拆台的问题一直绿着。
"""
import socket
import threading

import pytest

from e2e_proc import Proc, fetch_via_proxy

pytestmark = pytest.mark.integration

SMALL = b"weaknet-origin-small"


def _get(port, origin):
    n, _elapsed = fetch_via_proxy(port, origin.port, "/small")
    return n


# ---------------------------------------------------------------- 同端口

def test_second_instance_with_same_ports_steps_aside(tmp_path, http_origin):
    """第二个实例用**完全相同**的两个端口启动：必须认出第一个并干净退出。"""
    a = Proc(tmp_path / "a")
    try:
        a.wait_ready()
        # 留一个记号：如果第二个实例偷偷改了第一个的参数，这里会露出来
        assert a.api.post("/api/profile", {"latency_down_ms": 137}).status == 200
        assert a.status()["profile"]["latency_down_ms"] == 137

        b = Proc(tmp_path / "b", proxy_port=a.proxy_port, ctrl_port=a.ctrl_port)
        try:
            rc = b.wait_exit(timeout=40)
            assert rc is not None, (
                "第二个实例没有退出，还在跟第一个抢端口：\n%s" % b.stdout()[-2000:])
            # 必须是**正常退出**：用户双击第二次看到的是一个自己关掉的窗口，
            # 不是一个崩溃对话框
            assert rc == 0, "退出码 %s\n%s" % (rc, b.stdout()[-2000:])
            out = b.stdout()
            assert "已经有一个实例在运行" in out, out[-2000:]
            assert "不再重复启动" in out, out[-2000:]
        finally:
            b.stop()

        # 第一个实例必须毫发无损：端口、参数、数据面三样都得在
        st = a.status()
        assert st["listen"]["port"] == a.proxy_port, st["listen"]
        assert st["profile"]["latency_down_ms"] == 137, st["profile"]
        assert _get(a.proxy_port, http_origin) == len(SMALL)
        assert a.proc.poll() is None, "第一个实例被第二个带崩了"
    finally:
        a.stop()


# ---------------------------------------------------------------- 代理口冲突

def test_second_instance_shifts_proxy_port_and_both_serve(tmp_path, http_origin):
    """代理口撞了但控制口没撞：第二个顺延到空闲端口，两个都能转发。"""
    a = Proc(tmp_path / "a")
    try:
        a.wait_ready()

        b = Proc(tmp_path / "b", proxy_port=a.proxy_port)
        try:
            st = b.wait_ready()
            shifted = st["listen"]["port"]
            assert shifted != a.proxy_port, "第二个实例抢到了同一个代理口：%d" % shifted
            assert "被占用，自动改用" in b.stdout(), b.stdout()[-2000:]

            # 新端口真的在服务（顺延后写回 G.proxy_port 的那条路径）
            assert _get(shifted, http_origin) == len(SMALL)
            # 老实例也还在服务，且端口没变
            assert a.status()["listen"]["port"] == a.proxy_port
            assert _get(a.proxy_port, http_origin) == len(SMALL)
        finally:
            b.stop()
    finally:
        a.stop()


# ---------------------------------------------------------------- 控制口被外人占

def _bindable(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def test_ctrl_port_taken_by_other_app_shifts_instead_of_quitting(tmp_path,
                                                                http_origin):
    """控制口被非 WeakNet 的程序占着：要顺延启动，不能当成「已有实例」。

    判据是「那个端口上有没有 /api/status」而不是「端口能不能 bind」。
    只看 bind 的话，任何占着 8899 的软件（另一个代理、某个 IDE 的调试端口）
    都会让 WeakNet 静默退出，而日志还在说「已经有一个实例在运行」。

    这条用例同时钉住一个真崩过的组合：代理口**正好**配在「顺延的第一个
    候选」上（8899 被占 → 想改用 8900，而代理就是 8900）。老实现不看这一层，
    控制口先绑、代理口后绑，第二次 bind 抛 EADDRINUSE，进程直接退出 ——
    用户看到的是双击没反应，日志里只有一句「已自动改用 8900」。
    """
    squatter = None
    for _ in range(20):
        cand = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        cand.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        cand.bind(("127.0.0.1", 0))
        cand.listen(8)
        cand_port = cand.getsockname()[1]
        # 顺延候选必须空闲：port+1 被占（或越界）就换一个临时端口重来。
        # 不能直接 skip —— 变异测试把 skip 当成「没抓到」的幸存者，端口碰巧
        # 拥挤时会让定点变异时红时绿（2026-12-16 全量跑实测过一次）。
        if cand_port + 1 <= 65535 and _bindable(cand_port + 1):
            squatter, port, proxy = cand, cand_port, cand_port + 1
            break
        cand.close()
    if squatter is None:
        pytest.skip("连续 20 次都没找到「占用口 + 空闲相邻口」的组合，本机端口太挤")
    stop = threading.Event()

    def serve_garbage():
        """收下连接就关掉：对面不是 WeakNet，任何 HTTP 请求都拿不到响应。"""
        squatter.settimeout(0.2)
        while not stop.is_set():
            try:
                c, _ = squatter.accept()
            except OSError:
                continue
            except Exception:
                break
            try:
                c.close()
            except Exception:
                pass

    th = threading.Thread(target=serve_garbage, daemon=True)
    th.start()
    try:
        p = Proc(tmp_path, ctrl_port=port, proxy_port=proxy)
        try:
            # 顺延之后真实端口只出现在启动横幅里，命令行给的那个已经不对了
            real = p.wait_ctrl_port(timeout=40)
            assert real != port, "占位程序还在监听 %d，WeakNet 不可能绑上它" % port
            assert real != proxy, "控制口顺延落到了代理口 %d 上" % proxy
            assert "被其它程序占用，自动改用" in p.stdout(), p.stdout()[-2000:]
            assert "已经有一个实例在运行" not in p.stdout(), \
                "把别的程序误判成了自己的另一个实例"

            # wait_ctrl_port 已经把 api 客户端指到真实端口上了
            assert p.wait_ready()["listen"]["port"] == proxy, "代理口被顺延走了"
            assert _get(proxy, http_origin) == len(SMALL)
        finally:
            p.stop()
    finally:
        stop.set()
        th.join(timeout=5)
        try:
            squatter.close()
        except Exception:
            pass
