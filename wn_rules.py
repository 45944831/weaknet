# -*- coding: utf-8 -*-
"""按目标主机/端口施加差异化参数（P1-5）与连接级故障注入（P2-9）。

设计约束
--------
* 默认 `RULES=[]`：不改任何既有行为；只有显式 POST /api/rules 才生效。
* 不新增 spec 参数、不改 spec_hash —— 规则 profile 以全零参数（PARAM_DEFAULTS）
  为基底，只覆盖规则里写的键；连接级故障（状态码 / RST / 半开 / 慢响应体）
  由 `apply_faults` 在代理入口执行，不经过全局参数。
* 规则只影响新建立的连接（在 ConnCtx 出生时选定），中途改规则不追杀在途连接。
* 仅 PC 端支持；Android 端没有 /api/rules，跨端对拍需显式跳过。

匹配写法：精确主机 `example.com`、`*.example.com` 后缀、带端口 `example.com:443`。
优先级：精确主机 > 通配，带端口 > 不带端口，同档按声明顺序。

faults 写法（概率均为 0-100，缺省 100）
----------------------------------------
* `status`: `503` 或 `{"code": 503, "pct": 30}` —— 直接返回该 HTTP 状态码并关闭
* `rst`: `30` —— 按概率立即断开连接（不发任何响应）
* `half_open`: `30` 或 `{"pct": 30, "hang_ms": 60000}` —— 挂起后断开
* `slow_body`: `800` 或 `{"ms": 800, "pct": 50}` —— 响应体每块延迟 ms 毫秒
"""
import math
import random
from http.client import responses as _HTTP_REASONS

from wn_conf import PARAM_DEFAULTS, PARAM_MINS, PROF_LIMITS
from wn_data import abort_writer
from wn_scope import log_event, nap
from wn_state import G

RULES = []

_MAX_PCT = 100
_MAX_MS = 600000


