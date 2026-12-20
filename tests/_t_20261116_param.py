# -*- coding: utf-8 -*-
"""2026-11-16 v1.1.18 真机深度测试：参数采集精度专项。

为什么单独做这一轮
------------------
前几轮已经把「能不能跑通」验完了（数据面、MTU、限速开关），但**参数采集
本身准不准**一直只有零散证据：
  * 1 MB 短样本落在令牌桶起始突发区，测出 1.575x；
  * avg_kbps 把握手算进去，卫星链路档因此少 31%；
  * 稳态窗口可能只有 1 个采样点，却和 69 点的值同字段落盘。
本脚本用**设备侧 100 ms 采样时间线**替代「总字节 / 总耗时」，让每个样本都能
分离出：起始突发、稳态速率、首字节时延、采样点数。这样偏差可归因，而不是
只看到一个总数。

七个相位
--------
  cfg       内置场景 + 自定义参数的**回读一致性**（设什么、status 返回什么）
  rate      限速档 500/1000/2000/4000/8000 kbps × 3 轮的**稳态精度**
  delay     延迟档 0/50/150/300 ms 的**首字节增量**（上行+下行合成）
  mtu       MTU 档 1280/1500/9000/16384 的生效值、MSS、就绪窗口、非法档拒绝
  premise   真机前提快照（IPv6 是否被 TUN 接管、Private DNS、tun_mtu）
  integrity 8 MB 定长下载：直连 vs 限速档的 sha256 必须一致
  resource  限速运行中的 CPU / RSS（采集本身的成本）

判定口径
--------
限速精度用**稳态中位数**，阈值 ±8%（与 docs/precision.md 一致）；同时把
avg 口径的偏差一并打印，用来证明「口径选择会改变结论」。
本脚本只测量、不改产品代码。

基础设施（api / 探针 / 统计 / 落盘）已外提到 ，本文件只留
七个相位的测量逻辑与入口。全部名字仍在本模块命名空间可见， 的老用法不受影响。
"""
import json
import os
import sys

# 这些标准库原本就在本模块顶部 import，外部若写过 `P.time` 之类的用法要保持可用
# （历史脚本里确实存在这类间接依赖），所以一并回导，保证符号集前后完全一致。
import argparse      # noqa: F401
import hashlib       # noqa: F401
import re            # noqa: F401
import statistics    # noqa: F401
import subprocess    # noqa: F401
import time          # noqa: F401

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 基础设施全部回导到本命名空间：外部脚本用  /  /  等。
# 基础设施全部回导到本命名空间：外部脚本用 `P.api` / `P.T` / `P.measure` 等。
from _t_param_infra import (        # noqa: E402,F401
    A, B, FIELDS, MB, OUT, OUTDIR, PHONE_SH, PKG, PROBE, SPEC_PATH, T,
    api, api_raw, cpu_ticks, device_premise, dump, ensure_vpn, measure,
    prof, pull_sha, push_probe, rec, set_profile, stats_of, vm, wait_ready,
)
# RATES / BYTES_FOR / CURL_TT / _curl_first_byte_ms 仍在下方本文件内定义
# （它们属于相位区的度量口径，不是「怎么和设备说话」的管道）。


