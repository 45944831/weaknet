# -*- coding: utf-8 -*-
"""配置模板导入导出：自定义场景与组合的标准化模板，带 spec_hash 与字段白名单。

从 `tools/wn_config.py` 抽出的纯逻辑（可入 EXE）：GUI 的「配置模板」入口与 CLI
共用这一份真源，避免界面与命令行各写一套导出/校验/下发口径而漂移。

导出从运行中的控制口读只读接口（不碰系统代理）；导入默认只校验并给出计划，
必须显式确认才下发 `/api/upreset` 与 `/api/combo`。这样模板可以先在评审/CI
里过一遍，不会一导入就覆盖别人机器上的同名配置。
"""
import json
import math
import time
import urllib.request

import version as VER
import wn_conf as CF
import wn_preset as P

DEFAULT_URL = "http://127.0.0.1:8899"
_SPECS = getattr(CF, "PARAM_SPECS", None)
if isinstance(_SPECS, dict):
    PARAM_KEYS = set(_SPECS)
elif isinstance(_SPECS, list):
    PARAM_KEYS = set(p.get("key") for p in _SPECS if isinstance(p, dict) and p.get("key"))
else:
    PARAM_KEYS = None


class ConfigError(Exception):
    pass


def _json(url, payload=None, timeout=5):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"} if data else {})
    # 控制口固定为传入的本机 http://127.0.0.1:<port>，不接受模板里的任意 URL
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
        return json.loads(resp.read().decode("utf-8"))


def clean_profile(prof):
    """只保留规格参数白名单（剥掉 name 等界面字段），供导出与导入共用。"""
    if not isinstance(prof, dict):
        return {}
    return {k: v for k, v in prof.items() if k in PARAM_KEYS}


def export_config(base_url, timeout=5, getter=None, include_rules=False):
    get = getter or (lambda path: _json(base_url.rstrip("/") + path, timeout=timeout))
    params = get("/api/params")
    spec_hash = params.get("spec_hash") if isinstance(params, dict) else None
    presets = get("/api/upresets")
    combos = get("/api/combos")
    if not isinstance(presets, list) or not isinstance(combos, list):
        raise ConfigError("控制口返回的预设/组合不是数组")
    clean_presets = [{"id": p.get("id"), "name": p.get("name"),
                      "profile": clean_profile(p.get("profile"))}
                     for p in presets if isinstance(p, dict)]
    clean_combos = []
    for c in combos:
        if not isinstance(c, dict):
            continue
        row = {"id": c.get("id"), "name": c.get("name"),
               "loop": bool(c.get("loop")),
               "steps": [{"key": s.get("key"), "minutes": s.get("minutes", 0),
                          "seconds": s.get("seconds", 0)}
                         for s in (c.get("steps") or []) if isinstance(s, dict)]}
        trigger = P.norm_combo_trigger(c.get("trigger"))
        if trigger:
            row["trigger"] = trigger
        clean_combos.append(row)
    bundle = {"schema": 1, "spec_hash": spec_hash, "version": VER.VERSION,
              "exported_at": int(time.time()), "source": base_url,
              "presets": clean_presets, "combos": clean_combos}
    if include_rules:
        import wn_rules as R
        raw_rules = get("/api/rules")
        if not isinstance(raw_rules, list):
            raise ConfigError("控制口返回的 rules 不是数组")
        clean_rules = []
        for i, r in enumerate(raw_rules, 1):
            rule, err = R.normalize_rule(r)
            if err:
                raise ConfigError("控制口第 %d 条规则非法：%s" % (i, err))
            clean_rules.append(rule)
        bundle["rules"] = clean_rules
    return bundle


