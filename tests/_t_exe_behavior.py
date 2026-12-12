# -*- coding: utf-8 -*-
"""产物级行为回归：验证修好的 bug 真的进了用户手里的 WeakNet.exe。

为什么需要这一层
----------------
源码测试全绿、覆盖率 92%，也不能证明发布物是对的 —— 本项目踩过两次：

  * `weaknet.main()` 的端口顺延加了 `exclude`，但产品 EXE 走的是
    `weaknet_gui.py::pick_ports()`，那里**没加**。源码测试全绿，EXE 却仍然
    在「控制口顺延撞到代理口」时 EADDRINUSE，用户看到「双击没反应」。
  * 静态比对（`_t_exe_fresh.py`）只比 `weaknet` 模块，比不到 GUI 入口的
    行为差异。

所以这里直接跑 EXE，用 `--headless --ready-file` 拿确定性结果（windowed
打包没有 stdout，文件通道才可靠），断言三处修复在**产物**里生效。EXE 先复制
到临时目录再跑：FROZEN 模式下日志/存档/系统代理记账都落在 EXE 同目录，
直接跑仓库里的那份会改掉开发者自己的配置。

不进默认 pytest：依赖 `WeakNet.exe` 产物，CI 检出里通常没有。独立入口运行：
    python tests/_t_exe_behavior.py            # 用仓库根的 WeakNet.exe
    python tests/_t_exe_behavior.py <exe路径>   # 指定产物
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

R = []
_ok = 0
_fail = 0


def rec(name, ok, detail=""):
    global _ok, _fail
    if ok:
        _ok += 1
    else:
        _fail += 1
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""),
          flush=True)
    R.append((name, ok, detail))


def free_port(host="127.0.0.1"):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, 0))
        return s.getsockname()[1]
    finally:
        s.close()


def can_connect(port, host="127.0.0.1", timeout=0.3):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return False
    s.close()
    return True


def wait_ready_file(path, timeout=50.0):
    """轮询 ready 文件，返回解析后的 dict；超时返回 None。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
        time.sleep(0.3)
    return None


def raw_http(port, payload, timeout=3.0, host="127.0.0.1"):
    """裸 socket 发一个请求，返回 (状态行, 耗时秒)；拿不到响应返回 ('', dt)。"""
    t0 = time.monotonic()
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return "", time.monotonic() - t0
    try:
        s.sendall(payload)
        s.settimeout(timeout)
        head = b""
        while b"\r\n" not in head and len(head) < 8192:
            d = s.recv(4096)
            if not d:
                break
            head += d
        return head.split(b"\r\n", 1)[0].decode("latin1"), time.monotonic() - t0
    except OSError:
        return "", time.monotonic() - t0
    finally:
        s.close()