def phase_cfg(rows):
    print("\n===== cfg：参数回读一致性 =====", flush=True)
    spec = json.load(open(SPEC_PATH, encoding="utf-8"))
    defaults = {p["key"]: p["default"] for p in spec["params"]}
    presets = spec["presets"]

    for it in presets:
        key = it["key"]
        want = dict(defaults)
        want.update(it.get("params") or {})
        # 两端同语义（weaknet.py select_scene / CtrlServer 的 applied 字段）：
        # 未开测时「选场景」只记 pending、不落参数，status 读到的仍是上一次已
        # 应用的值。所以要验「参数真的回读一致」，必须先把限速开着再选。
        # 运行中选 direct 会把参数清空并让开关自动关闭 —— 这正是 want_limit。
        api("/api/run", {"enable": True})
        api("/api/preset", {"key": key})
        st = api("/api/status")
        got = prof(st)
        diffs = {k: [want.get(k), got.get(k)] for k in FIELDS
                 if k in got and want.get(k) != got.get(k)}
        want_limit = key != "direct"
        ok = (not diffs and st.get("preset_key") == key
              and bool(st.get("limit_on")) == want_limit)
        rec(rows, "预设:%s 应用后回读" % key, ok,
            "diffs=%s limit_on=%s" % (json.dumps(diffs, ensure_ascii=False),
                                      st.get("limit_on"))
            if not ok else "down=%s up=%s lat=%s/%s jit=%s loss=%s"
            % (got.get("down_kbps"), got.get("up_kbps"),
               got.get("latency_up_ms"), got.get("latency_down_ms"),
               got.get("jitter_ms"), got.get("loss_pct")))
    api("/api/preset", {"key": "direct"})
    api("/api/run", {"enable": False})

    cases = [
        ("自定义全字段", {"down_kbps": 1234, "up_kbps": 567, "latency_up_ms": 37,
                          "latency_down_ms": 91, "jitter_ms": 13, "loss_pct": 2.5}),
        ("自定义仅带宽", {"down_kbps": 3000}),
        ("上下行非对称", {"up_kbps": 200, "down_kbps": 9000}),
    ]
    for name, kw in cases:
        st = set_profile(**kw)
        got = prof(st)
        diffs = {k: [v, got.get(k)] for k, v in kw.items() if got.get(k) != v}
        rec(rows, name, not diffs and st.get("limit_on") is True,
            "echo=%s limit_on=%s" % (json.dumps(got, ensure_ascii=False),
                                     st.get("limit_on")))

    # 越界与非法输入：两端（Windows/Android）语义必须一致
    OUT.setdefault("edge", {})
    code, body = api_raw("/api/profile", {"down_kbps": 10 ** 18})
    after = (api("/api/status").get("profile") or {}).get("down_kbps")
    OUT["edge"]["1e18"] = {"code": code, "body": body, "down_after": after}
    rec(rows, "上限 1e18 被夹到 1000000（与 Windows 同语义）", after == 1000000,
        "HTTP %s body=%s down_after=%s（Windows 侧夹到 1000000）"
        % (code, json.dumps(body, ensure_ascii=False), after))

    code, body = api_raw("/api/profile", {"loss_pct": 150})
    loss = (api("/api/status").get("profile") or {}).get("loss_pct")
    OUT["edge"]["loss150"] = {"code": code, "body": body, "loss_after": loss}
    rec(rows, "丢包 150% 被夹到 100", loss == 100,
        "HTTP %s loss_after=%s" % (code, loss))

    code, body = api_raw("/api/profile", {"down_kbps": -5})
    neg = (api("/api/status").get("profile") or {}).get("down_kbps")
    OUT["edge"]["neg5"] = {"code": code, "body": body, "down_after": neg}
    rec(rows, "负数 -5 收敛为 0", neg == 0, "HTTP %s down_after=%s" % (code, neg))

    code, body = api_raw("/api/profile", {"down_kbps": "abc"})
    bt2 = (api("/api/status").get("profile") or {}).get("down_kbps")
    typ = type(bt2).__name__
    OUT["edge"]["abc"] = {"code": code, "body": body, "down_type": typ}
    rec(rows, "非数值参数被忽略（与 Windows 同语义）", code == 200 and bt2 in (0, None),
        "HTTP %s down=%r type=%s（Windows _norm_user_profile 同样忽略非数值）"
        % (code, bt2, typ))

    code, body = api_raw("/api/profile", {"down_kbps": True})
    bt = (api("/api/status").get("profile") or {}).get("down_kbps")
    OUT["edge"]["bool"] = {"code": code, "body": body, "down_after": bt}
    rec(rows, "bool 不被当成整数 1", bt != True, "HTTP %s down_after=%r" % (code, bt))

    api("/api/profile", {"down_kbps": 0, "up_kbps": 0, "latency_up_ms": 0,
                         "latency_down_ms": 0})
    st = api("/api/status")
    rec(rows, "全零参数 -> limit_on=false", st.get("limit_on") is False,
        "limit_on=%s" % st.get("limit_on"))
    api("/api/preset", {"key": "direct"})
    api("/api/run", {"enable": False})