def validate(bundle, allow_other_spec=False):
    if not isinstance(bundle, dict) or bundle.get("schema") != 1:
        raise ConfigError("不是 schema=1 的配置模板")
    presets, combos = bundle.get("presets"), bundle.get("combos")
    if not isinstance(presets, list) or not isinstance(combos, list):
        raise ConfigError("模板缺少 presets / combos 数组")
    if not allow_other_spec and bundle.get("spec_hash") != CF.SPEC_HASH:
        raise ConfigError("规格哈希不匹配：模板 %s / 当前 %s（确认后再用 --allow-other-spec）"
                          % (bundle.get("spec_hash"), CF.SPEC_HASH))
    keys = PARAM_KEYS
    # 兼容旧模板：Profile.toJson / _norm_user_profile 会把显示名混进参数表。
    # 导出侧已剥离；导入侧只容忍 name 这一个兼容键并规范化，其它未知键仍拒绝。
    tpl_ids = set()
    for i, p in enumerate(presets):
        if not isinstance(p, dict) or not str(p.get("name") or "").strip():
            raise ConfigError("第 %d 个自定义场景缺少名称" % (i + 1))
        prof = p.get("profile")
        if not isinstance(prof, dict):
            raise ConfigError("第 %d 个自定义场景缺少 profile" % (i + 1))
        if "name" in prof:
            prof = {k: v for k, v in prof.items() if k != "name"}
            p["profile"] = prof
        if p.get("id"):
            tpl_ids.add(str(p["id"]))
        if keys:
            bad = [k for k in prof if k not in keys]
            if bad:
                raise ConfigError("第 %d 个自定义场景含未知参数：%s" % (i + 1, ", ".join(bad)))
        for k, v in prof.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ConfigError("第 %d 个自定义场景参数 %s 必须是数字" % (i + 1, k))
            if not math.isfinite(float(v)):
                raise ConfigError("第 %d 个自定义场景参数 %s 必须是有限数字" % (i + 1, k))
            lo = getattr(CF, "PARAM_MINS", {}).get(k, 0)
            hi = getattr(CF, "PROF_LIMITS", {}).get(k)
            if v < lo or (hi is not None and v > hi):
                raise ConfigError("第 %d 个自定义场景参数 %s 超出范围（%s-%s）"
                                  % (i + 1, k, lo, hi))
    for i, c in enumerate(combos):
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            raise ConfigError("第 %d 个组合缺少名称" % (i + 1))
        if "loop" in c and not isinstance(c.get("loop"), bool):
            raise ConfigError("第 %d 个组合的 loop 必须是布尔值" % (i + 1))
        steps = c.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ConfigError("第 %d 个组合没有有效步骤" % (i + 1))
        for j, s in enumerate(steps, 1):
            if not isinstance(s, dict) or not str(s.get("key") or "").strip():
                raise ConfigError("第 %d 个组合有空步骤" % (i + 1))
            mi = 0 if s.get("minutes") is None else s.get("minutes")
            se = 0 if s.get("seconds") is None else s.get("seconds")
            for label, val in (("minutes", mi), ("seconds", se)):
                if isinstance(val, bool) or not isinstance(val, (int, float)) \
                        or not math.isfinite(float(val)) or val < 0:
                    raise ConfigError("第 %d 个组合第 %d 段的 %s 必须是非负数字"
                                      % (i + 1, j, label))
            if int(mi) > CF.STEP_MAX_MINUTES or int(se) > CF.STEP_MAX_SECONDS:
                raise ConfigError("第 %d 个组合第 %d 段时长超出上限" % (i + 1, j))
            if int(mi) <= 0 and int(se) <= 0:
                raise ConfigError("第 %d 个组合第 %d 段时长为空" % (i + 1, j))
            # 组合步骤里的 u:<id> 必须能在模板自带的 presets 中解析，
            # 否则跨机导入会先写预设、再在 /api/combo 处 400 留下半成品。
            key = str(s.get("key") or "").strip()
            if key.startswith(P.USER_PRESET_KEY_PREFIX):
                old = key[len(P.USER_PRESET_KEY_PREFIX):]
                if old not in tpl_ids:
                    raise ConfigError("第 %d 个组合第 %d 段引用的自定义场景「%s」不在模板中（悬空引用）"
                                      % (i + 1, j, old))
        if c.get("trigger") is not None and P.norm_combo_trigger(c.get("trigger")) is None:
            raise ConfigError("第 %d 个组合的闭环规则不合法" % (i + 1))
    if "rules" in bundle:
        import wn_rules as R
        rules = bundle["rules"]
        if not isinstance(rules, list):
            raise ConfigError("模板 rules 必须是数组")
        for i, r in enumerate(rules, 1):
            _rule, err = R.normalize_rule(r)
            if err:
                raise ConfigError("第 %d 条按域名规则非法：%s" % (i, err))
    return True