def kill_tree(proc):
    """onefile 是引导进程 + 应用进程两级，只 terminate 外层会留下内层占端口。"""
    if proc.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def launch(exe, tmp, ctrl_port, proxy_port, ready_name="ready.json"):
    ready = tmp / ready_name
    if ready.exists():
        ready.unlink()
    argv = [str(exe), "--headless",
            "--proxy-port", str(proxy_port),
            "--ctrl-port", str(ctrl_port),
            "--ready-file", str(ready)]
    # GUI 子系统进程没有 stdout；DEVNULL 避免它继承父进程的管道句柄。
    proc = subprocess.Popen(argv, cwd=str(tmp), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc, ready


def find_exe():
    if len(sys.argv) > 1:
        return Path(sys.argv[1]).resolve()
    return ROOT / "WeakNet.exe"


def check_fast_400(exe, tmp):
    """修复 1：无主机绝对 URI 必须在代理入口立刻 400，不能拖到超时变 502。"""
    proxy = free_port()
    ctrl = free_port()
    proc, ready = launch(exe, tmp, ctrl, proxy, "ready400.json")
    try:
        info = wait_ready_file(ready)
        if not info or info.get("status") != "ready":
            rec("产物-空主机绝对URI快速400", False, "EXE 未就绪: %r" % info)
            return
        status, dt = raw_http(proxy,
                              b"GET http://: HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        ok = status.startswith("HTTP/1.1 400") and dt < 2.0
        rec("产物-空主机绝对URI快速400", ok,
            "status=%r dt=%.3fs" % (status, dt))
    finally:
        kill_tree(proc)


def check_port_collision(exe, tmp):
    """修复 2：控制口顺延撞代理口时不再 EADDRINUSE。

    占住控制口 P，令代理口 = P+1。旧 GUI 的 pick_ports 把控制口顺延到 P+1
    （正好是代理口），两个服务绑同一端口 → 后绑的崩，ready 文件永不 ready。
    修复后控制口应跳到 P+2，两个端口都能服务。
    """
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    p = holder.getsockname()[1]
    proxy = p + 1
    # 确认代理口本身空闲
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", proxy))
    except OSError:
        rec("产物-控制口顺延不撞代理口", False, "测试前置失败：代理口也被占")
        holder.close()
        s.close()
        return
    s.close()

    proc, ready = launch(exe, tmp, p, proxy, "readycollide.json")
    try:
        info = wait_ready_file(ready)
        if not info or info.get("status") != "ready":
            rec("产物-控制口顺延不撞代理口", False, "EXE 未就绪（旧 bug 会在此 EADDRINUSE）: %r" % info)
            return
        real_ctrl = int(info.get("ctrl_port", -1))
        real_proxy = int(info.get("proxy_port", -2))
        distinct = real_ctrl != real_proxy
        ctrl_ok = can_connect(real_ctrl)
        proxy_ok = can_connect(real_proxy)
        rec("产物-控制口顺延不撞代理口",
            distinct and ctrl_ok and proxy_ok,
            "请求(ctrl=%d,proxy=%d) 实际(ctrl=%d,proxy=%d) ctrl可连=%s proxy可连=%s"
            % (p, proxy, real_ctrl, real_proxy, ctrl_ok, proxy_ok))
    finally:
        kill_tree(proc)
        holder.close()


def check_zero_ports(exe, tmp):
    """产物级：--proxy-port 0 --ctrl-port 0 时 ready 文件必须报回读后的真端口。

    GUI 入口与 CLI 入口是两条独立启动路径：源码 CLI 回读了 G.ctrl_port，
    GUI 的 main() 还留着局部变量 0，ready 文件就会把 0 报给宿主进程，
    宿主按 0 去连必然失败。这里直接跑 EXE 验证用户手里的那条路径。
    """
    proc, ready = launch(exe, tmp, 0, 0, "readyzero.json")
    try:
        info = wait_ready_file(ready)
        if not info or info.get("status") != "ready":
            rec("产物-零端口回读真端口", False, "EXE 未就绪: %r" % info)
            return
        try:
            proxy = int(info.get("proxy_port", -1))
            ctrl = int(info.get("ctrl_port", -1))
        except (TypeError, ValueError):
            proxy = ctrl = -1
        ok = (proxy > 0 and ctrl > 0 and proxy != ctrl
              and can_connect(proxy) and can_connect(ctrl))
        rec("产物-零端口回读真端口", ok,
            "ready=%r proxy可连=%s ctrl可连=%s"
            % (info, can_connect(proxy), can_connect(ctrl)))
    finally:
        kill_tree(proc)


def check_double_start(exe, tmp):
    """修复 3：双开同端口时第二个让路（报 ALREADY），不抢端口、不破坏第一个。"""
    ctrl = free_port()
    proxy = free_port()
    proc1, ready1 = launch(exe, tmp, ctrl, proxy, "ready1.json")
    proc2 = None
    try:
        info1 = wait_ready_file(ready1)
        if not info1 or info1.get("status") != "ready":
            rec("产物-双开第二个让路", False, "第一个实例未就绪: %r" % info1)
            return
        proc2, ready2 = launch(exe, tmp, ctrl, proxy, "ready2.json")
        info2 = wait_ready_file(ready2)
        yielded = bool(info2) and info2.get("status") == "already"
        first_alive = can_connect(ctrl)
        rec("产物-双开第二个让路", yielded and first_alive,
            "第二个=%r 第一个仍可连=%s" % (info2, first_alive))
    finally:
        if proc2 is not None:
            kill_tree(proc2)
        kill_tree(proc1)


def main():
    exe = find_exe()
    if not exe.is_file():
        print("FAIL  产物不存在：%s（先执行 docs/build.md 打包）" % exe, flush=True)
        return 1
    print("产物：%s（%d 字节）" % (exe, exe.stat().st_size), flush=True)

    # 复制产物到临时目录：FROZEN 下所有状态文件都落在 EXE 同目录，
    # 直接跑仓库那份会改掉开发者的 weaknet_settings.json / 系统代理记账。
    with tempfile.TemporaryDirectory(prefix="wn_exe_behavior_") as d:
        tmp = Path(d)
        isolated = tmp / exe.name
        shutil.copy2(exe, isolated)
        check_fast_400(isolated, tmp)
        check_port_collision(isolated, tmp)
        check_zero_ports(isolated, tmp)
        check_double_start(isolated, tmp)

    print("\n%d 通过 / %d 失败" % (_ok, _fail), flush=True)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