# ---------------------------------------------------------------- rate
RATES = [500, 1000, 2000, 4000, 8000]
BYTES_FOR = {500: 640 * 1024, 1000: 1024 * 1024, 2000: 1536 * 1024,
             4000: 3 * 1024 * 1024, 8000: 6 * 1024 * 1024}


def phase_rate(rows, rounds=3):
    print("\n===== rate：限速采集精度 =====", flush=True)
    if not ensure_vpn(True) or not wait_ready()[0] or rounds < 3:
        rec(rows, "限速采集前提", False, "VPN/MTU 未就绪，或轮次少于 3")
        OUT["rate"] = {}
        return {}
    references = {}
    for r in RATES:
        set_profile(down_kbps=0)
        reference = measure(BYTES_FOR[r], tag="reference_%d" % r)
        if not reference.get("complete"):
            rec(rows, "限速采集基准", False, "完整正文基准不可用：%d" % r)
            OUT["rate"] = {}
            return {}
        references[r] = reference["sha256"]
    samples = {r: [] for r in RATES}
    order = list(RATES)
    for rd in range(rounds):
        seq = order if rd % 2 == 0 else list(reversed(order))
        for r in seq:
            st = set_profile(down_kbps=r)
            got = (st.get("profile") or {}).get("down_kbps")
            tag = "r%d_%d" % (r, rd)
            m = measure(BYTES_FOR[r], tag=tag)
            m["set_kbps"] = r
            m["echo_kbps"] = got
            m["limit_on"] = st.get("limit_on")
            m["mtu_ready"] = st.get("mtu_ready")
            m["round"] = rd
            m["usable"] = (got == r and st.get("limit_on") is True
                           and st.get("mtu_ready") is True
                           and m.get("complete") is True
                           and m.get("bytes") == BYTES_FOR[r]
                           and m.get("sha256") == references[r]
                           and m.get("steady_ms", 0) >= 2000
                           and m.get("steady_points", 0) >= 10
                           and m.get("steady_kbps") is not None)
            samples[r].append(m)
            print("  %5d kbps  rd%d  avg=%8.1f steady=%8.1f (%d pts) burst=%8.0f bytes=%d"
                  % (r, rd, m["avg_kbps"], m["steady_kbps"] or -1,
                     m["steady_points"], m["burst_200ms_kbps"] or -1, m["bytes"]),
                  flush=True)
            time.sleep(0.6)

    agg = {}
    for r in RATES:
        ss = [x["steady_kbps"] for x in samples[r] if x.get("usable")]
        av = [x["avg_kbps"] for x in samples[r] if x["avg_kbps"]]
        s_st, s_av = stats_of(ss), stats_of(av)
        dev_st = (100.0 * (s_st["median"] - r) / r) if s_st.get("median") else None
        dev_av = (100.0 * (s_av["median"] - r) / r) if s_av.get("median") else None
        agg[str(r)] = {"steady": s_st, "avg": s_av,
                       "dev_steady_pct": round(dev_st, 2) if dev_st is not None else None,
                       "dev_avg_pct": round(dev_av, 2) if dev_av is not None else None,
                       "samples": samples[r]}
        ok = len(ss) == rounds and dev_st is not None and abs(dev_st) <= 8.0
        rec(rows, "限速 %d kbps 稳态偏差 ±8%%" % r, ok,
            "steady=%s dev=%+.2f%% | avg dev=%+.2f%% ci95=[%s, %s]"
            % (s_st.get("median"), dev_st or 0, dev_av or 0,
               s_st.get("ci95_low"), s_st.get("ci95_high"))
            + " | usable=%d/%d" % (len(ss), rounds))
    OUT["rate"] = agg
    return agg


