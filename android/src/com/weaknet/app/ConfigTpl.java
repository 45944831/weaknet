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

    /** 只保留规格参数白名单（剥掉 name 等界面字段），导出与导入共用。 */
    public static Map<String, Object> cleanProfile(Object prof) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        if (!(prof instanceof Map)) return out;
        for (Object kv : ((Map) prof).entrySet()) {
            Map.Entry e = (Map.Entry) kv;
            String k = String.valueOf(e.getKey());
            if (PARAM_KEYS.contains(k)) out.put(k, e.getValue());
        }
        return out;
    }

    /** 按 UTF-8 字符流读取文本并按调用方约定关闭流，避免按字节分块截断汉字/emoji。 */
    public static String readUtf8(java.io.InputStream in) throws java.io.IOException {
        if (in == null) return "";
        try {
            java.io.Reader r = new java.io.InputStreamReader(in, "UTF-8");
            StringBuilder sb = new StringBuilder();
            char[] buf = new char[2048];
            int n;
            while ((n = r.read(buf)) > 0) sb.append(buf, 0, n);
            return sb.toString();
        } finally {
            in.close();
        }
    }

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
            row.put("profile", cleanProfile(p.get("profile")));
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
            // 兼容旧模板：Profile.toJson 会把显示名混进参数表。导出侧已剥离；
            // 导入侧只容忍 name 这一个兼容键并规范化，其它未知键仍拒绝。
            if (((Map) prof).containsKey("name")) {
                Map<String, Object> cleaned = new LinkedHashMap<String, Object>((Map) prof);
                cleaned.remove("name");
                p.put("profile", cleaned);
                prof = cleaned;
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
        errs.addAll(danglingRefs(bundle));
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
                body.put("profile", cleanProfile(p.get("profile")));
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

    /** 导入落盘器：一律返回本机新分配的 id，绝不按模板 id 覆盖本机条目。 */
    public interface Saver {
        String savePreset(String name, Map<String, Object> profile);
        String saveCombo(String name, boolean loop, List<Map<String, Object>> steps,
                         Map<String, Object> trigger);
    }

    /** 导入执行结果：applied 成功数、total 总数、error 失败原因（null 为全成功）。 */
    public static final class ApplyResult {
        public final int applied;
        public final int total;
        public final String error;
        public ApplyResult(int applied, int total, String error) {
            this.applied = applied;
            this.total = total;
            this.error = error;
        }
        public boolean ok() { return error == null && applied >= total; }
    }

    /** 模板内所有 u: 引用是否都能在模板 presets 中解析（返回错误列表）。 */
    public static List<String> danglingRefs(Map<String, Object> bundle) {
        List<String> errs = new ArrayList<String>();
        if (bundle == null) return errs;
        Set<String> tplIds = new HashSet<String>();
        Object presets = bundle.get("presets");
        if (presets instanceof List) {
            for (Object o : (List) presets) {
                if (o instanceof Map) {
                    String id = str(((Map) o).get("id"));
                    if (id.length() > 0) tplIds.add(id);
                }
            }
        }
        Object combos = bundle.get("combos");
        if (combos instanceof List) {
            int i = 0;
            for (Object o : (List) combos) {
                i++;
                if (!(o instanceof Map)) continue;
                Object rawSteps = ((Map) o).get("steps");
                if (!(rawSteps instanceof List)) continue;
                int j = 0;
                for (Object so : (List) rawSteps) {
                    j++;
                    if (!(so instanceof Map)) continue;
                    String key = str(((Map) so).get("key")).trim();
                    if (key.startsWith("u:") && !tplIds.contains(key.substring(2))) {
                        errs.add("第 " + i + " 个组合第 " + j + " 段引用的自定义场景「"
                                + key.substring(2) + "」不在模板中（悬空引用）");
                    }
                }
            }
        }
        return errs;
    }

    /** 按「模板原预设 id → 本机新 id」重写组合步骤里的 u: key；内置 key 不变。 */
    public static List<Map<String, Object>> rewriteSteps(Object rawSteps, Map<String, String> idMap) {
        List<Map<String, Object>> out = new ArrayList<Map<String, Object>>();
        if (!(rawSteps instanceof List)) return out;
        for (Object so : (List) rawSteps) {
            if (!(so instanceof Map)) continue;
            Map s = (Map) so;
            Map<String, Object> one = new LinkedHashMap<String, Object>();
            String key = str(s.get("key")).trim();
            if (key.startsWith("u:") && idMap != null) {
                String mapped = idMap.get(key.substring(2));
                if (mapped != null && mapped.length() > 0) key = "u:" + mapped;
            }
            one.put("key", key);
            one.put("minutes", num(s.get("minutes")));
            one.put("seconds", num(s.get("seconds")));
            out.add(one);
        }
        return out;
    }

    /** 按计划顺序落盘：模板 id 解耦为本机新 id，悬空引用前置拒绝，失败带已完成数。 */
    public static ApplyResult applyPlan(List<Map<String, Object>> plan, Saver saver) {
        if (plan == null || saver == null) return new ApplyResult(0, 0, "导入计划或保存器为空");
        Set<String> tplIds = new HashSet<String>();
        for (Map<String, Object> action : plan) {
            Object up = action == null ? null : action.get("/api/upreset");
            if (up instanceof Map) {
                String id = str(((Map) up).get("id"));
                if (id.length() > 0) tplIds.add(id);
            }
        }
        for (int idx = 0; idx < plan.size(); idx++) {
            Map<String, Object> action = plan.get(idx);
            Object cb = action == null ? null : action.get("/api/combo");
            if (!(cb instanceof Map)) continue;
            Object rawSteps = ((Map) cb).get("steps");
            if (!(rawSteps instanceof List)) continue;
            int j = 0;
            for (Object so : (List) rawSteps) {
                j++;
                if (!(so instanceof Map)) continue;
                String key = str(((Map) so).get("key")).trim();
                if (key.startsWith("u:") && !tplIds.contains(key.substring(2))) {
                    return new ApplyResult(0, plan.size(),
                            "第 " + (idx + 1) + " 项组合第 " + j + " 段引用的自定义场景「"
                                    + key.substring(2) + "」不在模板中，未导入任何项");
                }
            }
        }
        Map<String, String> idMap = new HashMap<String, String>();
        int ok = 0;
        for (int idx = 0; idx < plan.size(); idx++) {
            Map<String, Object> action = plan.get(idx);
            if (action == null || action.size() != 1) continue;
            Map.Entry<String, Object> e = action.entrySet().iterator().next();
            Object raw = e.getValue();
            if (!(raw instanceof Map)) continue;
            Map b = (Map) raw;
            try {
                if ("/api/upreset".equals(e.getKey())) {
                    String old = str(b.get("id"));
                    String nid = saver.savePreset(str(b.get("name")), cleanProfile(b.get("profile")));
                    if (nid == null || nid.length() == 0) throw new IllegalArgumentException("保存自定义场景失败");
                    if (old.length() > 0) idMap.put(old, nid);
                } else if ("/api/combo".equals(e.getKey())) {
                    List<Map<String, Object>> steps = rewriteSteps(b.get("steps"), idMap);
                    Map trig = validTrigger(b.get("trigger"));
                    String nid = saver.saveCombo(str(b.get("name")), Boolean.TRUE.equals(b.get("loop")),
                            steps, trig);
                    if (nid == null || nid.length() == 0) throw new IllegalArgumentException("保存组合失败");
                }
                ok++;
            } catch (Exception ex) {
                return new ApplyResult(ok, plan.size(),
                        "已导入前 " + ok + " 项，第 " + (idx + 1) + " 项（" + e.getKey()
                                + "）失败：" + (ex.getMessage() == null ? "未知原因" : ex.getMessage()));
            }
        }
        return new ApplyResult(ok, plan.size(), null);
    }

    /** 按组合触发白名单校验并夹取，非法返回 null（与 MyCombos.Trigger.from 同口径）。 */
    public static Map<String, Object> validTrigger(Object raw) {
        if (!(raw instanceof Map)) return null;
        Map t = (Map) raw;
        String metric = str(t.get("metric"));
        String op = str(t.get("op"));
        String action = str(t.get("action"));
        // 与 Python wn_preset.norm_combo_trigger / Android MyCombos.Trigger.from 三方对齐：
        // 缺 action 默认 next；阈值有限且落在 0..1000000。
        if (action.isEmpty()) action = "next";
        if (!in(metric, SpecGen.CL_METRICS) || !in(op, SpecGen.CL_OPS)
                || !in(action, SpecGen.CL_ACTIONS)) return null;
        if (!isNum(t.get("threshold"))) return null;
        double threshold = ((Number) t.get("threshold")).doubleValue();
        if (!MyCombos.Trigger.validThreshold(threshold)) return null;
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
