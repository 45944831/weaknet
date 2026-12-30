package com.weaknet.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 跨语言黄金样本对拍运行器（Python ↔ Java 共享同一组 JSON 样本）。
 * 由 tools/check_cross_lang_parity.py 编译并调用：
 *   java -cp <classes>:<json.jar>:<android.jar>:<runner_dir> com.weaknet.app.ConfigTplGolden in.json
 * 输入：JSON 数组 [{id, action:"validate"|"clean", bundle/profile}]
 * 输出：JSON 数组 [{id, ok, errors, plan} | {id, profile}]
 */
public final class ConfigTplGolden {
    private ConfigTplGolden() {}

    public static void main(String[] args) throws Exception {
        String raw = new String(Files.readAllBytes(Paths.get(args[0])), StandardCharsets.UTF_8);
        JSONArray cases = new JSONArray(raw);
        JSONArray out = new JSONArray();
        for (int i = 0; i < cases.length(); i++) {
            JSONObject c = cases.getJSONObject(i);
            String id = c.optString("id");
            String action = c.optString("action", "validate");
            JSONObject row = new JSONObject();
            row.put("id", id);
            if ("clean".equals(action)) {
                Map<String, Object> prof = toMap(c.optJSONObject("profile"));
                row.put("profile", fromMap(ConfigTpl.cleanProfile(prof)));
            } else {
                Map<String, Object> bundle = toMap(c.optJSONObject("bundle"));
                List<String> errs = ConfigTpl.validate(bundle, false);
                row.put("ok", errs.isEmpty());
                JSONArray ea = new JSONArray();
                for (String e : errs) ea.put(e);
                row.put("errors", ea);
                if (errs.isEmpty()) {
                    List<Map<String, Object>> plan = ConfigTpl.importPlan(bundle);
                    JSONArray pa = new JSONArray();
                    for (Map<String, Object> act : plan) {
                        JSONObject o = new JSONObject();
                        for (Map.Entry<String, Object> e : act.entrySet()) {
                            o.put(e.getKey(), fromMap(e.getValue()));
                        }
                        pa.put(o);
                    }
                    row.put("plan", pa);
                }
            }
            out.put(row);
        }
        // 显式 UTF-8 写文件，避免 Windows 控制台默认 GBK 把中文 JSON 编坏。
        Files.write(Paths.get(args[1]), out.toString().getBytes(StandardCharsets.UTF_8));
    }

    private static Map<String, Object> toMap(JSONObject o) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        if (o == null) return out;
        java.util.Iterator<String> keys = o.keys();
        while (keys.hasNext()) {
            String k = keys.next();
            Object v = o.opt(k);
            if (v == null || v == JSONObject.NULL) continue;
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
            if (v == null || v == JSONObject.NULL) continue;
            if (v instanceof JSONObject) out.add(toMap((JSONObject) v));
            else if (v instanceof JSONArray) out.add(toList((JSONArray) v));
            else out.add(v);
        }
        return out;
    }

    private static Object fromMap(Object v) {
        if (v instanceof Map) {
            JSONObject o = new JSONObject();
            for (Object kv : ((Map) v).entrySet()) {
                Map.Entry e = (Map.Entry) kv;
                try {
                    o.put(String.valueOf(e.getKey()), fromMap(e.getValue()));
                } catch (Exception ignore) {
                }
            }
            return o;
        }
        if (v instanceof List) {
            JSONArray a = new JSONArray();
            for (Object x : (List) v) a.put(fromMap(x));
            return a;
        }
        if (v == null) return JSONObject.NULL;
        return v;
    }
}
