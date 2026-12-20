# -*- coding: utf-8 -*-
"""弱网轨迹录制与回放：把真实测过的场景/参数时间序列变成可复现调度。

为什么不是「录成内置组合」：`/api/combo` 的 steps 只能引用已保存预设的 key，
而真实轨迹里常含临时改过的任意参数。这里录的是参数快照序列，回放在每个
段落起点用 `/api/profile` 施加参数（与 GUI 自定义参数同一条校验路径），
再用 `/api/run` 开关限速。

不引入鉴权、不自动开启系统代理；回放只打用户显式给出的控制口。
"""
import argparse
import json
import sys
import time
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8899/api/status"


class TraceError(Exception):
    pass


def _post(url, path, payload, timeout=5):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + path, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _get(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise TraceError("快照不是 JSON 对象")
    return data


def take_sample(snap, elapsed_ms):
    """从状态快照取可复现的最小样本；不存事件全文，避免把 IP 写进轨迹文件。"""
    sess = snap.get("session") if isinstance(snap.get("session"), dict) else {}
    prof = snap.get("profile") if isinstance(snap.get("profile"), dict) else {}
    faults = sess.get("faults") if isinstance(sess.get("faults"), dict) else {}
    return {
        "at_ms": int(elapsed_ms),
        "captured_at": snap.get("captured_at"),
        "preset_key": snap.get("preset_key") or "",
        "profile": dict(prof),
        "limit_on": bool(snap.get("limit_on")),
        "total": sess.get("total", 0), "up": sess.get("up", 0),
        "down": sess.get("down", 0), "faults": {k: v for k, v in faults.items() if v},
        "spec_hash": snap.get("spec_hash"),
    }


def group_segments(samples):
    """把相邻的同参数样本合成一段；参数没变就不该在回放里反复下发。"""
    out = []
    for s in samples:
        ident = (s.get("preset_key"), json.dumps(s.get("profile") or {}, sort_keys=True,
                                                 ensure_ascii=False), bool(s.get("limit_on")))
        if out and out[-1]["_ident"] == ident:
            out[-1]["end_ms"] = s["at_ms"]
            continue
        out.append({"_ident": ident, "start_ms": s["at_ms"], "end_ms": s["at_ms"],
                    "preset_key": s.get("preset_key"), "profile": dict(s.get("profile") or {}),
                    "limit_on": bool(s.get("limit_on"))})
    for seg in out:
        seg.pop("_ident", None)
    return out


def _seg_ms(seg, key):
    try:
        return int(seg.get(key, 0))
    except (TypeError, ValueError, OverflowError):
        raise TraceError("轨迹段落的 %s 必须是整数毫秒" % key) from None


def build_schedule(trace):
    """轨迹 → 调度：段落起点下发参数+限速，末尾恢复直连。"""
    segs = trace.get("segments") if isinstance(trace, dict) else None
    if not isinstance(segs, list) or not segs:
        raise TraceError("轨迹里没有可回放的段落")
    actions = []
    for seg in segs:
        if not isinstance(seg, dict):
            raise TraceError("轨迹段落必须是对象")
        prof = seg.get("profile")
        if prof is not None and not isinstance(prof, dict):
            raise TraceError("轨迹段落的 profile 必须是对象")
        at = _seg_ms(seg, "start_ms")
        actions.append({"at_ms": at, "path": "/api/profile",
                        "payload": dict(prof or {})})
        actions.append({"at_ms": at, "path": "/api/run",
                        "payload": {"enable": bool(seg.get("limit_on"))}})
    end = max(_seg_ms(s, "end_ms") for s in segs)
    actions.append({"at_ms": end, "path": "/api/stop", "payload": {}})
    return actions


def record(url, duration, interval, out_path, timeout=5, fetcher=None, sleeper=None):
    if duration < 0:
        raise TraceError("duration 不能为负")
    if interval <= 0:
        raise TraceError("interval 必须大于 0")
    fetch = fetcher or (lambda u: _get(u, timeout))
    sleep = sleeper or time.sleep
    started = time.monotonic()
    samples = []
    while True:
        elapsed = int((time.monotonic() - started) * 1000)
        samples.append(take_sample(fetch(url), elapsed))
        if elapsed >= duration * 1000:
            break
        sleep(min(interval, (duration * 1000 - elapsed) / 1000.0))
    trace = {"schema": 1, "source": url, "started_at": int(time.time()),
             "duration_s": duration, "interval_s": interval,
             "samples": samples, "segments": group_segments(samples)}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(trace, f, ensure_ascii=False, indent=2)
    return trace


def replay(actions, url, timeout=5, poster=None, sleeper=None):
    post = poster or (lambda p, b: _post(url, p, b, timeout))
    sleep = sleeper or time.sleep
    start = time.monotonic()
    for act in actions:
        wait = act["at_ms"] / 1000.0 - (time.monotonic() - start)
        if wait > 0:
            sleep(wait)
        post(act["path"], act["payload"])
    return len(actions)


def main(argv=None):
    ap = argparse.ArgumentParser(description="弱网轨迹录制与回放")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("record", help="轮询控制口录制轨迹")
    r.add_argument("--url", default=DEFAULT_URL)
    r.add_argument("--duration", type=float, default=60)
    r.add_argument("--interval", type=float, default=1)
    r.add_argument("--out", required=True)
    r.add_argument("--timeout", type=float, default=5)
    p = sub.add_parser("plan", help="把轨迹转成调度 JSON（不执行）")
    p.add_argument("--trace", required=True)
    p.add_argument("--out", help="不写则打印到 stdout")
    p = sub.add_parser("replay", help="按轨迹调度回放（真实下发控制口）")
    p.add_argument("--trace", required=True)
    p.add_argument("--url", default=DEFAULT_URL)
    p.add_argument("--timeout", type=float, default=5)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "record":
            trace = record(args.url, args.duration, args.interval, args.out, args.timeout)
            print("录制完成：%d 样本 / %d 段 → %s"
                  % (len(trace["samples"]), len(trace["segments"]), args.out))
        elif args.cmd == "plan":
            with open(args.trace, "r", encoding="utf-8") as f:
                actions = build_schedule(json.load(f))
            text = json.dumps(actions, ensure_ascii=False, indent=2)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as f:
                    f.write(text)
                print("调度已写入 " + args.out)
            else:
                print(text)
        elif args.cmd == "replay":
            with open(args.trace, "r", encoding="utf-8") as f:
                actions = build_schedule(json.load(f))
            n = replay(actions, args.url, args.timeout)
            print("回放完成：%d 个控制动作" % n)
        else:
            ap.print_help()
            return 2
    except (OSError, ValueError, TraceError) as e:
        print("轨迹错误：" + str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
