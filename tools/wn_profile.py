# -*- coding: utf-8 -*-
"""网络画像反推：从真实测量的时延/吞吐/错误率，推荐可复现的 WeakNet 参数。

为什么能做、边界在哪
--------------------
`wn_trace` 录的是**参数快照**（施加了什么），本工具解决反面：给一组**真实网络
的测量结果**（被测 App / HAR 测出的 RTT、下载速率、错误率），反推一组最接近的
WeakNet 参数，让 CI 能复现同一类网络体验。

必须说清的两条边界（不粉饰）：
* 只能拟合 WeakNet 20 项参数里能从测量直接推出的维度：时延 / 抖动 / 带宽 / 丢包。
  损伤分布参数（`jitter_tail_pct` / `reorder_depth` / `loss_gap_len`）与断连/超时/
  拒连/DNS 故障比例**不自动拟合**，沿用所选预设原值，需要时手动调整；测不出的
  （TCP 拥塞算法、DNS 解析链路）不在范围。
* HAR 的 first-byte / total 时延里含**服务端处理时间**，不完全是网络时延。
  本工具把首包时延当作「RTT 上界」的近似，误差如实输出，让使用者判断可信度。

不联网、不写产品状态、不给控制口加门槛；输入是 JSON 文件，输出是参数 + 误差说明。

用法
----
    py -3 tools/wn_profile.py --measure app.json --out profile.json
    py -3 tools/wn_profile.py --har site.har --out profile.json   # 直接读 HAR
    py -3 tools/wn_profile.py --measure app.json --preset-only     # 只选内置场景

--out 的 JSON：params 是可直接下发 /api/profile 的扁平参数；config 是可直接交给
`wn_config import --file` 的 schema=1 模板（含 spec_hash，默认只校验）。

measure JSON 支持的键（缺哪个就只用剩下的拟合，并标注未拟合）：
    rtt_ms / latency_ms         网络往返时延（取其一）
    down_kbps / down_bps        下行吞吐
    up_kbps / up_bps            上行吞吐
    jitter_ms                   时延抖动
    loss_pct                    丢包率（0-100）
"""
import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wn_conf as C  # noqa: E402

# 拟合所用参数的量纲与上下界，直接取 spec 的 PARAM_MINS / PROF_LIMITS，
# 避免自己抄一份范围与 spec 漂移。
_FIT_KEYS = ("latency_down_ms", "latency_up_ms", "jitter_ms",
             "down_kbps", "up_kbps", "loss_pct")
# 参数类型取自 spec：int 型必须取整，否则 /api/profile 的归一化会与主端不一致
_PARAM_TYPES = {p["key"]: p.get("type") for p in C.PARAM_SPECS}


def _read_json(path, label):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ValueError("读取%s %s 失败：%s" % (label, path, e))
    if not isinstance(data, dict):
        raise ValueError("%s 必须是 JSON 对象：%s" % (label, path))
    return data


def normalize_measure(raw):
    """把各种测得的键名收敛到拟合用键；缺项标 None，非法值报错。

    速率支持 kbps 与 bps（bps / 1000），时延/抖动/丢包按毫秒与百分比原样取。
    """
    def num(v, key):
        if v is None:
            return None
        if isinstance(v, bool):
            raise ValueError("指标 %s 不是数值：%r" % (key, v))
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise ValueError("指标 %s 不是数值：%r" % (key, v))
        if not math.isfinite(x):
            raise ValueError("指标 %s 必须是有限数值：%r" % (key, v))
        if x < 0:
            raise ValueError("指标 %s 不能为负：%s" % (key, v))
        return x

    rtt = num(raw.get("rtt_ms", raw.get("latency_ms")), "rtt_ms")
    down = raw.get("down_kbps")
    if down is None and raw.get("down_bps") is not None:
        down = num(raw["down_bps"], "down_bps") / 1000.0
    up = raw.get("up_kbps")
    if up is None and raw.get("up_bps") is not None:
        up = num(raw["up_bps"], "up_bps") / 1000.0
    return {
        "rtt_ms": rtt,
        "down_kbps": num(down, "down_kbps"),
        "up_kbps": num(up, "up_kbps"),
        "jitter_ms": num(raw.get("jitter_ms"), "jitter_ms"),
        "loss_pct": num(raw.get("loss_pct"), "loss_pct"),
    }


