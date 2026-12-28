package com.weaknet.app;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 配置模板（导出 / 导入）的纯逻辑，与 Windows 端 wn_config_tpl.py 同源口径。
 *
 * 模板是 schema=1 的 JSON：{schema, spec_hash, version, exported_at, source,
 * presets:[{id,name,profile}], combos:[{id,name,loop,steps,trigger?}]}。
 * 导入只校验并生成下发计划，绝不静默覆盖现有同名配置；校验白名单、
 * 参数范围、组合段时长与闭环规则全部以 SpecGen（由 spec.json 生成）为准。
 *
 * 纯 JDK 类：不碰 android.* / org.json（android.jar 的 org.json 是 Stub），
 * JSON 编解码由 ConfigTplIo 负责，因此本类可在 _jw 单测里直接跑。
 */
public final class ConfigTpl {
    public static final int SCHEMA = 1;
    private static final Set<String> PARAM_KEYS = new HashSet<String>();
    static {
        for (String k : SpecGen.PARAM_KEYS) PARAM_KEYS.add(k);
    }

    private ConfigTpl() {}

    /** 生成导出模板；输入是已清洗的 presets / combos（Map/List 结构）。 */
    public static Map<String, Object> exportBundle(List<Map<String, Object>> presets,
                                                   List<Map<String, Object>> combos,
                                                   String specHash, String version,
                                                   long exportedAt, String source) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        out.put("schema", SCHEMA);
        out.put("spec_hash", specHash == null ? "" : specHash);
        out.put("version", version == null ? "" : version);
        out.put("exported_at", Long.valueOf(exportedAt));
        out.put("source", source == null ? "" : source);
        List<Object> cleanPresets = new ArrayList<Object>();
        for (Map<String, Object> p : presets == null ? new ArrayList<Map<String, Object>>() : presets) {
            if (p == null) continue;
            Map<String, Object> row = new LinkedHashMap<String, Object>();
            row.put("id", str(p.get("id")));
            row.put("name", str(p.get("name")));
            Object prof = p.get("profile");
            row.put("profile", prof instanceof Map ? new LinkedHashMap<String, Object>((Map) prof)
                    : new LinkedHashMap<String, Object>());
            cleanPresets.add(row);
        }
        List<Object> cleanCombos = new ArrayList<Object>();
        for (Map<String, Object> c : combos == null ? new ArrayList<Map<String, Object>>() : combos) {
            if (c == null) continue;
            Map<String, Object> row = new LinkedHashMap<String, Object>();
            row.put("id", str(c.get("id")));
            row.put("name", str(c.get("name")));
            row.put("loop", Boolean.TRUE.equals(c.get("loop")));
            List<Object> steps = new ArrayList<Object>();
            Object rawSteps = c.get("steps");
            if (rawSteps instanceof List) {
                for (Object s : (List) rawSteps) {
                    if (!(s instanceof Map)) continue;
                    Map step = (Map) s;
                    Map<String, Object> one = new LinkedHashMap<String, Object>();
                    one.put("key", str(step.get("key")));
                    one.put("minutes", num(step.get("minutes")));
                    one.put("seconds", num(step.get("seconds")));
                    steps.add(one);
                }
            }
            row.put("steps", steps);
            if (c.get("trigger") instanceof Map) {
                row.put("trigger", new LinkedHashMap<String, Object>((Map) c.get("trigger")));
            }
            cleanCombos.add(row);
        }
        out.put("presets", cleanPresets);
        out.put("combos", cleanCombos);
        return out;
    }

    /**
     * 校验模板；返回错误列表，空列表表示通过。
     * 与 Windows validate() 对齐：spec_hash 必须一致（除非 allowOtherSpec），
     * 预设参数必须是白名单内的有限数字且不越界，组合段时长必须有效。
     */
    public static List<String> validate(Map<String, Object> bundle, boolean allowOtherSpec) {
        List<String> errs = new ArrayList<String>();
        if (!(bundle instanceof Map)) {
            errs.add("不是 schema=1 的配置模板");
            return errs;
        }
        Object schema = bundle.get("schema");
        if (!isNum(schema) || ((Number) schema).intValue() != SCHEMA) {
            errs.add("不是 schema=1 的配置模板");
            return errs;
        }
        Object presets = bundle.get("presets");
        Object combos = bundle.get("combos");
        if (!(presets instanceof List) || !(combos instanceof List)) {
            errs.add("模板缺少 presets / combos 数组");
            return errs;
        }
        String hash = str(bundle.get("spec_hash"));
        if (!allowOtherSpec && !SpecGen.SPEC_HASH.equals(hash)) {
            errs.add("规格哈希不匹配：模板 " + hash + " / 当前 " + SpecGen.SPEC_HASH);
        }
        int i = 0;
        for (Object o : (List) presets) {
            i++;
            if (!(o instanceof Map)) {
                errs.add("第 " + i + " 个自定义场景格式错误");
                continue;
            }
            Map p = (Map) o;
            if (str(p.get("name")).trim().length() == 0) {
                errs.add("第 " + i + " 个自定义场景缺少名称");
            }
            Object prof = p.get("profile");
            if (!(prof instanceof Map)) {
                errs.add("第 " + i + " 个自定义场景缺少 profile");
                continue;
            }
            for (Object kv : ((Map) prof).entrySet()) {
                Map.Entry e = (Map.Entry) kv;
                String k = String.valueOf(e.getKey());
                if (!PARAM_KEYS.contains(k)) {
                    errs.add("第 " + i + " 个自定义场景含未知参数：" + k);
                    continue;
                }
                Object v = e.getValue();
                if (!isNum(v)) {
                    errs.add("第 " + i + " 个自定义场景参数 " + k + " 必须是数字");
                    continue;
                }
                double d = ((Number) v).doubleValue();
                if (Double.isNaN(d) || Double.isInfinite(d)) {
                    errs.add("第 " + i + " 个自定义场景参数 " + k + " 必须是有限数字");
                    continue;
                }
                if (d < SpecGen.paramMin(k) || d > SpecGen.paramMax(k)) {
                    errs.add("第 " + i + " 个自定义场景参数 " + k + " 超出范围（"
                            + SpecGen.paramMin(k) + "-" + SpecGen.paramMax(k) + "）");
                }
            }
        }
        i = 0;
        for (Object o : (List) combos) {
            i++;
            if (!(o instanceof Map)) {
                errs.add("第 " + i + " 个组合格式错误");
                continue;
            }
            Map c = (Map) o;
            if (str(c.get("name")).trim().length() == 0) {
                errs.add("第 " + i + " 个组合缺少名称");
            }
            if (c.containsKey("loop") && !(c.get("loop") instanceof Boolean)) {
                errs.add("第 " + i + " 个组合的 loop 必须是布尔值");
            }
            Object rawSteps = c.get("steps");
            if (!(rawSteps instanceof List) || ((List) rawSteps).isEmpty()) {
                errs.add("第 " + i + " 个组合没有有效步骤");
                continue;
            }
            int j = 0;
            for (Object so : (List) rawSteps) {
                j++;
                if (!(so instanceof Map) || str(((Map) so).get("key")).trim().length() == 0) {
                    errs.add("第 " + i + " 个组合有空步骤");
                    continue;
                }
                Map s = (Map) so;
                Object mo = s.get("minutes") == null ? Integer.valueOf(0) : s.get("minutes");
                Object so2 = s.get("seconds") == null ? Integer.valueOf(0) : s.get("seconds");
                if (!validNonNeg(mo) || !validNonNeg(so2)) {
                    errs.add("第 " + i + " 个组合第 " + j + " 段的时长必须是非负数字");
                    continue;
                }
                int mi = ((Number) mo).intValue();
                int se = ((Number) so2).intValue();
                if (mi > SpecGen.COMBO_MAX_MINUTES || se > SpecGen.COMBO_MAX_SECONDS) {
                    errs.add("第 " + i + " 个组合第 " + j + " 段时长超出上限");
                }
                if (mi <= 0 && se <= 0) {
                    errs.add("第 " + i + " 个组合第 " + j + " 段时长为空");
                }
            }
            if (c.get("trigger") != null && validTrigger(c.get("trigger")) == null) {
                errs.add("第 " + i + " 个组合的闭环规则不合法");
            }
        }
        return errs;
    }

    /** 模板 → 控制动作列表；每个元素形如 {"/api/upreset": {...}}，先场景后组合。 */
    public static List<Map<String, Object>> importPlan(Map<String, Object> bundle) {
        List<Map<String, Object>> plan = new ArrayList<Map<String, Object>>();
        if (bundle == null) return plan;
        Object presets = bundle.get("presets");
        if (presets instanceof List) {
            for (Object o : (List) presets) {
                if (!(o instanceof Map)) continue;
                Map p = (Map) o;
                Map<String, Object> body = new LinkedHashMap<String, Object>();
                body.put("name", str(p.get("name")));
                body.put("profile", p.get("profile") instanceof Map
                        ? new LinkedHashMap<String, Object>((Map) p.get("profile"))
                        : new LinkedHashMap<String, Object>());
                body.put("id", str(p.get("id")));
                plan.add(wrap("/api/upreset", body));
            }
        }
        Object combos = bundle.get("combos");
        if (combos instanceof List) {
            for (Object o : (List) combos) {
                if (!(o instanceof Map)) continue;
                Map c = (Map) o;
                Map<String, Object> body = new LinkedHashMap<String, Object>();
                body.put("name", str(c.get("name")));
                body.put("loop", Boolean.TRUE.equals(c.get("loop")));
                List<Object> steps = new ArrayList<Object>();
                if (c.get("steps") instanceof List) {
                    for (Object s : (List) c.get("steps")) {
                        if (!(s instanceof Map)) continue;
                        Map one = (Map) s;
                        Map<String, Object> row = new LinkedHashMap<String, Object>();
                        row.put("key", str(one.get("key")));
                        row.put("minutes", num(one.get("minutes")));
                        row.put("seconds", num(one.get("seconds")));
                        steps.add(row);
                    }
                }
                body.put("steps", steps);
                body.put("id", str(c.get("id")));
                Map trig = validTrigger(c.get("trigger"));
                if (trig != null) body.put("trigger", trig);
                plan.add(wrap("/api/combo", body));
            }
        }
        return plan;
    }

    /** 按组合触发白名单校验并夹取，非法返回 null（与 MyCombos.Trigger.from 同口径）。 */
    public static Map<String, Object> validTrigger(Object raw) {
        if (!(raw instanceof Map)) return null;
        Map t = (Map) raw;
        String metric = str(t.get("metric"));
        String op = str(t.get("op"));
        String action = str(t.get("action"));
        if (!in(metric, SpecGen.CL_METRICS) || !in(op, SpecGen.CL_OPS)
                || !in(action, SpecGen.CL_ACTIONS)) return null;
        if (!isNum(t.get("threshold"))) return null;
        double threshold = ((Number) t.get("threshold")).doubleValue();
        if (Double.isNaN(threshold) || Double.isInfinite(threshold) || threshold < 0) return null;
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        out.put("metric", metric);
        out.put("op", op);
        out.put("threshold", Double.valueOf(threshold));
        out.put("action", action);
        out.put("window_sec", Integer.valueOf(clamp(intOf(t.get("window_sec"),
                SpecGen.CL_WINDOW_SEC), 1, 3600, SpecGen.CL_WINDOW_SEC)));
        int minDef = t.containsKey("min_samples")
                ? SpecGen.CL_MIN_SAMPLES : MyCombos.Trigger.defaultMinSamples(threshold, op);
        out.put("min_samples", Integer.valueOf(clamp(intOf(t.get("min_samples"), minDef),
                1, 100, minDef)));
        out.put("cooldown_sec", Integer.valueOf(clamp(intOf(t.get("cooldown_sec"),
                SpecGen.CL_COOLDOWN_SEC), 0, 600, SpecGen.CL_COOLDOWN_SEC)));
        return out;
    }

    private static Map<String, Object> wrap(String path, Map<String, Object> body) {
        Map<String, Object> one = new LinkedHashMap<String, Object>();
        one.put(path, body);
        return one;
    }

    private static boolean isNum(Object o) {
        return o instanceof Number && !(o instanceof Boolean);
    }

    private static boolean validNonNeg(Object o) {
        if (!isNum(o)) return false;
        double d = ((Number) o).doubleValue();
        return !Double.isNaN(d) && !Double.isInfinite(d) && d >= 0;
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    private static double num(Object o) {
        if (!isNum(o)) return 0;
        double d = ((Number) o).doubleValue();
        return Double.isNaN(d) || Double.isInfinite(d) ? 0 : d;
    }

    private static int intOf(Object o, int dflt) {
        return isNum(o) ? ((Number) o).intValue() : dflt;
    }

    private static int clamp(int v, int lo, int hi, int dflt) {
        if (v < lo || v > hi) return dflt;
        return v;
    }

    private static boolean in(String value, String[] allowed) {
        for (String a : allowed) if (a.equals(value)) return true;
        return false;
    }
}
