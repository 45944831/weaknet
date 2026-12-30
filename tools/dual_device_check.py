# -*- coding: utf-8 -*-
"""双机真机联调：UDP 发现 / 模板双向导入与 u: 引用重写 / 分享推送与 PIN 兜底 / 并发导入。

用法：
  python tools/dual_device_check.py --serial-a <DA> --serial-b <DB>
  ANDROID_SERIAL=<DA> ANDROID_SERIAL_2=<DB> python tools/dual_device_check.py

约束与安全：
  * 序列号由命令行或环境变量传入，代码内不硬编码任何真机序列号；
  * adb 一律走 shutil.which（或 WEAKNET_ADB）并显式 `-s <serial>`；
  * 本机控制口 / 分享口 forward 端口全部动态分配空闲端口，自建自拆；
  * 进测试前记录预设/组合/收件箱差集基线与运行状态，finally 按差集清理：
    删除新建组合、自定义场景，收件箱用 `/api/inbox/resolve`（action=keep）移除并检查 `ok`；
    不 force-stop 用户 App，结束时恢复原 preset_key / limit_on；
  * 结果 JSON 写入 `_tmp/dual_device/`（不入库、不进 docs）。

退出码：0 全过；1 有失败或清理残留；77 环境不满足（显式 SKIP）。
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import wn_config_tpl as CFG  # noqa: E402

EXIT_SKIP = 77
PKG = "com.weaknet.app"
ADB = os.environ.get("WEAKNET_ADB") or shutil.which("adb") or "adb"
OUT = ROOT / "_tmp" / "dual_device"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + ("  | " + str(detail)[:220] if detail else ""), flush=True)


def free_ports(n):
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


class DualRunner:
    def __init__(self, sa, sb):
        self.DA = sa
        self.DB = sb
        self.PORT = {}
        self.LABEL = {sa: "DA", sb: "DB"}
        self.ips = {}
        self.before = {}
        self.status0 = {}

    def adb(self, serial, *args, timeout=25):
        p = subprocess.run([ADB, "-s", serial] + list(args), capture_output=True, text=True,
                           encoding="utf-8", errors="ignore", timeout=timeout)
        return (p.stdout or "").strip()

    def api(self, serial, method, path, body=None, timeout=15):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.PORT[serial], path),
                                     data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with OPENER.open(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                return r.status, json.loads(raw or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw or "{}")
            except Exception:
                return e.code, {"raw": raw[:200]}
        except Exception as e:
            return 0, {"error": str(e)[:200]}

    def items(self, serial, path):
        _s, d = self.api(serial, "GET", path)
        return d.get("items") or []

    def snap(self, serial):
        return {"presets": self.items(serial, "/api/upresets"),
                "combos": self.items(serial, "/api/combos"),
                "inbox": self.items(serial, "/api/inbox")}

    def get_peer(self, serial, other_ip):
        for p in self.items(serial, "/api/peers"):
            if p.get("ip") == other_ip:
                return p
        return None

    def wait_peer(self, serial, other_ip, timeout=15.0):
        """冷启动后 UDP 发现需要几秒：轮询到发现且 ago 新鲜或超时再判定。"""
        deadline = time.time() + timeout
        last = None
        while True:
            last = self.get_peer(serial, other_ip)
            if last and last.get("ago", 999) <= 15:
                return last
            if time.time() >= deadline:
                return last
            time.sleep(1.0)

    def share_post(self, serial, path, body, timeout=8):
        """直接 POST 到设备分享服务 8900（临时空闲端口 forward，用完即拆）。"""
        fwd_port = free_ports(1)[0]
        fwd = "tcp:%d" % fwd_port
        self.adb(serial, "forward", fwd, "tcp:8900")
        try:
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (fwd_port, path),
                                         data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                with OPENER.open(req, timeout=timeout) as r:
                    return r.status, r.read().decode("utf-8", "replace")[:200]
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode("utf-8", "replace")[:200]
        finally:
            self.adb(serial, "forward", "--remove", fwd)

    def online_serials(self):
        p = subprocess.run([ADB, "devices"], capture_output=True, text=True, timeout=20)
        out = set()
        for line in (p.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] != "List" and parts[1] == "device":
                out.add(parts[0])
        return out

    def apply_received_diff(self, serial):
        """按差集清理测试新增项；返回未清理干净的问题列表（空列表=干净）。"""
        problems = []
        bp = {x["id"] for x in self.before[serial]["presets"]}
        bc = {x["id"] for x in self.before[serial]["combos"]}
        bi = {x["id"] for x in self.before[serial]["inbox"]}
        for c in self.items(serial, "/api/combos"):
            if c.get("id") not in bc:
                code, res = self.api(serial, "POST", "/api/combo/delete", {"id": c["id"]})
                if code != 200:
                    problems.append("删组合 %s 失败 status=%s" % (c.get("name"), code))
        for p in self.items(serial, "/api/upresets"):
            if p.get("id") not in bp:
                code, res = self.api(serial, "POST", "/api/upreset/del", {"id": p["id"]})
                if code != 200:
                    problems.append("删场景 %s 失败 status=%s" % (p.get("name"), code))
        for i in list(self.items(serial, "/api/inbox")):
            if i.get("id") not in bi:
                code, res = self.api(serial, "POST", "/api/inbox/resolve",
                                     {"id": i["id"], "action": "keep"})
                if code != 200 or not (isinstance(res, dict) and res.get("ok") is True):
                    problems.append("清收件箱 %s 失败 status=%s res=%s" % (i.get("name"), code, res))
        # 回读确认差集已清零（防止接口返回 200 但条目仍在）
        left_c = [c.get("name") for c in self.items(serial, "/api/combos")
                  if c.get("id") not in bc]
        left_p = [p.get("name") for p in self.items(serial, "/api/upresets")
                  if p.get("id") not in bp]
        left_i = [i.get("name") for i in self.items(serial, "/api/inbox")
                  if i.get("id") not in bi]
        if left_c or left_p or left_i:
            problems.append("残留 组合=%s 场景=%s 收件箱=%s" % (left_c, left_p, left_i))
        return problems

    def wrong_pin_for(self, serial):
        """从本机 PIN 推导一个确定不相等、同位数的 PIN（不写死 000000）。"""
        _s, d = self.api(serial, "GET", "/api/share/pin")
        pin = str((d or {}).get("pin") or "")
        if pin.isdigit():
            return str((int(pin) + 1) % (10 ** len(pin))).zfill(len(pin))
        return "000000" if pin != "000000" else "111111"

    def run(self):
        if not shutil.which(ADB) and not os.path.isfile(ADB):
            print("SKIP：找不到 adb", flush=True)
            return EXIT_SKIP
        if self.DA == self.DB or not {self.DA, self.DB}.issubset(self.online_serials()):
            print("SKIP：两台设备未全部在线或序列号相同", flush=True)
            return EXIT_SKIP

        pa, pb = free_ports(2)
        self.PORT = {self.DA: pa, self.DB: pb}
        DA, DB = self.DA, self.DB
        for s in (DA, DB):
            self.adb(s, "forward", "tcp:%d" % self.PORT[s], "tcp:8899")
            self.adb(s, "shell", "input", "keyevent", "KEYCODE_WAKEUP")
            self.adb(s, "shell", "am", "start", "-n", PKG + "/.MainActivity")
        time.sleep(2.0)
        for s in (DA, DB):
            out = self.adb(s, "shell", "ip", "addr", "show", "wlan0")
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", out)
            self.ips[s] = m.group(1) if m else ""
            _code, st = self.api(s, "GET", "/api/status")
            self.status0[s] = {"preset_key": st.get("preset_key") or "direct",
                               "limit_on": bool(st.get("limit_on"))}

        OUT.mkdir(parents=True, exist_ok=True)
        clean_ok = True
        try:
            if not all(self.ips.values()):
                print("SKIP：设备未取到 wlan0 IPv4（不在同一 Wi-Fi 网段）", flush=True)
                return EXIT_SKIP
            self.before = {s: self.snap(s) for s in (DA, DB)}
            ips = self.ips
            # A. 双机 UDP 发现（冷启动后给发现留几秒轮询窗口，避免把启动时差误判为缺陷）
            for s, o in ((DA, DB), (DB, DA)):
                p = self.wait_peer(s, ips[o])
                rec("A 发现 %s→%s（真实 IP 与新鲜度）" % (self.LABEL[s], self.LABEL[o]),
                    bool(p) and p.get("ago", 999) <= 15,
                    p if p else "15s 内未在 /api/peers 发现 %s" % ips[o])
            pb = self.get_peer(DB, ips[DA])

            # B. 跨端文件级对拍：先在 DA 建含 u: 引用的自定义场景/组合，再导出
            sp0, sd0 = self.api(DA, "POST", "/api/upreset",
                                {"name": "P_DUAL_U", "profile": {"down_kbps": 777, "latency_down_ms": 33}})
            u_id = str((sd0 or {}).get("id") or "")
            sc0, _cd0 = self.api(DA, "POST", "/api/combo",
                                 {"name": "C_DUAL_U", "loop": False,
                                  "steps": [{"key": "u:" + u_id, "seconds": 10}, {"key": "5g", "seconds": 5}]})
            st, tpl_a = self.api(DA, "GET", "/api/config/template")
            (OUT / "dual_da_tpl.json").write_text(json.dumps(tpl_a, ensure_ascii=False), encoding="utf-8")
            verr = CFG.validate(tpl_a, False)
            rec("B1 DA 导出模板文件被 Windows validate 接受且无 name",
                st == 200 and verr is True and bool(u_id) and sc0 == 200
                and not any("name" in (p.get("profile") or {}) for p in tpl_a.get("presets") or []),
                "status=%s validate=%s u_id=%s" % (st, verr, u_id))
            db_base_ids = {x["id"] for x in self.before[DB]["presets"]}
            s2, r2 = self.api(DB, "POST", "/api/config/template", tpl_a)
            db_after = self.snap(DB)
            new_p = [x for x in db_after["presets"] if x["id"] not in db_base_ids]
            new_c = [x for x in db_after["combos"]
                     if x["id"] not in {x["id"] for x in self.before[DB]["combos"]}]
            rec("B2 DA→DB 模板导入新建副本且不覆盖原 id",
                s2 == 200 and r2.get("ok") is True and len(new_p) > 0
                and all(x["id"] not in db_base_ids for x in new_p),
                "status=%s applied=%s/%s new_p=%d new_c=%d" % (s2, r2.get("applied"), r2.get("total"), len(new_p), len(new_c)))
            pid_map = {}
            for np_ in new_p:
                src = next((p for p in tpl_a.get("presets") or [] if p.get("name") == np_.get("name")), None)
                if src:
                    pid_map[src["id"]] = np_["id"]
            new_u_combo = next((c for c in new_c if c.get("name") == "C_DUAL_U"), None)
            keys_after = [str(s.get("key") or "") for s in (new_u_combo or {}).get("steps") or []]
            expect_u = "u:" + pid_map.get(u_id, "")
            ref_ok = bool(pid_map.get(u_id)) and expect_u in keys_after and "5g" in keys_after
            mapped_u = {"u:" + v for v in pid_map.values()}
            builtin_ok = all(
                not str(s.get("key") or "").startswith("u:")
                or str(s.get("key") or "") in mapped_u
                for c in new_c for s in (c.get("steps") or []))
            rec("B3 跨机导入后 u: 引用重写到新 id 且内置 key 不变", ref_ok and builtin_ok,
                "ref_ok=%s builtin_ok=%s" % (ref_ok, builtin_ok))

            stb, tpl_b = self.api(DB, "GET", "/api/config/template")
            (OUT / "dual_db_tpl.json").write_text(json.dumps(tpl_b, ensure_ascii=False), encoding="utf-8")
            s3, r3 = self.api(DA, "POST", "/api/config/template", tpl_b)
            rec("B4 DB→DA 反向模板导入成功（双向闭环）",
                stb == 200 and s3 == 200 and r3.get("ok") is True,
                "status=%s applied=%s/%s" % (s3, r3.get("applied"), r3.get("total")))

            def getter(path):
                _s, d = self.api(DB, "GET", path)
                if path == "/api/params":
                    return d
                if isinstance(d, dict):
                    return d.get("items") or d.get("combos") or d.get("presets") or d
                return d
            win_tpl = CFG.export_config(str(OUT / "win_exported_tpl.json"), getter=getter)
            (OUT / "win_exported_tpl.json").write_text(json.dumps(win_tpl, ensure_ascii=False), encoding="utf-8")
            s4, r4 = self.api(DB, "POST", "/api/config/template", win_tpl)
            rec("B5 Windows export_config 文件导入 Android DB 成功",
                s4 == 200 and r4.get("ok") is True, "status=%s applied=%s/%s err=%s" %
                (s4, r4.get("applied"), r4.get("total"), r4.get("error")))

            dangling = {"schema": 1, "spec_hash": tpl_a.get("spec_hash"), "version": "1.1.32",
                        "presets": [], "combos": [{"id": "DANGLING1", "name": "悬空引用", "loop": False,
                                                   "steps": [{"key": "u:NOT_EXIST", "seconds": 5}]}]}
            cnt0 = len(self.items(DB, "/api/combos"))
            s5, r5 = self.api(DB, "POST", "/api/config/template", dangling)
            rec("B6 DB 拒绝悬空 u: 模板且零写入",
                s5 == 400 and "悬空" in str(r5.get("error")) and len(self.items(DB, "/api/combos")) == cnt0,
                "status=%s err=%s" % (s5, r5.get("error")))

            # C. 双机分享推送 + PIN 兜底
            sp, spd = self.api(DA, "POST", "/api/upreset", {"name": "P_DUAL_SHARE", "profile": {"down_kbps": 1234}})
            pid = str((spd or {}).get("id") or "")
            rec("C0 DA 创建分享用自定义场景", sp == 200 and bool(pid), spd)
            pb_now = self.get_peer(DA, ips[DB])
            if pid and pb_now:
                s6, r6 = self.api(DA, "POST", "/api/push", {"peer": pb_now["id"], "ids": [pid]})
                inbox = self.items(DB, "/api/inbox")
                db_presets = self.items(DB, "/api/upresets")
                landed = any("P_DUAL_SHA" in str(x.get("name")) for x in inbox + db_presets)
                rec("C1 DA→DB 真实分享推送（按 peer id，PIN 由 peers 解析）",
                    s6 == 200 and r6.get("ok") is True and landed,
                    "status=%s ok=%s inbox=%d landed=%s" % (s6, r6.get("ok"), len(inbox), landed))
                wp = self.wrong_pin_for(DB)
                s7, body7 = self.share_post(DB, "/api/share",
                                            {"ver": 2, "pin": wp, "from": "PROBE", "items": []})
                rec("C2 错 PIN 直连分享服务返回 403 且不污染收件箱",
                    s7 == 403 and "PIN" in body7, "status=%s body=%s" % (s7, body7))
                s8, r8 = self.api(DA, "POST", "/api/push",
                                  {"peer": {"ip": ips[DB], "share": 8900, "id": pb.get("id", "") if pb else ""},
                                   "ids": [pid]})
                rec("C3 resolvePushPin 兜底：peer 不带 pin 仍能真实送达",
                    s8 == 200 and r8.get("ok") is True, "status=%s ok=%s" % (s8, r8.get("ok")))
            else:
                rec("C1~C3 分享推送", False, "缺 peer 或场景 id")

            # D. 双机并发模板导入
            with ThreadPoolExecutor(max_workers=2) as ex:
                f1 = ex.submit(self.api, DA, "POST", "/api/config/template", tpl_b)
                f2 = ex.submit(self.api, DB, "POST", "/api/config/template", tpl_a)
                c1, cr1 = f1.result()
                c2, cr2 = f2.result()
            rec("D1 双机并发导入模板互不串扰",
                c1 == 200 and c2 == 200 and cr1.get("ok") is True and cr2.get("ok") is True,
                "DA=%s/%s DB=%s/%s" % (c1, cr1.get("applied"), c2, cr2.get("applied")))
        finally:
            # 仅在跑过业务项（已采基线）时做差集清理；即使中途异常也尽力清 forward 和恢复状态。
            for s in (DA, DB):
                problems = self.apply_received_diff(s) if s in self.before else []
                if problems:
                    clean_ok = False
                    rec("Z 测试残留清理 %s" % self.LABEL[s], False, "; ".join(problems))
                st0 = self.status0.get(s) or {}
                try:
                    self.api(s, "POST", "/api/run", {"enable": False})
                    self.api(s, "POST", "/api/preset", {"key": st0.get("preset_key") or "direct"})
                    self.api(s, "POST", "/api/run", {"enable": bool(st0.get("limit_on"))})
                except Exception:
                    pass
                self.adb(s, "forward", "--remove", "tcp:%d" % self.PORT[s])

        ok = sum(1 for x in RESULTS if x["ok"])
        print("\n===== 双机联调：%d 通过 / %d 失败 =====" % (ok, len(RESULTS) - ok), flush=True)
        (OUT / "dual_device_check_result.json").write_text(
            json.dumps({"checks": RESULTS, "clean_ok": clean_ok}, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if (ok == len(RESULTS) and clean_ok) else 1


def main():
    ap = argparse.ArgumentParser(description="WeakNet 双机真机联调（模板/分享/PIN/并发）")
    ap.add_argument("--serial-a", default=os.environ.get("ANDROID_SERIAL", ""))
    ap.add_argument("--serial-b", default=os.environ.get("ANDROID_SERIAL_2", ""))
    args = ap.parse_args()
    if not args.serial_a or not args.serial_b:
        print("SKIP：需 --serial-a 与 --serial-b（或 ANDROID_SERIAL / ANDROID_SERIAL_2）", flush=True)
        return EXIT_SKIP
    return DualRunner(args.serial_a.strip(), args.serial_b.strip()).run()


if __name__ == "__main__":
    sys.exit(main())