def normalize_rule(raw):
    """校验并收敛一条规则；返回 (规则, 错误文本)。"""
    if not isinstance(raw, dict):
        return None, "规则不是对象"
    match = str(raw.get("match") or "").strip().lower()
    if not match:
        return None, "规则缺少 match"
    port = raw.get("port", None)
    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int):
            return None, "port 必须是整数"
        if not 1 <= port <= 65535:
            return None, "port 必须在 1-65535"
    if ":" in match:
        host_part, _, port_part = match.rpartition(":")
        if port_part.isdigit():
            if not host_part.strip():
                return None, "规则缺少 match"
            mport = int(port_part)
            if not 1 <= mport <= 65535:
                return None, "match 里的端口必须在 1-65535"
            if port is not None and port != mport:
                return None, "match 里的端口与 port 冲突"
    prof = raw.get("profile")
    if prof is None and raw.get("faults"):
        prof = {}
    if not isinstance(prof, dict):
        return None, "规则缺少 profile"
    faults_raw = raw.get("faults") or {}
    if not isinstance(faults_raw, dict):
        return None, "faults 必须是对象"
    if not prof and not faults_raw:
        return None, "规则缺少 profile"
    merged = dict(PARAM_DEFAULTS)
    for key, val in prof.items():
        if key not in PARAM_DEFAULTS:
            return None, "未知参数：" + str(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None, "参数 %s 必须是数字" % key
        if not math.isfinite(float(val)):
            return None, "参数 %s 必须是有限数字" % key
        lo = PARAM_MINS.get(key, 0)
        hi = PROF_LIMITS.get(key)
        if val < lo or (hi is not None and val > hi):
            return None, "参数 %s 超出范围（%s-%s）" % (key, lo, hi)
        merged[key] = val
    faults = {}
    for name, val in faults_raw.items():
        norm, err = _norm_fault(name, val)
        if err:
            return None, err
        faults[name] = norm
    return {"match": match, "port": port,
            "profile": merged, "faults": faults}, None


def _parse_pct(val, name):
    if isinstance(val, bool):
        return None, "故障百分比必须是整数：" + name
    try:
        n = int(val)
    except (TypeError, ValueError, OverflowError):
        return None, "故障百分比必须是整数：" + name
    if isinstance(val, float) and val != n:
        return None, "故障百分比必须是整数：" + name
    if n < 0 or n > _MAX_PCT:
        return None, "故障百分比必须在 0-100：" + name
    return n, None


def _parse_ms(val, name, default=None):
    if val is None and default is not None:
        return default, None
    if isinstance(val, bool):
        return None, name + " 必须是整数毫秒"
    try:
        n = int(val)
    except (TypeError, ValueError, OverflowError):
        return None, name + " 必须是整数毫秒"
    if isinstance(val, float) and val != n:
        return None, name + " 必须是整数毫秒"
    if n < 0 or n > _MAX_MS:
        return None, name + " 必须在 0-%d 毫秒" % _MAX_MS
    return n, None


def _norm_fault(name, val):
    """把一条故障别名归一化成内部结构；返回 (结构, 错误文本)。"""
    if name == "status":
        if isinstance(val, dict):
            code = val.get("code")
            pct_raw = val.get("pct", 100)
        else:
            code, pct_raw = val, 100
        if not isinstance(code, int) or isinstance(code, bool) or not 100 <= code <= 599:
            return None, "status 必须是 100-599 的 HTTP 状态码"
        pct, err = _parse_pct(pct_raw, "status")
        if err:
            return None, err
        return {"code": code, "pct": pct}, None
    if name == "rst":
        pct, err = _parse_pct(val.get("pct", 100) if isinstance(val, dict) else val, "rst")
        if err:
            return None, err
        return {"pct": pct}, None
    if name == "half_open":
        if isinstance(val, dict):
            pct, err = _parse_pct(val.get("pct", 100), "half_open")
            if err:
                return None, err
            ms, err = _parse_ms(val.get("hang_ms"), "half_open.hang_ms", default=60000)
            if err:
                return None, err
            return {"pct": pct, "hang_ms": ms}, None
        pct, err = _parse_pct(val, "half_open")
        if err:
            return None, err
        return {"pct": pct, "hang_ms": 60000}, None
    if name == "slow_body":
        if isinstance(val, dict):
            ms, err = _parse_ms(val.get("ms"), "slow_body.ms")
            if err:
                return None, err
            pct, err = _parse_pct(val.get("pct", 100), "slow_body")
            if err:
                return None, err
            return {"ms": ms, "pct": pct}, None
        ms, err = _parse_ms(val, "slow_body")
        if err:
            return None, err
        return {"ms": ms, "pct": 100}, None
    return None, "未知故障别名：" + str(name)


def set_rules(raw_list):
    """原子替换规则表；任一条非法则整批拒绝，避免半套规则生效。"""
    if not isinstance(raw_list, list):
        raise ValueError("rules 必须是数组")
    out, errors = [], []
    for i, raw in enumerate(raw_list, 1):
        rule, err = normalize_rule(raw)
        if err:
            errors.append("第 %d 条：%s" % (i, err))
        else:
            out.append(rule)
    if errors:
        raise ValueError("；".join(errors))
    RULES[:] = out
    return [dict(r) for r in RULES]


def _match_one(pattern, host, port):
    if ":" in pattern:
        h, _, p = pattern.rpartition(":")
        if p.isdigit():
            if int(p) != port:
                return False
            pattern = h
    if pattern.startswith("*."):
        suffix = pattern[1:]                 # ".example.com"
        return host == suffix[1:] or host.endswith(suffix)
    return host == pattern


def _rank(rule):
    """精确主机优先于通配，带端口优先于不带端口；同档按声明顺序。"""
    pattern = rule["match"]
    has_port = bool(rule.get("port")) or (
        ":" in pattern and pattern.rpartition(":")[2].isdigit())
    exact = 0 if pattern.startswith("*.") else 1
    return (exact, 1 if has_port else 0)


def match_rule(host, port):
    """返回最具体命中规则的副本（含 profile 与 faults）；未命中返回 None。"""
    if not RULES or not host:
        return None
    h = str(host).lower().rstrip(".")
    try:
        port = int(port)
    except (TypeError, ValueError):
        port = 0
    hits = []
    for idx, rule in enumerate(RULES):
        if rule.get("port") and int(rule["port"]) != port:
            continue
        if _match_one(rule["match"], h, port):
            hits.append((_rank(rule), -idx, rule))
    if not hits:
        return None
    best = max(hits, key=lambda item: (item[0], item[1]))[2]
    return {"match": best["match"], "port": best["port"],
            "profile": dict(best["profile"]),
            "faults": {k: dict(v) for k, v in best.get("faults", {}).items()}}


def match_profile(host, port):
    """返回最具体命中规则的 profile；没有规则/未命中返回 None。"""
    rule = match_rule(host, port)
    return dict(rule["profile"]) if rule else None


def _redact_target(target):
    return str(target).split("?")[0][:80]


async def apply_faults(writer, ctx, rule, target):
    """在代理入口执行规则里的连接级故障；返回 True 表示继续转发。"""
    faults = rule.get("faults") or {}
    if not faults:
        return True
    rst = faults.get("rst")
    if rst and rst["pct"] and random.random() * 100 < rst["pct"]:
        log_event("disconnect", "规则注入 RST：" + _redact_target(target))
        abort_writer(writer)
        return False
    st = faults.get("status")
    if st and st["pct"] and random.random() * 100 < st["pct"]:
        code = int(st["code"])
        reason = _HTTP_REASONS.get(code, "Simulated")
        try:
            writer.write(("HTTP/1.1 %d %s\r\nContent-Length: 0\r\n"
                          "Connection: close\r\n\r\n" % (code, reason)).encode("latin1"))
            await writer.drain()
        except Exception:
            pass
        log_event("reject", "规则注入状态码 %d：%s" % (code, _redact_target(target)))
        return False
    ho = faults.get("half_open")
    if ho and ho["pct"] and random.random() * 100 < ho["pct"]:
        log_event("timeout", "规则注入半开（挂起 %dms）：%s"
                  % (ho["hang_ms"], _redact_target(target)))
        await nap(ho["hang_ms"] / 1000.0, G.gen)
        return False
    sb = faults.get("slow_body")
    if sb and sb["pct"] and random.random() * 100 < sb["pct"]:
        if getattr(ctx, "prof_override", None) is None:
            ctx.prof_override = dict(rule["profile"])
        ctx.prof_override["slow_body_ms"] = int(sb["ms"])
    return True


def get_rules():
    return [dict(r) for r in RULES]