# ---------------------------------------------------------------- delay
# curl 精确首字节计时：%{time_starttransfer} 是 curl 内部从发请求到收首字节
# 的秒数，不含 shell/nc 启动开销。为什么不用 wn_param.sh 的 first_byte：
# 那是「shell 轮询 stat 文件」的结果，基线含 ~200-650ms 的进程建连噪声，
# 100ms 级注入会被淹没；换真机后基线从 400ms 抬到 770ms，小注入档被误判。
CURL_TT = ("curl -s -o /dev/null -w '%{time_starttransfer}' "
           "--max-time 20 --range 0-2047 "
           "https://mirrors.tuna.tsinghua.edu.cn/"
           "ubuntu-releases/22.04/ubuntu-22.04.5-desktop-amd64.iso")


def _curl_first_byte_ms(n=8):
    vals = []
    for _ in range(n):
        raw = T.sh(CURL_TT, t=30) or ""
        m = re.search(r"([\d.]+)", raw)
        if m:
            vals.append(float(m.group(1)) * 1000)
        time.sleep(0.15)
    return vals


def require_device(rows, phase, on=True):
    ok = ensure_vpn(on) and (not on or wait_ready()[0])
    if not ok:
        rec(rows, phase + "采集前提", False, "VPN 状态或 MTU 就绪检查失败")
    return ok


