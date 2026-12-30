package com.weaknet.app;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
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

    public static void main(String[] args) throws Exception {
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

        // 与 Python wn_preset.norm_combo_trigger 对拍锁定（2026-12-30 对齐）：
        // 缺 action / 空 action 默认 next；阈值上限 1000000（含边界），1000001 拒绝。
        Map<String, Object> defActionTrig = ConfigTpl.validTrigger(
                map("metric", "rtt_ms", "op", ">=", "threshold", 500));
        ck("缺 action 默认 next 且阈值 1000000 边界接受",
                defActionTrig != null && "next".equals(defActionTrig.get("action")),
                String.valueOf(defActionTrig));
        Map<String, Object> emptyActionTrig = ConfigTpl.validTrigger(
                map("metric", "rtt_ms", "op", ">=", "threshold", 0, "action", ""));
        ck("空 action 默认 next 且阈值 0 接受",
                emptyActionTrig != null && "next".equals(emptyActionTrig.get("action")),
                String.valueOf(emptyActionTrig));
        Map<String, Object> maxTrig = ConfigTpl.validTrigger(
                map("metric", "rtt_ms", "op", ">=", "threshold", 1000000, "action", "stop"));
        ck("阈值恰好 1000000 接受", maxTrig != null
                && ((Number) maxTrig.get("threshold")).doubleValue() == 1000000.0,
                String.valueOf(maxTrig));
        ck("阈值 1000001 拒绝", ConfigTpl.validTrigger(
                map("metric", "rtt_ms", "op", ">=", "threshold", 1000001, "action", "next")) == null, "");
        ck("阈值 -1 拒绝", ConfigTpl.validTrigger(
                map("metric", "rtt_ms", "op", ">=", "threshold", -1, "action", "next")) == null, "");
        ck("非白名单 action 仍拒绝", ConfigTpl.validTrigger(
                map("metric", "rtt_ms", "op", ">=", "threshold", 10, "action", "bogus")) == null, "");

        Map<String, Object> exported = ConfigTpl.exportBundle(
                Arrays.asList(map("id", "p1", "name", "A", "profile", map("down_kbps", 100))),
                Arrays.asList(map("id", "c1", "name", "B", "loop", true,
                        "steps", Arrays.asList(map("key", "4g", "minutes", 1, "seconds", 0)))),
                SpecGen.SPEC_HASH, "1.1.32", 123L, "android");
        ck("导出结构完整且与校验互认", exported.get("schema").equals(Integer.valueOf(1))
                && SpecGen.SPEC_HASH.equals(exported.get("spec_hash"))
                && ConfigTpl.validate(exported, false).isEmpty(), String.valueOf(exported));

        // P0-1：真实风格 profile（含 name）经 exportBundle 清洗后通过 validate
        Map<String, Object> realProf = map("name", "测试场景", "down_kbps", 2000);
        Map<String, Object> exportedWithName = ConfigTpl.exportBundle(
                Arrays.asList(map("id", "p1", "name", "测试场景", "profile", realProf)),
                new ArrayList<Map<String, Object>>(), SpecGen.SPEC_HASH, "1.1.32", 123L, "android");
        @SuppressWarnings("unchecked")
        Map<String, Object> cleanProf = (Map<String, Object>)
                ((Map<String, Object>) ((List) exportedWithName.get("presets")).get(0)).get("profile");
        ck("P0-1 导出剥离 profile.name", !cleanProf.containsKey("name")
                && Integer.valueOf(2000).equals(cleanProf.get("down_kbps")), String.valueOf(cleanProf));
        ck("P0-1 导出结果与校验互认", ConfigTpl.validate(exportedWithName, false).isEmpty(),
                String.valueOf(ConfigTpl.validate(exportedWithName, false)));
        Map<String, Object> legacy = sampleBundle();
        @SuppressWarnings("unchecked")
        Map<String, Object> legacyP = (Map<String, Object>) ((List) legacy.get("presets")).get(0);
        legacyP.put("profile", map("name", "自定义1", "down_kbps", 600, "latency_down_ms", 220));
        ck("P0-1 旧模板 name 兼容剥离", ConfigTpl.validate(legacy, false).isEmpty()
                && !((Map) legacyP.get("profile")).containsKey("name"), String.valueOf(legacyP));

        // P0-2：悬空 u: 引用在 validate / applyPlan 前置拒绝
        Map<String, Object> dangling = sampleBundle();
        dangling.put("combos", Arrays.asList(map("id", "c1", "name", "坏组合", "loop", false,
                "steps", Arrays.asList(map("key", "u:NOT_EXIST", "minutes", 0, "seconds", 5)))));
        List<String> dangErrs = ConfigTpl.validate(dangling, false);
        ck("P0-2 悬空 u: 引用被 validate 拒绝", dangErrs.size() == 1
                && dangErrs.get(0).contains("悬空引用"), String.valueOf(dangErrs));
        final List<String> saved = new ArrayList<String>();
        ConfigTpl.ApplyResult danglingRes = ConfigTpl.applyPlan(
                ConfigTpl.importPlan(dangling), new ConfigTpl.Saver() {
                    public String savePreset(String name, Map<String, Object> profile) {
                        saved.add("preset:" + name); return "NEW1";
                    }
                    public String saveCombo(String name, boolean loop,
                                            List<Map<String, Object>> steps, Map<String, Object> trigger) {
                        saved.add("combo:" + name); return "NEW2";
                    }
                });
        ck("P0-2 悬空引用零写入", !danglingRes.ok() && saved.isEmpty()
                && danglingRes.error.contains("未导入任何项"), String.valueOf(danglingRes.error));

        // P0-2：模拟保存器（模板 id 解耦、撞 id 不覆盖、u: 重写、内置 key 不变）
        Map<String, Object> cross = map("schema", 1, "spec_hash", SpecGen.SPEC_HASH,
                "presets", Arrays.asList(map("id", "ORIG111", "name", "场景A",
                        "profile", map("down_kbps", 800))),
                "combos", Arrays.asList(map("id", "CB999", "name", "组合A", "loop", false,
                        "steps", Arrays.asList(map("key", "u:ORIG111", "minutes", 0, "seconds", 5),
                                map("key", "4g", "minutes", 0, "seconds", 3)))));
        final List<String> calls = new ArrayList<String>();
        final List<Map<String, Object>> comboSteps = new ArrayList<Map<String, Object>>();
        ConfigTpl.ApplyResult res = ConfigTpl.applyPlan(ConfigTpl.importPlan(cross),
                new ConfigTpl.Saver() {
                    public String savePreset(String name, Map<String, Object> profile) {
                        calls.add("upreset:" + name);
                        return "NEWID999";
                    }
                    public String saveCombo(String name, boolean loop,
                                            List<Map<String, Object>> steps, Map<String, Object> trigger) {
                        calls.add("combo:" + name);
                        comboSteps.addAll(steps);
                        return "NEWCB";
                    }
                });
        ck("P0-2 跨机导入映射 u: 新 id 且保留内置 key", res.ok() && res.applied == 2
                && calls.size() == 2 && comboSteps.size() == 2
                && "u:NEWID999".equals(comboSteps.get(0).get("key"))
                && "4g".equals(comboSteps.get(1).get("key")), String.valueOf(comboSteps));

        ConfigTpl.ApplyResult partial = ConfigTpl.applyPlan(ConfigTpl.importPlan(sampleBundle()),
                new ConfigTpl.Saver() {
                    public String savePreset(String name, Map<String, Object> profile) { return "NEW1"; }
                    public String saveCombo(String name, boolean loop,
                                            List<Map<String, Object>> steps, Map<String, Object> trigger) {
                        throw new IllegalArgumentException("post failed");
                    }
                });
        ck("P0-2 部分失败报告已完成数", !partial.ok() && partial.applied == 1
                && partial.error.contains("已导入前 1 项，第 2 项"), String.valueOf(partial.error));

        // P1-1：UTF-8 字符流跨 4095 字节边界慢读（每次 3 字节）
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < 4095; i++) sb.append('a');
        sb.append("中文😀");
        final String expected = sb.toString();
        final byte[] bytes = expected.getBytes("UTF-8");
        final int[] closed = {0};
        InputStream slow = new InputStream() {
            int p = 0;
            public int read() { return p < bytes.length ? bytes[p++] & 0xff : -1; }
            public int read(byte[] b, int off, int len) {
                if (p >= bytes.length) return -1;
                int n = Math.min(Math.min(len, 3), bytes.length - p);
                for (int i = 0; i < n; i++) b[off + i] = bytes[p++];
                return n;
            }
            public void close() { closed[0]++; }
        };
        String got = ConfigTpl.readUtf8(slow);
        ck("P1-1 UTF-8 分块慢读逐字相等且无 U+FFFD", expected.equals(got)
                && got.indexOf('\ufffd') < 0 && closed[0] == 1,
                "len=" + got.length() + " expected=" + expected.length() + " closed=" + closed[0]);

        System.out.println("结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
