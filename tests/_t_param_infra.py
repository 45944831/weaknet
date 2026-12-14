# -*- coding: utf-8 -*-
"""参数采集脚本的基础设施层（控制接口、设备探针、统计与落盘）。

从 `_t_20261116_param.py` 外提出来的原因：该文件 727 行里，前 257 行是
「怎么和设备说话」的管道代码（带重试的 api、设备侧 100 ms 采样探针、sha256
核对、中位数/离散度统计、结果落盘），后 400 行才是七个相位的**测量逻辑**。
两者改动节奏完全不同 —— 换 adb 路径、调重试次数只该翻这一份。

**导入方向是单向的**：本模块不 import 任何 `phase_*`，相位模块 import 本模块。
`OUT` 是全局结果字典，只做原地写入（`OUT[...] = ...`），从不重新绑定，
所以 `from _t_param_infra import OUT` 之后两边共享同一个对象，
相位里的写入对主文件可见。
"""
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _t_apk_tun_real as T          # noqa: E402
import _t_20261113_ab as A           # noqa: E402
import device_premise                # noqa: E402

try:
    from perf import baseline as B
except Exception:                    # pragma: no cover
    B = None

PKG = "com.weaknet.app"
MB = 1024 * 1024
OUTDIR = os.path.abspath(os.path.join(HERE, "..", "_tmp"))

# 设备侧采样探针：100 ms 一次 stat，输出时间线。
# 不用 wc -c（会把整个文件读一遍），stat -c %s 只取 inode 大小。
PROBE = r"""#!/system/bin/sh
# 用法: wn_param.sh <host> <port> <nbytes> <tag>
# 输出: TL <ms> <bytes> 若干行；末尾 BYTES <total> <start> <end> <first>
H=$1; P=$2; N=${3:-1048576}; TAG=${4:-0}
O=/data/local/tmp/wn_param_${TAG}.bin
HDR=/data/local/tmp/wn_param_${TAG}.headers
RAW=/data/local/tmp/wn_param_${TAG}.raw
rm -f "$O" "$HDR" "$RAW"
now() { read U _ < /proc/uptime; echo "$U" | awk -F. '{printf "%d", $1*1000 + substr($2 "00", 1, 3)}'; }
size() { S=$(stat -c %s $RAW 2>/dev/null); echo ${S:-0}; }
S=$(now)
# 设备上没有 curl / TLS 客户端，只有 toybox nc。用 nc 手动构造 HTTP/1.0 + Range，
# 原始响应（头+体）写 RAW；采样 RAW 增长画时间线；结束后按 \r\n\r\n 切分头体。
# 与 _t_apk_tun_real.py 的 probe 同一套口径，避免再依赖设备 curl。
SL="sleep 300.$$"
{ printf 'GET @PATH@ HTTP/1.0\r\nHost: @HOST@\r\nUser-Agent: curl/8.0\r\nRange: bytes=0-%s\r\n\r\n' "$((N-1))"; $SL; } \
  | timeout 300 nc $H $P > "$RAW" 2>/dev/null &
BG=$!
trap 'kill "$BG" 2>/dev/null; pkill -f "$SL" 2>/dev/null; wait "$BG" 2>/dev/null' EXIT
trap 'exit 130' INT TERM HUP
i=0; TF=0; last=-1
while [ $i -lt 6000 ]; do
  sleep 0.1
  SZ=$(size)
  if [ "$SZ" != "$last" ]; then echo "TL $(now) $SZ"; last=$SZ; fi
  if [ "$SZ" -gt 0 ] && [ "$TF" = 0 ]; then TF=$(now); fi
  if [ "$SZ" = 0 ] && [ $i -ge 120 ]; then break; fi
  kill -0 $BG 2>/dev/null || break
  i=$((i+1))
done
E=$(now)
kill $BG 2>/dev/null
pkill -f "$SL" 2>/dev/null
wait $BG 2>/dev/null
EXIT=$?
trap - EXIT
# 头体分离：用 awk 找 \r\n\r\n 的字节偏移，tail 按字节切正文（不能用按行
# 重组，ISO 二进制会被 awk 破坏）。状态行单独存 HDR 供 META 解析。
HL=$(awk 'BEGIN{RS="\r\n\r\n"} NR==1{print length($0)+4; exit}' "$RAW" 2>/dev/null)
STATUS=$(head -1 "$RAW" 2>/dev/null | awk '{print $2}')
if [ -n "$HL" ] && [ "$HL" -gt 0 ]; then
  tail -c +$((HL+1)) "$RAW" > "$O" 2>/dev/null
else
  : > "$O"
fi
echo "$STATUS" > "$HDR"
last=$(stat -c %s "$O" 2>/dev/null); last=${last:-0}
echo "TL $E $last"
echo "BYTES $last $S $E $TF"
HASH=$(sha256sum "$O" 2>/dev/null | awk '{print $1}')
echo "META ${STATUS:-0} ${EXIT:-124} ${HASH:-missing}"
""".replace("@PATH@", T.URL_PATH).replace("@HOST@", T.HOST)

