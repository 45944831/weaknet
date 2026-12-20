# -*- coding: utf-8 -*-
"""配置导入导出：自定义场景与组合的标准化模板，带 spec_hash 与字段白名单。

导出从运行中的控制口读只读接口（不碰系统代理）；导入默认只校验并打印计划，
必须显式 `--apply` 才下发 `/api/upreset` 与 `/api/combo`。这样模板可以先在
评审/CI 里过一遍，不会一导入就覆盖别人机器上的同名配置。

导入不会创建内置预设：它只写自定义场景和组合，与 GUI 走同一条校验路径。
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import version as VER  # noqa: E402
import wn_conf as CF  # noqa: E402
import wn_preset as P  # noqa: E402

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
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def export_config(base_url, timeout=5, getter=None):
    get = getter or (lambda path: _json(base_url.rstrip("/") + path, timeout=timeout))
    params = get("/api/params")
    spec_hash = params.get("spec_hash") if isinstance(params, dict) else None
    presets = get("/api/upresets")
    combos = get("/api/combos")
    if not isinstance(presets, list) or not isinstance(combos, list):
        raise ConfigError("控制口返回的预设/组合不是数组")
    clean_presets = [{"id": p.get("id"), "name": p.get("name"),
                      "profile": dict(p.get("profile") or {})}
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
    return {"schema": 1, "spec_hash": spec_hash, "version": VER.VERSION,
            "exported_at": int(time.time()), "source": base_url,
            "presets": clean_presets, "combos": clean_combos}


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
    for i, p in enumerate(presets):
        if not isinstance(p, dict) or not str(p.get("name") or "").strip():
            raise ConfigError("第 %d 个自定义场景缺少名称" % (i + 1))
        prof = p.get("profile")
        if not isinstance(prof, dict):
            raise ConfigError("第 %d 个自定义场景缺少 profile" % (i + 1))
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
        if c.get("trigger") is not None and P.norm_combo_trigger(c.get("trigger")) is None:
            raise ConfigError("第 %d 个组合的闭环规则不合法" % (i + 1))
    return True


def import_plan(bundle):
    """模板 → 控制动作列表；保持导入顺序，先场景后组合。"""
    plan = []
    for p in bundle["presets"]:
        plan.append({"/api/upreset": {"name": p["name"], "profile": p["profile"],
                                     "id": p.get("id")}})
    for c in bundle["combos"]:
        action = {"name": c["name"], "loop": bool(c.get("loop")),
                  "steps": c["steps"], "id": c.get("id")}
        trigger = P.norm_combo_trigger(c.get("trigger"))
        if trigger:
            action["trigger"] = trigger
        plan.append({"/api/combo": action})
    return plan


def apply_plan(plan, base_url, timeout=5, poster=None):
    post = poster or (lambda path, body: _json(base_url.rstrip("/") + path, body, timeout))
    for action in plan:
        for path, body in action.items():
            post(path, body)
    return len(plan)


def main(argv=None):
    ap = argparse.ArgumentParser(description="自定义场景/组合的配置模板导入导出")
    sub = ap.add_subparsers(dest="cmd")
    e = sub.add_parser("export", help="从控制口导出模板")
    e.add_argument("--url", default=DEFAULT_URL)
    e.add_argument("--out", required=True)
    e.add_argument("--timeout", type=float, default=5)
    i = sub.add_parser("import", help="校验并（可选）下发模板")
    i.add_argument("--file", required=True)
    i.add_argument("--url", default=DEFAULT_URL)
    i.add_argument("--apply", action="store_true", help="真正下发；默认只校验")
    i.add_argument("--allow-other-spec", action="store_true")
    i.add_argument("--timeout", type=float, default=5)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "export":
            bundle = export_config(args.url, args.timeout)
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(bundle, f, ensure_ascii=False, indent=2)
            print("已导出 %d 个自定义场景 / %d 个组合 → %s"
                  % (len(bundle["presets"]), len(bundle["combos"]), args.out))
        elif args.cmd == "import":
            with open(args.file, "r", encoding="utf-8") as f:
                bundle = json.load(f)
            validate(bundle, args.allow_other_spec)
            plan = import_plan(bundle)
            if args.apply:
                n = apply_plan(plan, args.url, args.timeout)
                print("已下发 %d 项配置" % n)
            else:
                print("校验通过：%d 项配置待下发（加 --apply 才执行）" % len(plan))
        else:
            ap.print_help()
            return 2
    except (OSError, ValueError, ConfigError) as err:
        print("配置错误：" + str(err), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