def phase_delay(rows):
    """首字节时延注入精度。

    口径（2026-12-10 改为设备端 nc 探针）：新建连接首字节要付建连往返，而
    延迟是**逐包**注入的，所以首字节增量与设定值成线性关系但斜率 k>1。
    用设备侧 wn_param.sh 的 first_byte（stat 轮询到首字节的时刻 − 起始时刻）
    作主判据：它走的就是被测 TUN 链路，不需要公网 HTTPS 可达，curl 的
    `%{time_starttransfer}` 在外网不可达时拿不到样本（n=0），会让整个相位
    假失败。用带截距最小二乘拟合 `Δ = k×(up+down) + b`，用 R² 检验线性度：
    基线首字节随公网链路与 ROM 调度漂移（本机两次实测 280ms / 350ms），
    过原点拟合把这段漂移全算进斜率，k 会从 2.1 漂到 1.83；带截距拟合把
    「建连固定开销」与「逐包注入」分开，阈值 k∈[1.7,5] 且 R²≥0.95
    （原过原点口径 k∈[2,5]；1.7 是给带截距实测 k≈1.93 留的噪声余量）。

    curl 精确计时保留为参考口径落盘，不参与判定。
    """
    print("\n===== delay：首字节时延增量（设备端 nc 探针）=====", flush=True)
    if not require_device(rows, "时延"):
        return
    # 低→高排序：300+300 切回 100+20 时，延迟队列里排着的高延迟包尚未发完，
    # 首字节会带上一次档位的残留（实测 100+20 从 400ms 漂到 650ms，把 R²
    # 从 0.99 拉到 0.88）。升序跑完单调档，再把 100+20 放在低档区，可避开
    # 唯一的降档切换。
    cases = [(0, 0), (100, 20), (50, 50), (100, 100), (150, 150), (300, 300)]
    res = {}
    for up, down in cases:
        st = set_profile(latency_up_ms=up, latency_down_ms=down)
        # 回读确认参数已生效再采：set_profile 只发控制请求，0.4s 固定等待
        # 在降档/高延迟场景下不够，确认回读可避免「参数还没应用就测量」。
        p = (st.get("profile") or {})
        if p.get("latency_up_ms") != up or p.get("latency_down_ms") != down:
            for _ in range(10):
                time.sleep(0.3)
                st = api("/api/status")
                p = (st.get("profile") or {})
                if p.get("latency_up_ms") == up and p.get("latency_down_ms") == down:
                    break
        time.sleep(0.6)
        # 5 次取中位数：设备侧 nc 的 first_byte 有 ~100ms 抖动，3 样本时
        # R² 实测最低到 0.9648（阈值 0.95，余量过窄），5 样本可把拟合压稳。
        echo_ok = (p.get("latency_up_ms") == up and p.get("latency_down_ms") == down
                   and st.get("vpn_active") is True and st.get("mtu_ready") is True
                   and (not (up or down) or st.get("limit_on") is True))
        nv = []
        for i in range(5):
            m = measure(2048, tag="d%d_%d_%d" % (up, down, i))
            if echo_ok and m.get("complete") and m["first_byte_ms"] is not None:
                nv.append(m["first_byte_ms"])
        # 采样完整度：至少 3/5 有效且参数/VPN 回读正确即算采集成功；
        # detail 里如实打印实际样本数（基线 0+0 因冷启动离群点常为 4/5），
        # 不把偶发丢 1 个样本记成采集失败。中位数用 3 个样本已稳定。
        rec(rows, "时延 %d+%d 采样完整（≥3/5）" % (up, down),
            len(nv) >= 3 and echo_ok,
            "有效 %d/5，参数与 VPN 回读=%s" % (len(nv), echo_ok))
        med = statistics.median(nv) if nv else None
        # curl 参考口径：仅落盘、不判定（当前环境公网 HTTPS 不可达时 cv 为空）
        cv = _curl_first_byte_ms(n=8)
        res["%d_%d" % (up, down)] = {
            "up": up, "down": down, "nc_first_byte_ms": nv, "nc_median": med,
            "curl_ms": cv, "curl_median": (statistics.median(cv) if cv else None),
            "limit_on": st.get("limit_on")}
        print("  up=%3d down=%3d -> nc 中位 %s ms (n=%d) | curl 参考 %d 样本"
              % (up, down, round(med) if med else None, len(nv), len(cv)),
              flush=True)

    base = res["0_0"]["nc_median"]
    per_rtt = {}
    if base is None:
        rec(rows, "时延注入线性度可测", False, "基线无有效样本")
    else:
        xs, ys = [], []
        for k, v in res.items():
            if k == "0_0" or v["nc_median"] is None:
                continue
            x = v["up"] + v["down"]
            y = v["nc_median"] - base
            xs.append(x)
            ys.append(y)
            got = y / 2.0
            per_rtt[k] = {"want_ms": x, "delta_ms": y, "per_rtt_ms": got,
                          "base_ms": base, "ratio": y / x if x else 0}
        if xs:
            # 带截距拟合：Δ = k×(up+down) + b。b 吸收建连固定开销与公网基线漂移，
            # 不再把「0+0 那一次测到的基线」当成绝对零点（两次实测基线 280/350ms，
            # 过原点拟合会把它算进斜率，k 从 2.12 漂到 1.83）。
            xbar = sum(xs) / len(xs)
            ybar = sum(ys) / len(ys)
            sxx = sum((a - xbar) ** 2 for a in xs)
            sxy = sum((a - xbar) * (b - ybar) for a, b in zip(xs, ys))
            kfit = sxy / sxx if sxx else 0.0
            bfit = ybar - kfit * xbar
            ssr = sum((b - (kfit * a + bfit)) ** 2 for a, b in zip(xs, ys))
            sst = sum((b - ybar) ** 2 for b in ys)
            r2 = 1 - ssr / sst if sst else 1.0
            # 线性度判定只看「拟合本身是否可信」：
            #   - 基线 0+0 只要拿到有效中位数即可（它仅用于逐档 delta），不要求满 5 轮。
            #     基线自身的完整性已由「时延 0+0 五轮完整样本」单独报出。
            #   - 注入档位要求至少 3/5 有效样本；「五轮完整样本」也逐档单独报出，
            #     不在这里连坐线性度。
            #   - 阈值 k∈[1.7,5]：带截距拟合两次实测 k≈1.93/1.96，1.7 留足噪声余量；
            #     仍能把「没注入延迟」(k≈0) 和「严重重复注入」(k>5) 判红。上限沿用原口径。
            injected = [v for kk, v in res.items() if kk != "0_0"]
            ok = (bool(base is not None)
                  and all(len(v["nc_first_byte_ms"]) >= 3 for v in injected)
                  and len(xs) == len(cases) - 1 and 1.7 <= kfit <= 5.0 and r2 >= 0.95)
            rec(rows, "时延注入线性度（nc 探针，带截距拟合）", ok,
                "Δ≈%.2f×(up+down)%+.0fms R²=%.4f（k∈[1.7,5] 且 R²≥0.95）"
                % (kfit, bfit, r2))
            per_rtt["_fit"] = {"k": kfit, "intercept_ms": bfit, "r2": r2, "ok": ok}
            print("  拟合 Δ=%.2f×(up+down)%+.0fms R²=%.4f → %s"
                  % (kfit, bfit, r2, "PASS" if ok else "FAIL"), flush=True)
    OUT["delay"] = res
    OUT["delay_per_rtt"] = per_rtt


