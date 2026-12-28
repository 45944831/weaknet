package com.weaknet.app;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 配置模板纯逻辑回归：与 Windows wn_config_tpl.py 同源的 schema=1 校验与下发计划。 */
public class _ConfigTplTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String detail) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + "  <- " + detail); }
    }

    static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<String, Object>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }

    static Map<String, Object> sampleBundle() {
        Map<String, Object> prof = map("latency_down_ms", 220, "down_kbps", 600);
        Map<String, Object> p = map("id", "p1", "name", "自定义1", "profile", prof);
        Map<String, Object> step = map("key", "4g", "minutes", 0, "seconds", 30);
        Map<String, Object> c = map("id", "c1", "name", "组合1", "loop", true,
                "steps", Arrays.asList(step));
        return map("schema", 1, "spec_hash", SpecGen.SPEC_HASH, "version", "1.1.32",
                "exported_at", 1700000000L, "source", "android",
                "presets", Arrays.asList(p), "combos", Arrays.asList(c));
    }

    public static void main(String[] args) {
        System.out.println("== _ConfigTplTest ==");
        Map<String, Object> b = sampleBundle();
        ck("合法模板通过校验", ConfigTpl.validate(b, false).isEmpty(),
                String.valueOf(ConfigTpl.validate(b, false)));

        Map<String, Object> badHash = sampleBundle();
        badHash.put("spec_hash", "deadbeef");
        ck("spec_hash 不一致默认拒绝", !ConfigTpl.validate(badHash, false).isEmpty(),
                String.valueOf(ConfigTpl.validate(badHash, false)));
        ck("allowOtherSpec 放行哈希差异", ConfigTpl.validate(badHash, true).isEmpty(),
                String.valueOf(ConfigTpl.validate(badHash, true)));

        Map<String, Object> badSchema = sampleBundle();
        badSchema.put("schema", 2);
        ck("非 schema=1 拒绝", ConfigTpl.validate(badSchema, true).size() == 1,
                String.valueOf(ConfigTpl.validate(badSchema, true)));

        Map<String, Object> unknown = sampleBundle();
        unknown.put("presets", Arrays.asList(map("name", "X", "profile",
                map("latency_down_ms", 10, "no_such_param", 1))));
        ck("未知参数拒绝", ConfigTpl.validate(unknown, false).size() == 1,
                String.valueOf(ConfigTpl.validate(unknown, false)));

        Map<String, Object> outRange = sampleBundle();
        outRange.put("presets", Arrays.asList(map("name", "X", "profile",
                map("latency_down_ms", SpecGen.paramMax("latency_down_ms") + 1))));
        ck("越界参数拒绝", ConfigTpl.validate(outRange, false).size() == 1,
                String.valueOf(ConfigTpl.validate(outRange, false)));

        Map<String, Object> badStep = sampleBundle();
        badStep.put("combos", Arrays.asList(map("name", "C", "loop", false,
                "steps", Arrays.asList(map("key", "4g", "minutes", 0, "seconds", 0)))));
        ck("空时长步骤拒绝", ConfigTpl.validate(badStep, false).size() == 1,
                String.valueOf(ConfigTpl.validate(badStep, false)));

        Map<String, Object> badTrigger = sampleBundle();
        badTrigger.put("combos", Arrays.asList(map("name", "C", "loop", false,
                "steps", Arrays.asList(map("key", "4g", "minutes", 0, "seconds", 30)),
                "trigger", map("metric", "unknown_metric", "op", ">=", "threshold", 1,
                        "action", "next"))));
        ck("非法闭环规则拒绝", ConfigTpl.validate(badTrigger, false).size() == 1,
                String.valueOf(ConfigTpl.validate(badTrigger, false)));

        Map<String, Object> goodTrigger = sampleBundle();
        goodTrigger.put("combos", Arrays.asList(map("name", "C", "loop", false,
                "steps", Arrays.asList(map("key", "4g", "minutes", 0, "seconds", 30)),
                "trigger", map("metric", "rtt_ms", "op", ">=", "threshold", 300,
                        "action", "stop"))));
        ck("合法闭环规则通过", ConfigTpl.validate(goodTrigger, false).isEmpty(),
                String.valueOf(ConfigTpl.validate(goodTrigger, false)));
        List<Map<String, Object>> plan = ConfigTpl.importPlan(goodTrigger);
        ck("计划先场景后组合", plan.size() == 2
                && plan.get(0).containsKey("/api/upreset")
                && plan.get(1).containsKey("/api/combo"), String.valueOf(plan));
        @SuppressWarnings("unchecked")
        Map<String, Object> comboBody = (Map<String, Object>) plan.get(1).get("/api/combo");
        ck("计划保留闭环规则并夹取默认字段", comboBody.get("trigger") instanceof Map
                && ((Map) comboBody.get("trigger")).get("action").equals("stop")
                && ((Map) comboBody.get("trigger")).get("window_sec") != null,
                String.valueOf(comboBody.get("trigger")));

        Map<String, Object> exported = ConfigTpl.exportBundle(
                Arrays.asList(map("id", "p1", "name", "A", "profile", map("down_kbps", 100))),
                Arrays.asList(map("id", "c1", "name", "B", "loop", true,
                        "steps", Arrays.asList(map("key", "4g", "minutes", 1, "seconds", 0)))),
                SpecGen.SPEC_HASH, "1.1.32", 123L, "android");
        ck("导出结构完整且与校验互认", exported.get("schema").equals(Integer.valueOf(1))
                && SpecGen.SPEC_HASH.equals(exported.get("spec_hash"))
                && ConfigTpl.validate(exported, false).isEmpty(), String.valueOf(exported));

        System.out.println("结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