def measure_from_har(path):
    """直接读 HAR：用 wn_har 的指标真源产出 measure（不自己解析 HAR）。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import wn_har as HAR
    try:
        entries = HAR.parse_har(path, redact=True)
    except HAR.HarError as e:
        # main 只捕获 ValueError/OSError；不转换会让坏 HAR 变成 traceback 而不是退出码 2
        raise ValueError(str(e)) from None
    m = HAR.metrics(entries)
    return {
        # 首包时延当作 RTT 上界近似（含服务端时间，误差由调用方标注）
        "rtt_ms": m["har_first_byte_ms"],
        "jitter_ms": max(0.0, m["har_total_p95_ms"] - m["har_total_p50_ms"]),
        "loss_pct": 0.0,   # HAR 的 4xx/5xx 是业务错误，不是网络丢包，不能当 loss
        "down_kbps": None,
        "up_kbps": None,
    }


def _clamp(key, value):
    lo = C.PARAM_MINS.get(key, 0)
    hi = C.PROF_LIMITS.get(key, None)
    v = max(lo, value)
    if hi is not None:
        v = min(v, hi)
    if _PARAM_TYPES.get(key) == "int":
        v = int(round(v))
    return v


def _distance(profile, measure):
    """加权相对误差：时延/带宽用对数尺度（跨数量级），丢包用绝对百分点。"""
    total = 0.0
    used = 0
    for key in _FIT_KEYS:
        target = measure.get(key)
        if target is None:
            continue
        actual = float(profile.get(key) or 0)
        if key == "loss_pct":
            d = abs(actual - target) / 10.0
        else:
            # 对数量纲：+1 表示差一个数量级；目标为 0 时用绝对差兜底
            import math
            a = math.log10(max(actual, 1.0))
            b = math.log10(max(target, 1.0))
            d = abs(a - b) if target >= 1 else abs(actual - target) / 10.0
        total += d
        used += 1
    return (total / used) if used else float("inf")


def infer(measure, preset_only=False):
    """从测量反推参数：选最接近的内置预设，再按需微调可拟合参数。

    返回 (result, warnings)。内置预设的 params 是 spec 真源，不另抄。
    """
    m = normalize_measure(measure)
    warnings = []
    fitted = [k for k in _FIT_KEYS if m.get(k) is not None]
    if not fitted:
        raise ValueError("测量里没有任何可拟合指标（rtt/down/up/jitter/loss）")

    # 1) 选最接近的内置预设（distance 越小越像）
    candidates = []
    for key in C.PRESETS:
        name, cat, params = C.PRESETS[key]
        candidates.append((_distance(params, m), key, name, params))
    candidates.sort()
    dist, key, name, params = candidates[0]

    # 2) 合成可复现 profile：以该预设为底，用测量值覆盖可拟合项
    prof = dict(params)
    if m["rtt_ms"] is not None:
        # 预设里上行/下行时延不等时按比例缩放，保持原场景的方向性
        base_up = float(params.get("latency_up_ms") or 0)
        base_down = float(params.get("latency_down_ms") or 0)
        base = base_up + base_down
        if base > 0:
            scale = m["rtt_ms"] / base
            prof["latency_up_ms"] = _clamp("latency_up_ms", base_up * scale)
            prof["latency_down_ms"] = _clamp("latency_down_ms", base_down * scale)
        else:
            prof["latency_down_ms"] = _clamp("latency_down_ms", m["rtt_ms"])
    for src_key, dst_key in (("down_kbps", "down_kbps"), ("up_kbps", "up_kbps"),
                             ("jitter_ms", "jitter_ms"), ("loss_pct", "loss_pct")):
        if m[src_key] is not None and not preset_only:
            prof[dst_key] = _clamp(dst_key, m[src_key])

    prof_name = "画像反推（基于 %s）" % name
    result = {
        "preset": key,
        "preset_name": name,
        "name": prof_name,
        # 扁平参数：直接 POST /api/profile（或 SDK set_profile(params, name)）。
        # 不能输出 {"name":..., "params":{...}} 嵌套——/api/profile 的归一化只认
        # 已知数值字段，嵌套结构会被静默丢弃、落成一份全 0 的「自定义」参数。
        "params": dict(prof),
        # 可直接交给 `wn_config import --file` 的 schema=1 模板（默认只校验）。
        "config": {
            "schema": 1,
            "spec_hash": C.SPEC_HASH,
            "presets": [{"name": prof_name, "profile": dict(prof)}],
            "combos": [],
        },
        "fit_keys": fitted,
        "distance": round(dist, 4),
        "spec_hash": C.SPEC_HASH,
    }
    if "rtt_ms" not in fitted:
        warnings.append("未提供 rtt_ms：时延未拟合")
    if m.get("loss_pct") is None:
        warnings.append("未提供 loss_pct：丢包按所选预设，不代表真实网络丢包")
    if m.get("down_kbps") is None:
        warnings.append("未提供吞吐：带宽按所选预设")
    warnings.append("HAR 首包时延含服务端处理时间，作为 RTT 近似；建议用端到端 RTT 测量校准")
    warnings.append("只拟合时延/抖动/带宽/丢包；拥塞/DNS 与损伤分布参数"
                    "（jitter_tail_pct/reorder_depth/loss_gap_len）不自动拟合，沿用所选预设")
    return result, warnings


def render(result, warnings):
    lines = ["网络画像反推：最接近内置场景「%s」（%s），拟合距离 %.4f"
             % (result["preset_name"], result["preset"], result["distance"]),
             "拟合指标：" + ", ".join(result["fit_keys"]),
             "",
             "推荐参数（直接 POST /api/profile，或 WeakNetClient.set_profile(params, name)）："]
    lines.append(json.dumps(dict(result["params"], name=result["name"]),
                            ensure_ascii=False, indent=2))
    lines.append("")
    lines.append("可导入配置：--out 输出里的 config 字段可直接给 `wn_config import --file`"
                 "（默认只校验，加 --apply 才下发）。")
    lines.append("")
    lines.append("注意：")
    for w in dict.fromkeys(warnings):  # 去重保序
        lines.append("  - " + w)
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="从真实测量反推可复现的 WeakNet 参数")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--measure", help="测量 JSON（rtt_ms/down_kbps/loss_pct 等）")
    src.add_argument("--har", help="HAR 文件（用 wn_har 的指标真源）")
    ap.add_argument("--out", help="写结果 JSON 到文件；不写则打印人类可读文本")
    ap.add_argument("--preset-only", action="store_true",
                    help="只用内置预设参数，不按测量微调")
    args = ap.parse_args(argv)
    try:
        raw = measure_from_har(args.har) if args.har else _read_json(args.measure, "测量文件")
        result, warnings = infer(raw, preset_only=args.preset_only)
    except (ValueError, OSError) as e:
        print("输入错误：" + str(e), file=sys.stderr)
        return 2
    if args.out:
        payload = dict(result)
        payload["warnings"] = list(dict.fromkeys(warnings))
        try:
            Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
        except OSError as e:
            print("写入失败：%s" % e, file=sys.stderr)
            return 2
        print("已写入 " + args.out)
    else:
        print(render(result, warnings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
