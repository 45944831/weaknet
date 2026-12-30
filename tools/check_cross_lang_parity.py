# -*- coding: utf-8 -*-
"""跨语言黄金样本对拍：同一组 JSON 输入分别喂 Python 与 Java 纯函数，比对结论。

覆盖两端同源契约（schema=1 配置模板）：
  - validate 通过/拒绝必须一致（含未知参数、越界、悬空 u: 引用、闭环规则）；
  - 通过时 import_plan 的动作结构、清洗后的 profile、steps、trigger 规范化结果一致；
  - clean_profile 白名单清洗结果一致。

Java 侧用测试专用真实 org.json（android/_jw/lib/json-20240303.jar，不进 APK）
解析/序列化，避免 android.jar 的 org.json Stub 让桥接无法在桌面运行。

用法：
  python tools/check_cross_lang_parity.py
  python tools/check_cross_lang_parity.py --classes <已编译产品类目录>  # 复用 run.sh 产物
依赖：JDK（javac/java）+ android/sdk/platforms/android-34/android.jar + 测试 org.json jar。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(ROOT, "android")
LIB = os.path.join(ANDROID, "_jw", "lib")
JSON_JAR = os.path.join(LIB, "json-20240303.jar")
GOLDEN_JAVA = os.path.join(ANDROID, "_jw", "golden", "ConfigTplGolden.java")

# 已知两端契约差异（在修复前显式登记，防止把新回归混进白名单）：
# 键为 case id，值为原因说明。若某条已知差异开始通过，脚本会报错要求移除登记。
KNOWN_DIVERGENCES = {
    "trigger_missing_action": (
        "Python wn_preset.norm_combo_trigger 缺 action 时默认 next，"
        "Java ConfigTpl.validTrigger 要求显式 action（2026-12-29 对拍发现）"),
    "trigger_threshold_upper_bound": (
        "Python 拒绝 threshold > 1000000，Java validTrigger 未设上限"
        "（2026-12-29 对拍发现）"),
}


def _android_jar():
    for p in (
        os.path.join(ANDROID, "sdk", "platforms", "android-34", "android.jar"),
        os.path.join(ANDROID, "sdk", "platforms", "android-33", "android.jar"),
    ):
        if os.path.isfile(p):
            return p
    raise SystemExit("找不到 android.jar（需要 android/sdk/platforms/android-34/android.jar）")


def _tool(name, env_name=None):
    if env_name:
        home = os.environ.get(env_name)
        if home:
            for cand in (
                os.path.join(home, "bin", name),
                os.path.join(home, "bin", name + ".exe"),
            ):
                if os.path.isfile(cand):
                    return cand
    found = shutil.which(name)
    if not found:
        raise SystemExit("找不到 %s（需要 JDK）" % name)
    return found


def _compile_product(classes_dir, aj, cpsep):
    src_dir = os.path.join(ANDROID, "src", "com", "weaknet", "app")
    files = sorted(
        os.path.join(src_dir, f) for f in os.listdir(src_dir) if f.endswith(".java")
    )
    cmd = [_tool("javac", "JAVA_HOME"), "-encoding", "UTF-8", "-nowarn",
           "-cp", JSON_JAR + cpsep + aj, "-d", classes_dir] + files
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        raise SystemExit("编译产品类失败：\n" + (proc.stdout or b"").decode("utf-8", "replace"))


def _compile_runner(classes_dir, runner_dir, aj, cpsep):
    cmd = [_tool("javac", "JAVA_HOME"), "-encoding", "UTF-8", "-nowarn",
           "-cp", classes_dir + cpsep + JSON_JAR + cpsep + aj,
           "-d", runner_dir, GOLDEN_JAVA]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        raise SystemExit("编译黄金样本运行器失败：\n"
                         + (proc.stdout or b"").decode("utf-8", "replace"))


def build_cases():
    """构造共享黄金样本；schema=1 模板，字段值均在 spec 合法范围内。"""
    spec_hash = _spec_hash()
    metric = _spec_cl("CL_METRICS") or "rtt_ms"
    op = _spec_cl("CL_OPS") or ">="
    action = _spec_cl("CL_ACTIONS") or "next"
    trig = {"metric": metric, "op": op, "threshold": 300, "action": action,
            "window_sec": 10, "min_samples": 3, "cooldown_sec": 5}

    def bundle(presets=None, combos=None, **over):
        b = {"schema": 1, "spec_hash": spec_hash, "version": "1.1.32",
             "exported_at": 1700000000, "source": "parity",
             "presets": presets if presets is not None else [],
             "combos": combos if combos is not None else []}
        b.update(over)
        return b

    good_prof = {"latency_down_ms": 220, "down_kbps": 600}
    cases = [
        ("valid_basic", "validate", bundle(
            presets=[{"id": "p1", "name": "中文场景😀", "profile": dict(good_prof)}],
            combos=[{"id": "c1", "name": "组合A", "loop": True,
                     "steps": [{"key": "u:p1", "minutes": 1, "seconds": 0},
                               {"key": "4g", "minutes": 0, "seconds": 30}],
                     "trigger": dict(trig)}])),
        ("valid_legacy_profile_name", "validate", bundle(
            presets=[{"id": "p1", "name": "旧机场景",
                      "profile": dict(good_prof, name="脏字段")}],
            combos=[])),
        ("valid_empty_presets_combos", "validate", bundle()),
        ("valid_two_presets_refs", "validate", bundle(
            presets=[{"id": "a", "name": "A", "profile": {"latency_down_ms": 100}},
                     {"id": "b", "name": "B", "profile": {"latency_down_ms": 200}}],
            combos=[{"id": "c", "name": "C", "loop": False,
                     "steps": [{"key": "u:a", "minutes": 0, "seconds": 10},
                               {"key": "u:b", "minutes": 0, "seconds": 20}]}])),
        ("valid_trigger_defaults", "validate", bundle(
            presets=[],
            combos=[{"id": "c", "name": "默认参数触发", "loop": False,
                     "steps": [{"key": "4g", "minutes": 1, "seconds": 0}],
                     "trigger": {"metric": metric, "op": op,
                                 "threshold": 500, "action": action}}])),
        ("invalid_unknown_param", "validate", bundle(
            presets=[{"id": "p1", "name": "x", "profile": {"bogus_key": 1}}])),
        ("invalid_out_of_range", "validate", bundle(
            presets=[{"id": "p1", "name": "x", "profile": {"latency_down_ms": -5}}])),
        ("invalid_spec_hash", "validate", bundle(
            presets=[], combos=[], spec_hash="deadbeef")),
        ("invalid_schema", "validate", bundle(schema=2)),
        ("invalid_dangling_u", "validate", bundle(
            presets=[],
            combos=[{"id": "c", "name": "悬空", "loop": False,
                     "steps": [{"key": "u:missing", "minutes": 1, "seconds": 0}]}])),
        ("invalid_empty_steps", "validate", bundle(
            presets=[], combos=[{"id": "c", "name": "空步骤", "loop": False, "steps": []}])),
        ("invalid_zero_duration", "validate", bundle(
            presets=[],
            combos=[{"id": "c", "name": "零时长", "loop": False,
                     "steps": [{"key": "4g", "minutes": 0, "seconds": 0}]}])),
        ("invalid_trigger_metric", "validate", bundle(
            presets=[],
            combos=[{"id": "c", "name": "坏触发", "loop": False,
                     "steps": [{"key": "4g", "minutes": 1, "seconds": 0}],
                     "trigger": dict(trig, metric="not_a_metric")}])),
        ("invalid_missing_preset_name", "validate", bundle(
            presets=[{"id": "p1", "name": "", "profile": dict(good_prof)}])),
        ("trigger_missing_action", "validate", bundle(
            presets=[],
            combos=[{"id": "c", "name": "缺 action", "loop": False,
                     "steps": [{"key": "4g", "minutes": 1, "seconds": 0}],
                     "trigger": {"metric": metric, "op": op, "threshold": 500}}])),
        ("trigger_threshold_upper_bound", "validate", bundle(
            presets=[],
            combos=[{"id": "c", "name": "超大阈值", "loop": False,
                     "steps": [{"key": "4g", "minutes": 1, "seconds": 0}],
                     "trigger": dict(trig, threshold=2000000)}])),
        ("clean_profile_mixed", "clean", {
            "name": "显示名", "bogus_key": 1, "latency_down_ms": 120,
            "down_kbps": 800}),
        ("clean_profile_non_dict", "clean", None),
    ]
    out = []
    for cid, action_name, payload in cases:
        if action_name == "clean":
            out.append({"id": cid, "action": "clean", "profile": payload})
        else:
            out.append({"id": cid, "action": "validate", "bundle": payload})
    return out


def _spec_hash():
    sys.path.insert(0, ROOT)
    import wn_conf as CF
    return CF.SPEC_HASH


def _spec_cl(name):
    sys.path.insert(0, ROOT)
    import wn_conf as CF
    val = getattr(CF, name, None)
    if isinstance(val, (list, tuple)) and val:
        return val[0]
    return None


def canonical_plan(plan):
    """把两端计划归一成可比较结构：路径、字段、数值类型与 step 默认值统一。"""
    out = []
    for act in plan:
        if not isinstance(act, dict) or len(act) != 1:
            out.append({"raw": act})
            continue
        path, body = next(iter(act.items()))
        if path == "/api/upreset" and isinstance(body, dict):
            prof = body.get("profile") or {}
            out.append({
                "path": path,
                "name": body.get("name"),
                "id": body.get("id"),
                "profile": {k: _num(prof[k]) for k in sorted(prof)},
            })
        elif path == "/api/combo" and isinstance(body, dict):
            steps = []
            for s in body.get("steps") or []:
                if not isinstance(s, dict):
                    continue
                steps.append({"key": str(s.get("key") or ""),
                              "minutes": int(s.get("minutes") or 0),
                              "seconds": int(s.get("seconds") or 0)})
            trig = body.get("trigger")
            if isinstance(trig, dict):
                trig = {k: (_num(v) if k in ("threshold", "window_sec",
                                              "min_samples", "cooldown_sec") else v)
                        for k, v in sorted(trig.items())}
            out.append({"path": path, "name": body.get("name"),
                        "id": body.get("id"), "loop": bool(body.get("loop")),
                        "steps": steps, "trigger": trig})
        else:
            out.append({"path": path, "body": body})
    return out


def _num(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else v
    return v


def run_python(cases):
    sys.path.insert(0, ROOT)
    import copy
    import wn_config_tpl as T
    out = []
    for c in cases:
        cid, action = c["id"], c["action"]
        if action == "clean":
            out.append({"id": cid, "profile": T.clean_profile(c["profile"])})
            continue
        bundle = copy.deepcopy(c["bundle"])
        try:
            T.validate(bundle, False)
            plan = T.import_plan(bundle)
            out.append({"id": cid, "ok": True, "errors": [],
                        "plan": canonical_plan(plan)})
        except T.ConfigError as e:
            out.append({"id": cid, "ok": False, "errors": [str(e)]})
    return out


def run_java(cases, classes_dir, tmpdir, aj, cpsep):
    runner_dir = os.path.join(tmpdir, "golden_runner")
    os.makedirs(runner_dir, exist_ok=True)
    _compile_runner(classes_dir, runner_dir, aj, cpsep)
    in_path = os.path.join(tmpdir, "golden_in.json")
    with open(in_path, "w", encoding="utf-8") as f:
        json.dump(cases, f, ensure_ascii=False)
    out_path = os.path.join(tmpdir, "golden_out.json")
    cp = cpsep.join([classes_dir, JSON_JAR, aj, runner_dir])
    cmd = [_tool("java", "JAVA_HOME"), "-cp", cp,
           "com.weaknet.app.ConfigTplGolden", in_path, out_path]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not os.path.isfile(out_path):
        raise SystemExit("Java 黄金运行器失败：\n"
                         + (proc.stderr or b"").decode("utf-8", "replace")[:1500])
    with open(out_path, "r", encoding="utf-8") as f:
        return json.load(f)


def compare(cases, py_rows, java_rows):
    py = {r["id"]: r for r in py_rows}
    jv = {r["id"]: r for r in java_rows}
    failures, known_hits, fixed = [], [], []
    for c in cases:
        cid, action = c["id"], c["action"]
        if action == "clean":
            same = py[cid]["profile"] == jv[cid]["profile"]
            detail = "py=%s java=%s" % (py[cid]["profile"], jv[cid]["profile"])
        else:
            same = py[cid]["ok"] == jv[cid]["ok"]
            detail = "py_ok=%s java_ok=%s py_err=%s java_err=%s" % (
                py[cid]["ok"], jv[cid]["ok"],
                (py[cid].get("errors") or [""])[0], (jv[cid].get("errors") or [""])[0])
            if same and py[cid]["ok"]:
                p_py = json.dumps(py[cid]["plan"], ensure_ascii=False, sort_keys=True)
                j_plan = canonical_plan(jv[cid]["plan"])
                p_jv = json.dumps(j_plan, ensure_ascii=False, sort_keys=True)
                same = p_py == p_jv
                if not same:
                    detail = "plan 不一致\n    py=%s\n    jv=%s" % (p_py, p_jv)
        if same:
            if cid in KNOWN_DIVERGENCES:
                fixed.append(cid)
            else:
                print("  PASS  %s" % cid)
        elif cid in KNOWN_DIVERGENCES:
            known_hits.append(cid)
            print("  KNOWN %s  <- %s" % (cid, KNOWN_DIVERGENCES[cid]))
        else:
            failures.append((cid, detail))
            print("  FAIL  %s  <- %s" % (cid, detail))
    return failures, fixed


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--classes", default="", help="已编译的产品类目录（如 run.sh 输出）")
    args = ap.parse_args(argv)
    if not os.path.isfile(JSON_JAR):
        raise SystemExit("缺少测试 org.json jar：先运行 python tools/fetch_test_jars.py")
    aj = _android_jar()
    cpsep = os.pathsep
    cases = build_cases()
    tmpdir = tempfile.mkdtemp(prefix="wn_parity_")
    try:
        if args.classes:
            classes_dir = os.path.abspath(args.classes)
        else:
            classes_dir = os.path.join(tmpdir, "classes")
            os.makedirs(classes_dir, exist_ok=True)
            _compile_product(classes_dir, aj, cpsep)
        py_rows = run_python(cases)
        java_rows = run_java(cases, classes_dir, tmpdir, aj, cpsep)
        failures, fixed = compare(cases, py_rows, java_rows)
        if fixed:
            print("已知差异已修复，请从 KNOWN_DIVERGENCES 移除：" + ", ".join(fixed))
            return 1
        if failures:
            print("跨语言黄金样本对拍失败：%d 项不一致" % len(failures))
            return 1
        print("跨语言黄金样本对拍通过：%d 项（含已知差异 %d 项）"
              % (len(cases), len(KNOWN_DIVERGENCES)))
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