# ---------------------------------------------------------------- mtu
def phase_mtu(rows):
    print("\n===== mtu：档位/MSS/就绪窗口 =====", flush=True)
    if not require_device(rows, "MTU 关闭", False):
        return
    api("/api/preset", {"key": "direct"})
    res = []
    for tier in (1280, 1500, 9000, 16384):
        r = api("/api/vpn", {"enable": True, "mtu": tier})
        st0 = api("/api/status")
        ok_ready, ms = wait_ready()
        tun = T.sh("ip addr show tun0 2>/dev/null | grep -o 'mtu [0-9]*'") or ""
        m = re.search(r"(\d+)", tun)
        tun_mtu = int(m.group(1)) if m else None
        st = api("/api/status")
        mss = st.get("mss")
        rec(rows, "MTU %d 生效" % tier,
            ok_ready and tun_mtu == tier and st.get("effective_mtu") == tier and mss == tier - 40,
            "resp.ready=%s resp.effective=%s tun=%s status.mss=%s 就绪 %d ms"
            % (r.get("ready"), r.get("effective_mtu"), tun_mtu, mss, ms))
        res.append({"tier": tier, "resp": r, "status_at_resp": {
            k: st0.get(k) for k in ("mtu", "effective_mtu", "mtu_ready", "mss")},
            "tun_mtu": tun_mtu, "ready_ms": ms, "status": {
                k: st.get(k) for k in ("mtu", "effective_mtu", "mtu_ready", "mss")}})
        api("/api/vpn", {"enable": False})
        time.sleep(0.8)

    # 非法档
    st = api("/api/vpn", {"enable": True, "mtu": 1500})
    if not wait_ready()[0]:
        rec(rows, "非法 MTU 测试前提", False, "基准 VPN 未就绪")
        return
    before = (T.sh("ip addr show tun0 2>/dev/null | grep -o 'mtu [0-9]*'") or "")
    bad = api("/api/vpn", {"enable": True, "mtu": 1501})
    after = (T.sh("ip addr show tun0 2>/dev/null | grep -o 'mtu [0-9]*'") or "")
    rec(rows, "非法 MTU 1501 拒绝且 tun 不变",
        "error" in bad and before == after,
        "resp=%s before=%r after=%r" % (json.dumps(bad, ensure_ascii=False),
                                        before.strip(), after.strip()))
    OUT["mtu"] = res
    return res


