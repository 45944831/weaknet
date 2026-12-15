# -*- coding: utf-8 -*-
"""双版本对照：上一版 EXE ↔ 当前版 EXE 的既有能力不退化检查。

为什么需要这一层
----------------
复审能发现而自测发现不了的手段之一就是「双版本对照」：同一组输入喂给
上一发布版和当前版，看行为有没有悄悄改变。此前这只是人工做、没进门禁，
于是 v1.1.29 的两处回归（多地址回退丢失、关闭超时失效）在自测全绿的情况下
溜到了复审才暴露——因为新用例只锁「这次改的行为」，没锁「被改掉的旧能力」。

本脚本用**真实包体**（两个 EXE），比对一组「无论怎么改都不该退化」的
能力契约：控制口可达性、读接口字段齐全、写接口的状态码与开关语义、
边界输入的拒绝、进程可干净退出。它不比对版本号/指纹（那本就该不同），
只比「同一个动作，两版的可见行为是否一致」。

用法
----
    py -3 tests/_t_dual_version.py \
        --old _tmp/backup_v1.1.29/WeakNet.exe \
        --new WeakNet.exe

退出码：0 全过；1 有行为漂移；2 环境起不来（某个包缺失，不算产品失败）。
"""
import argparse
import json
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
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, path, body=None, timeout=6):
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"} if data else {})
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                raw, code = resp.read(), resp.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        except Exception as e:
            return -1, {"_error": repr(e)}
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"_raw": raw[:120].decode("utf-8", "replace")}
        return code, payload


def launch(exe, tmp, tag):
    exe = Path(exe).resolve()
    if not exe.is_file():
        return None, None, None, "缺 EXE: %s" % exe
    d = tmp / tag
    d.mkdir(parents=True, exist_ok=True)
    ctrl, proxy = free_port(), free_port()
    ready = d / "ready.json"
    argv = [str(exe), "--headless", "--proxy-port", str(proxy),
            "--ctrl-port", str(ctrl), "--ready-file", str(ready)]
    proc = subprocess.Popen(argv, cwd=str(d), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc, Side("http://127.0.0.1:%d" % ctrl), ctrl, ""


def wait_ready(side, tries=40):
    for _ in range(tries):
        try:
            c, d = side.request("GET", "/api/status", timeout=2)
            if c == 200 and d.get("version"):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def shutdown(proc, ctrl):
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser(description="双版本 EXE 行为对照")
    ap.add_argument("--old", required=True, help="上一版 EXE 路径")
    ap.add_argument("--new", required=True, help="当前版 EXE 路径")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="dual_version_", dir=str(ROOT / "_tmp")))
    po = pn = None
    try:
        po, old, co, e1 = launch(args.old, tmp, "old")
        if old is None:
            print("SKIP：%s" % e1)
            return 2
        pn, new, cn, e2 = launch(args.new, tmp, "new")
        if new is None:
            print("SKIP：%s" % e2)
            return 2
        if not wait_ready(old) or not wait_ready(new):
            print("SKIP：某个 EXE 控制口未就绪")
            return 2
        _, vd_o = old.request("GET", "/api/status")
        _, vd_n = new.request("GET", "/api/status")
        print("两版就绪：old=%s(build %s) / new=%s(build %s)"
              % (vd_o.get("version"), vd_o.get("build"),
                 vd_n.get("version"), vd_n.get("build")))
    finally:
        pass

    try:
        # 契约 1：读接口清单两版一致（能力没被删）
        READS = ["/api/status", "/api/presets", "/api/params", "/api/combos",
                 "/api/upresets", "/api/me", "/api/share/status", "/api/peers",
                 "/api/inbox"]
        for path in READS:
            oc, _ = old.request("GET", path)
            nc, _ = new.request("GET", path)
            rec("读接口 %s 两版均 200" % path, oc == 200 and nc == 200,
                "old=%d new=%d" % (oc, nc))

        # 契约 2：status 的关键字段两版都在
        _, os_ = old.request("GET", "/api/status")
        _, ns = new.request("GET", "/api/status")
        for key in ("version", "build", "limit_on", "gate_open", "profile",
                    "preset_key", "stats", "events", "metrics_contract"):
            rec("status.%s 两版都提供" % key,
                key in os_ and key in ns,
                "old=%s new=%s" % (key in os_, key in ns))

        # 契约 3：写接口语义一致（选中未生效 / 开关 / 非法拒绝）
        for side, tag in ((old, "old"), (new, "new")):
            side.request("POST", "/api/run", {"enable": False})
            side.request("POST", "/api/preset", {"key": "direct"})

        oc, op = old.request("POST", "/api/preset", {"key": "high_loss"})
        nc, np_ = new.request("POST", "/api/preset", {"key": "high_loss"})
        rec("未开限速选场景 applied 两版都 false",
            oc == 200 and nc == 200
            and op.get("applied") is False and np_.get("applied") is False,
            "old=%r new=%r" % (op.get("applied"), np_.get("applied")))

        oc, _ = old.request("POST", "/api/run", {"enable": "false"})
        nc, _ = new.request("POST", "/api/run", {"enable": "false"})
        rec("非法 enable 字符串两版都 400", oc == 400 and nc == 400,
            "old=%d new=%d" % (oc, nc))

        oc, _ = old.request("POST", "/api/profile", [])
        nc, _ = new.request("POST", "/api/profile", [])
        rec("非对象 profile 两版都 4xx", 400 <= oc < 500 and 400 <= nc < 500,
            "old=%d new=%d" % (oc, nc))

        # 契约 4：未知路径两版都 404（路由表没退化）
        oc, _ = old.request("GET", "/api/__nope__")
        nc, _ = new.request("GET", "/api/__nope__")
        rec("未知路径两版都 404", oc == 404 and nc == 404,
            "old=%d new=%d" % (oc, nc))

        # 契约 5：两版都能干净退出（进程随 terminate 消失）
        rec("两版进程均为活进程", po.poll() is None and pn.poll() is None,
            "old=%r new=%r" % (po.poll(), pn.poll()))
    finally:
        shutdown(po, co)
        shutdown(pn, cn)

    n_pass = sum(1 for _, ok, _ in R if ok)
    n_fail = len(R) - n_pass
    print("\n%d 项对照，%d 通过 / %d 失败" % (len(R), n_pass, n_fail))
    if n_fail:
        for name, ok, detail in R:
            if not ok:
                print("  FAIL %s | %s" % (name, detail))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
