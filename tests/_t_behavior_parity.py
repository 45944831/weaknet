# -*- coding: utf-8 -*-
"""跨端行为语义对拍（真实 EXE 包体 ↔ 真实 APK 包体）。

为什么需要这一层
----------------
`_t_api_parity.py` 对的是「契约」：路径、状态码、顶层字段是否存在。
`_t_spec_parity.py` 对的是「数据」：spec.json → SpecGen.java → 运行时常量。
两者都对不出**行为语义漂移**——同一个输入，两端状态码都 200、字段都在，
但 `limit_on` / `applied` / 参数夹取结果不同。v1.1.29 复审的 06/07/08
（组合直连段截断会话、Android 手动切直连仍统计、重新开始沿用上次限速）
就是这类：契约与规格层面全绿，只有把同一组输入喂给两端比对行为才会暴露。

本脚本用**真实包体**而非源码替身：
  * Windows 端：启动打包好的 WeakNet.exe --headless，走真实控制口；
  * Android 端：adb forward 到已安装 APK 的控制口，走真机运行时。
两端都执行同一组动作序列，逐项比对可比的语义字段。

可比字段的边界（故意不比这些）
------------------------------
  * version / build：两端版本真值本就应一致，单独由 _t_version.py 校验，
    这里只做「非空且为字符串/整数」的形态检查，不重复比对数值；
  * profile 的完整参数字典：键集合两端一致（spec 保证），但浮点精度与
    默认值表达可能不同，这里比的是「关键键的归一化判定」而非逐字节；
  * events / captured_at / snapshot_id：时序数据，天然不同。

前置
----
  adb devices 里有一台设备，且 com.weaknet.app 已安装并启动过；
  仓库根有重打过的 WeakNet.exe。脚本会自行 adb forward / 唤醒 / 清理。

退出码：0 全过；1 有语义不一致；77 环境起不来（显式 SKIP，不算产品失败）。
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

R = []
EXE = ROOT / "WeakNet.exe"
EXIT_SKIP = 77
APK_PKG = "com.weaknet.app"


def rec(name, ok, detail=""):
    R.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""),
          flush=True)


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


class Side:
    """一端的控制口客户端：统一的 request(method, path, body) -> (status, dict)."""

    def __init__(self, base):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, path, body=None, timeout=8):
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"} if data else {})
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                code = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            code = e.code
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"_raw": raw[:200].decode("utf-8", "replace")}
        return code, payload


def wait_ready(side, tries=30):
    for _ in range(tries):
        try:
            code, data = side.request("GET", "/api/status", timeout=3)
            if code == 200 and data.get("version"):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def isolated_exe_copy(tmp):
    """把 EXE 复制到临时目录再启动：打包后 _app_dir() 取 sys.executable 所在目录，
    无视 cwd，直接跑仓库根的 EXE 会把测试组合/草稿写进仓库根 weaknet_presets.json。
    必须是真实复制而非符号链接（_app_dir 会 resolve 链接回仓库根）。"""
    dst = Path(tmp) / "WeakNet.exe"
    shutil.copy2(str(EXE), str(dst))
    return dst


def start_exe(tmp):
    if not EXE.is_file():
        return None, None, "缺 WeakNet.exe（先重打包）"
    ctrl, proxy = free_port(), free_port()
    ready = tmp / "ready.json"
    if ready.exists():
        ready.unlink()
    exe_path = isolated_exe_copy(tmp)
    argv = [str(exe_path), "--headless", "--proxy-port", str(proxy),
            "--ctrl-port", str(ctrl), "--ready-file", str(ready)]
    proc = subprocess.Popen(argv, cwd=str(tmp), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc, Side("http://127.0.0.1:%d" % ctrl), ""


def stop_exe(proc):
    if proc is None:
        return
    # onefile 引导进程退出后实体进程可能成孤儿：单杀 proc.pid 会留残骸，
    # 后面的 artifact 门禁和重复对拍都会撞端口。Windows 上按进程树杀。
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


def start_apk(adb, serial, port=None):
    # 唤醒并拉前台：ColorOS 会冻结 cached 进程，socket 仍 LISTEN 但不回字节。
    port = int(port or free_port())
    subprocess.run([adb, "-s", serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP"],
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
    subprocess.run([adb, "-s", serial, "shell", "am", "start", "-n",
                    APK_PKG + "/.MainActivity"],
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
    subprocess.run([adb, "-s", serial, "forward", "tcp:%d" % port, "tcp:8899"],
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
    time.sleep(2.0)
    return Side("http://127.0.0.1:%d" % port)


def stop_apk(adb, serial, side):
    # 先发停止请求、再撤 forward（原实现先撤 forward 再请求，停止请求必走空）。
    if side is not None:
        try:
            side.request("POST", "/api/run", {"enable": False}, timeout=3)
            side.request("POST", "/api/preset", {"key": "direct"}, timeout=3)
        except Exception:
            pass
        port = int(side.base.rsplit(":", 1)[1])
        subprocess.run([adb, "-s", serial, "forward", "--remove", "tcp:%d" % port],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=20)


def reset_both(win, apk):
    for side in (win, apk):
        try:
            side.request("POST", "/api/run", {"enable": False}, timeout=5)
            side.request("POST", "/api/preset", {"key": "direct"}, timeout=5)
        except Exception:
            pass


def norm_profile(data):
    """抽可比的参数子集：数值键统一成 float，布尔键保持，名字原样。"""
    p = data.get("profile") or {}
    out = {}
    for k in ("down_kbps", "up_kbps", "latency_up_ms", "latency_down_ms",
              "jitter_ms", "loss_pct"):
        if k in p and isinstance(p[k], (int, float)) and not isinstance(p[k], bool):
            out[k] = float(p[k])
    return out


# ---- 对拍用例：每个函数拿 (win, apk) 两端 Side，内部自行 reset ----

def case_status_shape(win, apk):
    reset_both(win, apk)
    cw, w = win.request("GET", "/api/status")
    ca, a = apk.request("GET", "/api/status")
    rec("S1 status 两端均 200 且带版本/构建",
        cw == 200 and ca == 200
        and isinstance(w.get("version"), str) and isinstance(a.get("version"), str)
        and isinstance(w.get("build"), int) and isinstance(a.get("build"), int),
        "win=%s/%s apk=%s/%s" % (w.get("version"), w.get("build"),
                                 a.get("version"), a.get("build")))
    for key in ("limit_on", "gate_open"):
        rec("S1 status.%s 两端同形态" % key,
            isinstance(w.get(key), bool) and isinstance(a.get(key), bool),
            "win=%r apk=%r" % (w.get(key), a.get(key)))
    ws, as_ = w.get("stats") or {}, a.get("stats") or {}
    rec("S1 stats 计数键两端齐全",
        all(k in ws for k in ("total", "active", "up", "down"))
        and all(k in as_ for k in ("total", "active", "up", "down")),
        "win=%s apk=%s" % (sorted(ws), sorted(as_)))


def case_preset_not_applied(win, apk):
    """未开限速时选场景：applied 必须 false，且 limit_on 保持 false（06/07/08 语义）。"""
    reset_both(win, apk)
    cw, w = win.request("POST", "/api/preset", {"key": "high_loss"})
    ca, a = apk.request("POST", "/api/preset", {"key": "high_loss"})
    rec("P1 未开限速选场景两端均 200", cw == 200 and ca == 200,
        "win=%d apk=%d" % (cw, ca))
    rec("P1 applied 两端均 false",
        w.get("applied") is False and a.get("applied") is False,
        "win=%r apk=%r" % (w.get("applied"), a.get("applied")))
    _, ws = win.request("GET", "/api/status")
    _, as_ = apk.request("GET", "/api/status")
    rec("P1 选场景后 limit_on 两端仍 false",
        ws.get("limit_on") is False and as_.get("limit_on") is False,
        "win=%r apk=%r" % (ws.get("limit_on"), as_.get("limit_on")))


def case_profile_clamp(win, apk):
    """自定义参数归一化：负数夹到 0、超上限夹到 spec.max、布尔不当数值。"""
    reset_both(win, apk)
    payload = {"down_kbps": -5, "up_kbps": 10 ** 18, "loss_pct": 200,
               "latency_up_ms": True}
    cw, w = win.request("POST", "/api/profile", payload)
    ca, a = apk.request("POST", "/api/profile", payload)
    rec("C1 畸形 profile 两端均 200（不当场 500）", cw == 200 and ca == 200,
        "win=%d apk=%d" % (cw, ca))
    _, ws = win.request("GET", "/api/status")
    _, as_ = apk.request("GET", "/api/status")
    pw, pa = norm_profile(ws), norm_profile(as_)
    for k in ("down_kbps", "loss_pct"):
        rec("C1 %s 两端都非负值" % k,
            pw.get(k, -1) >= 0 and pa.get(k, -1) >= 0,
            "win=%r apk=%r" % (pw.get(k), pa.get(k)))
    rec("C1 loss_pct 两端都夹到 <=100",
        pw.get("loss_pct", 999) <= 100 and pa.get("loss_pct", 999) <= 100,
        "win=%r apk=%r" % (pw.get("loss_pct"), pa.get("loss_pct")))
    # bool 不是合法数值：两端都应忽略它、保持默认 0（而不是把 True 当成 1 落库）。
    # Windows 在 _norm_user_profile 里显式排除 bool，Android 的 clampNum 对非 Number
    # 也回落默认。比的是「没被 bool 污染成 1」，不是「键不存在」——默认 profile 本就带这个键。
    rec("C1 latency_up_ms(bool) 两端都忽略非法值保持默认 0",
        pw.get("latency_up_ms", 0) == 0 and pa.get("latency_up_ms", 0) == 0,
        "win=%r apk=%r" % (pw.get("latency_up_ms"), pa.get("latency_up_ms")))


def case_bad_requests(win, apk):
    """非法输入两端都要 4xx，不能 500 也不能静默成功。"""
    reset_both(win, apk)
    checks = [
        ("R1 非对象 profile", "POST", "/api/profile", []),
        ("R2 未知场景 key", "POST", "/api/preset", {"key": "__nope__"}),
        ("R3 非法 enable 类型", "POST", "/api/run", {"enable": "false"}),
    ]
    for name, method, path, body in checks:
        cw, _ = win.request(method, path, body)
        ca, _ = apk.request(method, path, body)
        rec(name + " 两端均 4xx",
            400 <= cw < 500 and 400 <= ca < 500,
            "win=%d apk=%d" % (cw, ca))


def case_restore_direct(win, apk):
    """显式选直连后 limit_on=false，且不受上次场景污染（08 语义）。"""
    reset_both(win, apk)
    # 先上一个强场景并真正开启，再显式切直连
    for side in (win, apk):
        side.request("POST", "/api/preset", {"key": "high_latency"})
        side.request("POST", "/api/run", {"enable": True})
    time.sleep(0.3)
    for side in (win, apk):
        side.request("POST", "/api/preset", {"key": "direct"})
        side.request("POST", "/api/run", {"enable": False})
    _, ws = win.request("GET", "/api/status")
    _, as_ = apk.request("GET", "/api/status")
    rec("D1 显式直连后两端 limit_on=false",
        ws.get("limit_on") is False and as_.get("limit_on") is False,
        "win=%r apk=%r" % (ws.get("limit_on"), as_.get("limit_on")))
    wp, ap = norm_profile(ws), norm_profile(as_)
    rec("D1 直连后两端无残留限速参数",
        wp.get("loss_pct", 0) == 0 and ap.get("loss_pct", 0) == 0,
        "win=%r apk=%r" % (wp, ap))


def case_distribution_params(win, apk):
    """新增的三项分布参数两端都要按 spec 合法落库（不是被静默丢成 0）。"""
    reset_both(win, apk)
    payload = {"jitter_tail_pct": 20, "reorder_depth": 4, "loss_gap_len": 5}
    cw, _ = win.request("POST", "/api/profile", payload)
    ca, _ = apk.request("POST", "/api/profile", payload)
    rec("C2 分布参数两端均接受", cw == 200 and ca == 200,
        "win=%d apk=%d" % (cw, ca))
    _, ws = win.request("GET", "/api/status")
    _, as_ = apk.request("GET", "/api/status")
    wp = (ws.get("profile") or {})
    ap = (as_.get("profile") or {})
    for k in ("jitter_tail_pct", "reorder_depth", "loss_gap_len"):
        rec("C2 %s 两端一致且非零" % k,
            wp.get(k) == payload[k] and ap.get(k) == payload[k],
            "win=%r apk=%r" % (wp.get(k), ap.get(k)))


def case_closed_loop_combo(win, apk):
    """闭环规则随组合存盘：控制口写入后两端读回同一组字段。"""
    reset_both(win, apk)
    name = "闭环对拍"
    trig = {"metric": "loss_hits", "op": ">=", "threshold": 3,
            "action": "stop", "window_sec": 10, "min_samples": 3,
            "cooldown_sec": 2}
    body = {"name": name, "loop": False,
            "steps": [{"key": "4g", "minutes": 0, "seconds": 10}],
            "trigger": trig}
    w = a = None
    try:
        cw, w = win.request("POST", "/api/combo", body)
        ca, a = apk.request("POST", "/api/combo", body)
        rec("C3 闭环组合两端均保存成功", cw == 200 and ca == 200,
            "win=%d apk=%d" % (cw, ca))
        _, wl = win.request("GET", "/api/combos")
        _, al = apk.request("GET", "/api/combos")
        wt = next((c.get("trigger") for c in (wl.get("combos") or wl.get("items") or [])
                   if c.get("name") == name), None)
        at = next((c.get("trigger") for c in (al.get("combos") or al.get("items") or [])
                   if c.get("name") == name), None)
        keys = ("metric", "op", "threshold", "action")
        rec("C3 闭环规则两端读回一致",
            isinstance(wt, dict) and isinstance(at, dict)
            and all(wt.get(k) == at.get(k) == trig[k] for k in keys),
            "win=%r apk=%r" % (wt, at))
        wsum = next((c.get("summary") for c in (wl.get("combos") or wl.get("items") or [])
                     if c.get("name") == name), "")
        asum = next((c.get("summary") for c in (al.get("combos") or al.get("items") or [])
                     if c.get("name") == name), "")
        rec("C3 摘要两端都带同格式闭环规则",
            str(wsum).endswith("｜闭环：丢包次数 >= 3.0 → 停止")
            and str(asum).endswith("｜闭环：丢包次数 >= 3.0 → 停止"),
            "win=%r apk=%r" % (wsum, asum))
    finally:
        if isinstance(w, dict) and w.get("id"):
            win.request("POST", "/api/combo/delete", {"id": w["id"]})
        if isinstance(a, dict) and a.get("id"):
            apk.request("POST", "/api/combo/delete", {"id": a["id"]})


CASES = [
    ("status 形态", case_status_shape),
    ("选场景未生效", case_preset_not_applied),
    ("参数归一化夹取", case_profile_clamp),
    ("非法请求拒绝", case_bad_requests),
    ("显式直连恢复", case_restore_direct),
    ("分布参数落库", case_distribution_params),
    ("闭环组合对拍", case_closed_loop_combo),
]


def adb_online(adb, serial):
    devs = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=20).stdout
    return any(len(l.split()) >= 2 and l.split()[0] == serial and l.split()[1] == "device"
               for l in devs.splitlines())


def main():
    adb = shutil.which("adb")
    serial = os.environ.get("ANDROID_SERIAL", "")
    if not adb or not serial:
        print("SKIP：需 ANDROID_SERIAL 与 adb（环境限制，不算产品失败）")
        return EXIT_SKIP
    if not adb_online(adb, serial):
        print("SKIP：ANDROID_SERIAL=%s 不在线（状态非 device）" % serial)
        return EXIT_SKIP

    (ROOT / "_tmp").mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="behavior_parity_", dir=str(ROOT / "_tmp")))
    proc = apk = None
    try:
        proc, win, err = start_exe(tmp)
        if win is None:
            print("SKIP：%s" % err)
            return EXIT_SKIP
        if not wait_ready(win):
            # EXE 存在但控制口未就绪：产品启动失败，不能记为环境 SKIP
            rec("EXE 控制口就绪", False, "EXE 已存在但控制口未就绪")
            return 1
        apk = start_apk(adb, serial)
        if not wait_ready(apk):
            print("SKIP：APK 控制口未就绪（App 未启动或被冻结）")
            return EXIT_SKIP
        print("两端就绪：EXE(pkg=%s) ↔ APK(%s)" % (win.base, apk.base))
        for label, fn in CASES:
            print("\n---- %s ----" % label)
            fn(win, apk)
    finally:
        stop_exe(proc)
        stop_apk(adb, serial, apk)
        shutil.rmtree(str(tmp), ignore_errors=True)

    n_pass = sum(1 for _, ok, _ in R if ok)
    n_fail = len(R) - n_pass
    print("\n%d 项检查，%d 通过 / %d 失败" % (len(R), n_pass, n_fail))
    if n_fail:
        print("失败项：")
        for name, ok, detail in R:
            if not ok:
                print("  - %s | %s" % (name, detail))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