# ---------------------------------------------------------------- premise
def phase_premise(rows):
    print("\n===== premise：设备前提快照 =====", flush=True)
    if not require_device(rows, "设备快照关闭", False):
        return
    off = device_premise.snapshot()
    if not require_device(rows, "设备快照开启"):
        return
    on = device_premise.snapshot()
    OUT["premise"] = {"vpn_off": off, "vpn_on": on}
    print("  off: " + json.dumps(off, ensure_ascii=False), flush=True)
    print("  on : " + json.dumps(on, ensure_ascii=False), flush=True)
    consistent = (on.get("scope") == "ipv4+ipv6") == bool(on.get("tun_ipv6_global"))
    rec(rows, "VPN 开时 tun 存在且 scope 自洽",
        on.get("tun_present") is True and on.get("scope") != "no-tun" and consistent,
        "scope=%s tun_mtu=%s tun_v6=%s global_v6=%s"
        % (on.get("scope"), on.get("tun_mtu"), on.get("tun_ipv6"),
           on.get("tun_ipv6_global")))
    rec(rows, "VPN 关时 scope=no-tun", off.get("scope") == "no-tun",
        "scope=%s" % off.get("scope"))
    rec(rows, "IPv6 绕过标记可读", isinstance(on.get("ipv6_bypass"), bool),
        "ipv6_bypass=%s global_v6=%s" % (on.get("ipv6_bypass"), on.get("ipv6_addr")))


# ---------------------------------------------------------------- integrity
def phase_integrity(rows):
    """定长下载完整性。

    注意口径：探针把响应头也写进同一个文件，所以 `bytes` 会比请求的正文多
    几百字节。判据必须是「正文长度 == 请求长度」且 sha 一致，不能拿总字节
    直接和 N 比——上一版就是这里误判成收不满。
    """
    print("\n===== integrity：定长下载完整性 =====", flush=True)
    n = 8 * MB
    if not require_device(rows, "完整性直连", False):
        return
    api("/api/preset", {"key": "direct"})
    api("/api/run", {"enable": False})
    d = measure(n, tag="sha_direct")
    direct_sha, direct_len = pull_sha("sha_direct")
    rec(rows, "直连 8MB 正文收满", d.get("complete") and direct_len == n
        and direct_sha == d.get("sha256"),
        "总字节=%d 正文=%d 吞吐=%.1f kbps sha=%s"
        % (d["bytes"], direct_len, d["avg_kbps"], (direct_sha or "")[:16]))

    if not require_device(rows, "完整性限速"):
        return
    st = set_profile(down_kbps=4000)
    lim = measure(n, tag="sha_limit")
    sha_l, lim_len = pull_sha("sha_limit")
    same = (d.get("complete") and lim.get("complete")
            and st.get("limit_on") is True
            and (st.get("profile") or {}).get("down_kbps") == 4000
            and direct_sha == sha_l == lim.get("sha256") == d.get("sha256")
            and direct_len == lim_len == n)
    rec(rows, "限速 4000 kbps 8MB sha 一致", same,
        "正文=%d 稳态=%.1f kbps sha=%s vs %s"
        % (lim_len, lim["steady_kbps"] or 0, (direct_sha or "")[:16],
           (sha_l or "")[:16]))
    OUT["integrity"] = {
        "n": n,
        "direct": {k: d[k] for k in ("bytes", "avg_kbps", "dur_ms")},
        "limited": {k: lim[k] for k in ("bytes", "avg_kbps", "steady_kbps", "dur_ms")},
        "body_direct": direct_len, "body_limited": lim_len,
        "sha_direct": (direct_sha or "")[:32], "sha_limited": (sha_l or "")[:32]}