PHONE_SH = "/data/local/tmp/wn_param.sh"
OUT = {}


# ---------------------------------------------------------------- 基础设施
def api(path, data=None, tries=4):
    """带重试的控制接口。ColorOS 冻结后台 App 时会「积极拒绝」，此时拉前台。"""
    for i in range(tries):
        r = T.api(path, data)
        if "error" not in r:
            return r
        if i == 0:
            subprocess.run([T.ADB, "shell", "am start -n %s/.MainActivity" % PKG],
                           capture_output=True, timeout=20)
            subprocess.run([T.ADB, "forward", "tcp:18899", "tcp:8899"],
                           capture_output=True, timeout=20)
        time.sleep(1.0 + i)
    return r


def ensure_vpn(on, mtu=None):
    for _ in range(6):
        st = api("/api/status")
        if "error" in st:
            time.sleep(1.0)
            continue
        want = bool(on)
        if bool(st.get("vpn_active")) == want:
            if not want or st.get("mtu_ready"):
                return True
        body = {"enable": want}
        if on and mtu:
            body["mtu"] = mtu
        api("/api/vpn", body)
        time.sleep(1.2)
    return False


def wait_ready(timeout=25.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        st = api("/api/status")
        if st.get("vpn_active") and st.get("mtu_ready"):
            return True, int((time.monotonic() - t0) * 1000)
        time.sleep(0.25)
    return False, int((time.monotonic() - t0) * 1000)


def prof(st):
    p = st.get("profile") or {}
    keys = ("down_kbps", "up_kbps", "latency_up_ms", "latency_down_ms",
            "jitter_ms", "loss_pct", "stall_ms", "disconnect_pct",
            "timeout_pct", "dns_fail_pct")
    return {k: p.get(k) for k in keys if k in p}


def set_profile(**kw):
    api("/api/profile", kw)
    st = api("/api/status")
    if not st.get("limit_on") and any(v for v in kw.values()):
        api("/api/run", {"enable": True})
        st = api("/api/status")
    return st


def push_probe():
    p = subprocess.run([T.ADB, "shell", "cat > %s" % PHONE_SH],
                       input=PROBE.encode(), capture_output=True, timeout=30)
    T.sh("chmod 755 %s" % PHONE_SH, t=15)
    return p.returncode == 0


def cpu_ticks():
    txt = T.sh("cat /proc/%s/stat 2>/dev/null" % A.pid()) or ""
    if not txt:
        return None
    p = txt.rsplit(")", 1)[-1].split()
    try:
        return int(p[11]) + int(p[12])
    except Exception:
        return None


def vm(key):
    txt = T.sh("grep -E '%s' /proc/%s/status 2>/dev/null" % (key, A.pid())) or ""
    m = re.search(r"(\d+)", txt)
    return int(m.group(1)) if m else None


def measure(nbytes, tag="p"):
    """一次定长下载，返回总量 + 时间线 + 派生指标。"""
    t0 = time.monotonic()
    raw = T.sh("%s %s %s %d %s" % (PHONE_SH, T.HOST, T.PORT, nbytes, tag), t=320)
    wall_ms = int((time.monotonic() - t0) * 1000)
    tl, total, start, end, first = [], 0, 0, 0, 0
    status, exit_code, digest = 0, -1, ""
    for ln in (raw or "").splitlines():
        p = ln.split()
        if not p:
            continue
        if p[0] == "TL" and len(p) >= 3:
            try:
                tl.append((int(p[1]), int(p[2])))
            except ValueError:
                pass
        elif p[0] == "META" and len(p) == 4:
            status, exit_code, digest = int(p[1]), int(p[2]), p[3]
        elif p[0] == "BYTES" and len(p) >= 4:
            total = int(p[1])
            start = int(p[2])
            end = int(p[3])
            first = int(p[4]) if len(p) > 4 else 0
    dur = max(1, end - start)
    avg = total * 8 / 1024.0 / (dur / 1000.0) if total else 0.0
    # 稳态：丢掉开头 max(1.5 s, 25%)，避开令牌桶突发与 TCP 慢启动
    warm = max(1500, int(dur * 0.25))
    base = None
    for t, sz in tl:
        if t - start >= warm:
            base = (t, sz)
            break
    if base and end > base[0] + 500:
        steady = (total - base[1]) * 8 / 1024.0 / ((end - base[0]) / 1000.0)
        steady_ms = end - base[0]
        steady_pts = sum(1 for t, _ in tl if t >= base[0])
    else:
        steady, steady_ms, steady_pts = None, 0, 0
    # 起始 200 ms 的瞬时速率（突发额度证据）
    burst = None
    for t, sz in tl:
        if t - start >= 200:
            burst = sz * 8 / 1024.0 / ((t - start) / 1000.0)
            break
    # 每两个采样点之间的瞬时速率，用来看抖动/卡顿
    inst = []
    for (t0_, s0), (t1_, s1) in zip(tl, tl[1:]):
        if t1_ > t0_ and s1 >= s0:
            inst.append(s1 - s0)
    return {
        "http_status": status, "exit_code": exit_code, "sha256": digest,
        "complete": status in (200, 206) and exit_code == 0 and total == nbytes
                    and bool(re.fullmatch(r"[0-9a-f]{64}", digest)),
        "bytes": total, "dur_ms": dur, "wall_ms": wall_ms,
        "avg_kbps": round(avg, 1),
        "steady_kbps": round(steady, 1) if steady is not None else None,
        "steady_ms": steady_ms, "steady_points": steady_pts,
        "burst_200ms_kbps": round(burst, 1) if burst else None,
        "first_byte_ms": (first - start) if (first and start) else None,
        "timeline": [[t - start, sz] for t, sz in tl][:400],
        "inst_samples": len(inst),
        "raw_exit": (raw or "").strip().splitlines()[-1:] or [],
    }


def pull_sha(tag):
    """把设备上的正文样本拉回 PC 后算 sha256。tag 是字符串，
    不能复用 T.pull_body（它的 %d 只接受数字）。"""
    remote = "/data/local/tmp/wn_param_%s.bin" % tag
    local = os.path.join(OUTDIR, "_pull_%s.bin" % tag)
    os.makedirs(OUTDIR, exist_ok=True)
    subprocess.run([T.ADB, "pull", remote, local], capture_output=True, timeout=180)
    if not os.path.exists(local):
        return None, 0
    raw = open(local, "rb").read()
    try:
        os.remove(local)
    except OSError:
        pass
    body = raw                     # 新探针文件只含正文，响应头单独保存
    return hashlib.sha256(body).hexdigest(), len(body)


def stats_of(vals):
    v = [x for x in vals if x is not None]
    if not v:
        return {"n": 0}
    if B is not None:
        s = B.stats(v)
        return {k: (round(s[k], 2) if isinstance(s.get(k), float) else s.get(k))
                for k in ("n", "median", "min", "max", "stdev", "cv_pct",
                          "sem", "ci95_low", "ci95_high") if k in s}
    return {"n": len(v), "median": round(statistics.median(v), 2),
            "min": round(min(v), 2), "max": round(max(v), 2)}


def dump(name, obj):
    os.makedirs(OUTDIR, exist_ok=True)
    p = os.path.join(OUTDIR, name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    print("写入 " + p, flush=True)


def rec(rows, name, ok, detail=""):
    rows.append({"case": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ("  | " + detail if detail else ""),
          flush=True)


# ---------------------------------------------------------------- cfg
SPEC_PATH = os.path.join(HERE, "..", "spec", "spec.json")
FIELDS = ("down_kbps", "up_kbps", "latency_up_ms", "latency_down_ms",
          "jitter_ms", "loss_pct", "stall_ms", "disconnect_pct",
          "timeout_pct", "dns_fail_pct")


def api_raw(path, data=None):
    """返回 (HTTP 状态码, 解析后的 body)。非法输入要看状态码，不能用吞异常的封装。"""
    import urllib.error
    import urllib.request as U
    body = json.dumps(data).encode() if data is not None else None
    req = U.Request("http://127.0.0.1:18899" + path, data=body,
                    method=("POST" if body else "GET"))
    op = U.build_opener(U.ProxyHandler({}))
    try:
        with op.open(req, timeout=12) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return -1, {"error": str(e)}
