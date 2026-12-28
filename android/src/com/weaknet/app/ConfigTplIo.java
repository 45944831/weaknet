package com.weaknet.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 配置模板的 Android JSON / 存储桥接层：把 org.json 与 MyPresets / MyCombos
 * 接到纯逻辑 {@link ConfigTpl} 上，避免在纯 JDK 单测里碰到 android.jar 的 Stub。
 *
 * 导出与导入都走「schema=1 + spec_hash」契约，与 Windows 配置模板互通：
 * 从桌面导出的 JSON 可以在手机上校验/导入，反之亦然（combos 的 trigger 同口径）。
 */
public final class ConfigTplIo {
    private ConfigTplIo() {}

    /** 从本机自定义场景与组合生成 schema=1 模板 JSON 字符串。 */
    public static String exportJson(String version, long exportedAt, String source) {
        List<Map<String, Object>> presets = new ArrayList<Map<String, Object>>();
        JSONArray pa = MyPresets.toJsonArray();
        for (int i = 0; i < pa.length(); i++) {
            JSONObject o = pa.optJSONObject(i);
            if (o == null) continue;
            presets.add(toMap(o));
        }
        List<Map<String, Object>> combos = new ArrayList<Map<String, Object>>();
        JSONArray ca = MyCombos.toJsonArray();
        for (int i = 0; i < ca.length(); i++) {
            JSONObject o = ca.optJSONObject(i);
            if (o == null) continue;
            Map<String, Object> m = toMap(o);
            // 下发计划只认三字段 + trigger，去掉 desc 等界面用的冗余字段
            Map<String, Object> clean = new LinkedHashMap<String, Object>();
            clean.put("id", m.get("id"));
            clean.put("name", m.get("name"));
            clean.put("loop", m.get("loop"));
            clean.put("steps", m.get("steps"));
            if (m.get("trigger") != null) clean.put("trigger", m.get("trigger"));
            combos.add(clean);
        }
        return toJsonString(ConfigTpl.exportBundle(presets, combos,
                SpecGen.SPEC_HASH, version, exportedAt, source));
    }

    /** 解析模板文本；语法错误抛异常，由调用方转成用户可读提示。 */
    public static Map<String, Object> parse(String raw) throws Exception {
        if (raw == null || raw.trim().length() == 0) throw new IllegalArgumentException("模板为空");
        return toMap(new JSONObject(raw));
    }

    /** 校验模板并返回下发计划；校验失败抛 IllegalArgumentException（附全部错误）。 */
    public static List<Map<String, Object>> plan(Map<String, Object> bundle, boolean allowOtherSpec) {
        List<String> errs = ConfigTpl.validate(bundle, allowOtherSpec);
        if (!errs.isEmpty()) {
            StringBuilder sb = new StringBuilder("模板无效：");
            for (int i = 0; i < errs.size(); i++) {
                if (i > 0) sb.append("；");
                sb.append(errs.get(i));
                if (sb.length() > 300) break;
            }
            throw new IllegalArgumentException(sb.toString());
        }
        return ConfigTpl.importPlan(bundle);
    }

    /** 按顺序下发计划：先自定义场景、后组合；count 是实际成功条数。 */
    public static int applyPlan(List<Map<String, Object>> plan) {
        int n = 0;
        for (Map<String, Object> action : plan) {
            if (action == null || action.size() != 1) continue;
            Map.Entry<String, Object> e = action.entrySet().iterator().next();
            Object body = e.getValue();
            if (!(body instanceof Map)) continue;
            Map b = (Map) body;
            if ("/api/upreset".equals(e.getKey())) {
                JSONObject prof = b.get("profile") instanceof Map
                        ? fromMap((Map) b.get("profile")) : new JSONObject();
                MyPresets.Item it = MyPresets.save(str(b.get("id")), str(b.get("name")), prof);
                if (it != null) n++;
            } else if ("/api/combo".equals(e.getKey())) {
                List<MyCombos.Step> steps = new ArrayList<MyCombos.Step>();
                if (b.get("steps") instanceof List) {
                    for (Object so : (List) b.get("steps")) {
                        if (!(so instanceof Map)) continue;
                        Map s = (Map) so;
                        steps.add(new MyCombos.Step(str(s.get("key")),
                                intOf(s.get("minutes")), intOf(s.get("seconds"))));
                    }
                }
                MyCombos.Trigger trig = b.get("trigger") instanceof Map
                        ? MyCombos.Trigger.from(fromMap((Map) b.get("trigger"))) : null;
                MyCombos.Item it = MyCombos.save(str(b.get("id")), str(b.get("name")),
                        Boolean.TRUE.equals(b.get("loop")), steps, trig, true);
                if (it != null) n++;
            }
        }
        return n;
    }

    private static Map<String, Object> toMap(JSONObject o) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        if (o == null) return out;
        java.util.Iterator<String> keys = o.keys();
        while (keys.hasNext()) {
            String k = keys.next();
            Object v = o.opt(k);
            if (v == JSONObject.NULL || v == null) continue;
            if (v instanceof JSONObject) out.put(k, toMap((JSONObject) v));
            else if (v instanceof JSONArray) out.put(k, toList((JSONArray) v));
            else out.put(k, v);
        }
        return out;
    }

    private static List<Object> toList(JSONArray a) {
        List<Object> out = new ArrayList<Object>();
        if (a == null) return out;
        for (int i = 0; i < a.length(); i++) {
            Object v = a.opt(i);
            if (v == JSONObject.NULL || v == null) continue;
            if (v instanceof JSONObject) out.add(toMap((JSONObject) v));
            else if (v instanceof JSONArray) out.add(toList((JSONArray) v));
            else out.add(v);
        }
        return out;
    }

    private static JSONObject fromMap(Map m) {
        JSONObject o = new JSONObject();
        if (m == null) return o;
        try {
            for (Object kv : m.entrySet()) {
                Map.Entry e = (Map.Entry) kv;
                Object v = e.getValue();
                if (v instanceof Map) o.put(String.valueOf(e.getKey()), fromMap((Map) v));
                else if (v instanceof List) o.put(String.valueOf(e.getKey()), fromList((List) v));
                else o.put(String.valueOf(e.getKey()), v == null ? JSONObject.NULL : v);
            }
        } catch (Exception ignored) {
        }
        return o;
    }

    private static JSONArray fromList(List list) {
        JSONArray a = new JSONArray();
        if (list == null) return a;
        for (Object v : list) {
            if (v instanceof Map) a.put(fromMap((Map) v));
            else if (v instanceof List) a.put(fromList((List) v));
            else a.put(v == null ? JSONObject.NULL : v);
        }
        return a;
    }

    private static String toJsonString(Object v) {
        if (v instanceof Map) return fromMap((Map) v).toString();
        if (v instanceof List) return fromList((List) v).toString();
        return String.valueOf(v);
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    private static int intOf(Object o) {
        if (!(o instanceof Number)) return 0;
        return ((Number) o).intValue();
    }
}