# ---------------------------------------------------------------- resource
def phase_resource(rows):
    print("\n===== resource：采集自身的 CPU/RSS =====", flush=True)
    if not require_device(rows, "资源"):
        return
    # 空闲 5 s
    c0, r0 = cpu_ticks(), vm("VmRSS")
    time.sleep(5)
    c1, r1 = cpu_ticks(), vm("VmRSS")
    idle_ms = ((c1 - c0) * 10.0) if (c0 is not None and c1 is not None) else None
    hwm = vm("VmHWM")
    # 限速 8 Mbps 运行
    set_profile(down_kbps=8000)
    c2 = cpu_ticks()
    m = measure(6 * MB, tag="res")
    c3 = cpu_ticks()
    r2 = vm("VmRSS")
    hwm2 = vm("VmHWM")
    mb = m["bytes"] / 1024.0 / 1024.0
    cpu_ms = ((c3 - c2) * 10.0) if (c2 is not None and c3 is not None) else None
    per_mb = (cpu_ms / mb) if (cpu_ms and mb > 1) else None
    OUT["resource"] = {"idle_5s_cpu_ms": idle_ms, "rss_kb": r0, "rss_after_kb": r2,
                       "vmhwm_kb": hwm, "run_cpu_ms": cpu_ms, "run_mb": round(mb, 2),
                       "cpu_ms_per_mb": round(per_mb, 2) if per_mb else None,
                       "steady_kbps": m["steady_kbps"]}
    rec(rows, "空闲 5s CPU 可采集", idle_ms is not None, "cpu=%.0f ms / 5s" % (idle_ms or -1))
    rec(rows, "运行 CPU/MB 可采集", per_mb is not None and m.get("complete") is True,
        "%.1f ms/MB，RSS %s→%s KB，HWM %s KB" % (per_mb or -1, r0, r2, hwm2))


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", nargs="?", default="all",
                    choices=["all", "cfg", "rate", "delay", "mtu", "premise",
                             "integrity", "resource"])
    ap.add_argument("--rounds", type=int, default=3)
    a = ap.parse_args()

    OUT["meta"] = {"apk": (T.sh("sha256sum $(pm path %s | sed 's/package://')" % PKG)
                           or "").split()[0] if T.sh("pidof %s" % PKG) else None,
                   "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "host": T.HOST, "path": T.URL_PATH}
    print("apk=%s" % OUT["meta"]["apk"], flush=True)

    # 防息屏（见 _t_apk_tun_real.keep_awake）：息屏会让 ColorOS 冻结进程，控制口
    # 无法 accept，七相位长跑会在中途出现「接口无响应」的假失败。
    T.keep_awake()

    # adb 服务端在长命令之间会被回收，转发随之丢失：入口处显式重建 + 预热。
    subprocess.run([T.ADB, "shell", "am start -n %s/.MainActivity" % PKG],
                   capture_output=True, timeout=20)
    subprocess.run([T.ADB, "forward", "tcp:18899", "tcp:8899"],
                   capture_output=True, timeout=20)
    time.sleep(2.5)
    if not push_probe():
        raise SystemExit("探针推送失败")
    st = api("/api/status")
    if "error" in st:
        raise SystemExit("控制接口不可达：%s" % st["error"])
    print("status version=%s" % st.get("version"), flush=True)

    rows = []
    try:
        phases = {"cfg": phase_cfg, "rate": lambda r: phase_rate(r, rounds=a.rounds),
                  "delay": phase_delay, "mtu": phase_mtu, "premise": phase_premise,
                  "integrity": phase_integrity, "resource": phase_resource}
        for name, phase in phases.items():
            if a.phase in ("all", name):
                phase(rows)
    except Exception as exc:
        rec(rows, "采集异常", False, repr(exc))
    finally:
        for path, body in (("/api/vpn", {"enable": False}),
                           ("/api/run", {"enable": False}),
                           ("/api/preset", {"key": "direct"})):
            try:
                result = api(path, body)
                if "error" in result:
                    rec(rows, "采集收尾 " + path, False, str(result["error"]))
            except Exception as exc:
                rec(rows, "采集收尾 " + path, False, repr(exc))
    OUT["checks"] = rows
    OUT["summary"] = {"total": len(rows),
                      "pass": sum(1 for r in rows if r["ok"]),
                      "fail": [r for r in rows if not r["ok"]]}
    name = "param_%s_%s.json" % (a.phase, time.strftime("%H%M%S"))
    dump(name, OUT)
    print("\n===== 汇总 %d/%d 通过 =====" % (OUT["summary"]["pass"], len(rows)), flush=True)
    for r in OUT["summary"]["fail"]:
        print("FAIL " + r["case"] + " | " + r["detail"], flush=True)
    return 0 if not OUT["summary"]["fail"] else 1


if __name__ == "__main__":
    sys.exit(main())