def import_plan(bundle, include_rules=False):
    """模板 → 控制动作列表；保持导入顺序，先场景后组合，规则默认不下发。"""
    plan = []
    for p in bundle["presets"]:
        plan.append({"/api/upreset": {"name": p["name"],
                                     "profile": clean_profile(p.get("profile")),
                                     "id": p.get("id")}})
    for c in bundle["combos"]:
        action = {"name": c["name"], "loop": bool(c.get("loop")),
                  "steps": c["steps"], "id": c.get("id")}
        trigger = P.norm_combo_trigger(c.get("trigger"))
        if trigger:
            action["trigger"] = trigger
        plan.append({"/api/combo": action})
    if include_rules and bundle.get("rules"):
        import wn_rules as R
        clean = []
        for r in bundle["rules"]:
            rule, err = R.normalize_rule(r)
            if err:
                raise ConfigError("按域名规则非法：" + err)
            clean.append(rule)
        plan.append({"/api/rules": {"rules": clean}})
    return plan


def apply_plan(plan, base_url, timeout=5, poster=None):
    """按计划下发；模板 id 解耦为本机新 id，重写组合里的 u: 引用。

    导入语义是「模板副本」：一律让本机分配新 id，绝不因模板 id 撞车覆盖
    本机无关预设/组合。悬空 u: 引用在写入任何一项之前整体拒绝；中途失败时
    报出「已导入前 N 项，第 M 项失败」，不谎报成功。
    """
    post = poster or (lambda path, body: _json(base_url.rstrip("/") + path, body, timeout))
    tpl_ids = set()
    for action in plan:
        body = action.get("/api/upreset") if isinstance(action, dict) else None
        if isinstance(body, dict) and body.get("id"):
            tpl_ids.add(str(body["id"]))
    for idx, action in enumerate(plan, 1):
        body = action.get("/api/combo") if isinstance(action, dict) else None
        if not isinstance(body, dict):
            continue
        for j, s in enumerate(body.get("steps") or [], 1):
            key = str((s or {}).get("key") or "").strip() if isinstance(s, dict) else ""
            if key.startswith(P.USER_PRESET_KEY_PREFIX):
                old = key[len(P.USER_PRESET_KEY_PREFIX):]
                if old not in tpl_ids:
                    raise ConfigError("第 %d 项组合第 %d 段引用的自定义场景「%s」不在模板中，未导入任何项"
                                      % (idx, j, old))
    id_map = {}
    ok_n = 0
    for idx, action in enumerate(plan, 1):
        for path, body in action.items():
            payload = dict(body) if isinstance(body, dict) else body
            try:
                if path == "/api/upreset" and isinstance(payload, dict):
                    old_id = str(payload.pop("id", "") or "")
                    res = post(path, payload)
                    # /api/upreset 响应带保存后的真实 id；纯桩无返回时不重建映射
                    new_id = str(res.get("id") or "") if isinstance(res, dict) else ""
                    if old_id and new_id:
                        id_map[old_id] = new_id
                elif path == "/api/combo" and isinstance(payload, dict):
                    payload.pop("id", None)
                    steps = []
                    for s in payload.get("steps") or []:
                        row = dict(s) if isinstance(s, dict) else s
                        if isinstance(row, dict):
                            key = str(row.get("key") or "")
                            if key.startswith(P.USER_PRESET_KEY_PREFIX):
                                old = key[len(P.USER_PRESET_KEY_PREFIX):]
                                if old in id_map:
                                    row["key"] = P.USER_PRESET_KEY_PREFIX + id_map[old]
                        steps.append(row)
                    payload["steps"] = steps
                    post(path, payload)
                else:
                    post(path, payload)
                ok_n += 1
            except Exception as e:
                raise ConfigError("已导入前 %d 项，第 %d 项（%s）失败：%s" % (ok_n, idx, path, e))
    return ok_n
