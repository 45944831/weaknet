package com.weaknet.app;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

/**
 * 桌面真实 org.json 桥接回归（run.sh 把测试专用 json-20240303.jar 排在 android.jar 之前）。
 *
 * 纯 JDK _ConfigTplTest 只喂 Map/List，绕开了 JSON 编解码与 Profile.toJson()；
 * 本类补上「真实 Profile.toJson() → 模板 JSON 文本 → ConfigTplIo.parse/plan」
 * 的完整桥接链路，防 P0-1（profile.name 自锁）与 P1-1（UTF-8 截断）类缺陷回潮。
 */
public class _ConfigTplIoTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String detail) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + "  <- " + detail); }
    }

    static String jsonEsc(String s) {
        return s.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    static String sampleJson(String profileJson) {
        String metric = jsonEsc(SpecGen.CL_METRICS[0]);
        String op = jsonEsc(SpecGen.CL_OPS[0]);
        String action = jsonEsc(SpecGen.CL_ACTIONS[0]);
        return "{\"schema\":1,\"spec_hash\":\"" + SpecGen.SPEC_HASH + "\","
                + "\"version\":\"1.1.32\",\"exported_at\":1700000000,\"source\":\"android\","
                + "\"presets\":[{\"id\":\"p1\",\"name\":\"中文场景😀\",\"profile\":" + profileJson + "}],"
                + "\"combos\":[{\"id\":\"c1\",\"name\":\"组合A\",\"loop\":true,"
                + "\"steps\":[{\"key\":\"u:p1\",\"minutes\":1,\"seconds\":0},"
                + "{\"key\":\"4g\",\"minutes\":0,\"seconds\":30}],"
                + "\"trigger\":{\"metric\":\"" + metric + "\",\"op\":\"" + op + "\","
                + "\"threshold\":300,\"action\":\"" + action + "\","
                + "\"window_sec\":10,\"min_samples\":3,\"cooldown_sec\":5}}]}";
    }

    static Map<String, Object> firstBody(List<Map<String, Object>> plan, String path) {
        for (Map<String, Object> act : plan) {
            if (act.containsKey(path)) return (Map<String, Object>) act.get(path);
        }
        return null;
    }

    public static void main(String[] args) {
        // 1) 真实 Profile.toJson() 确认带 name（历史 P0 污染源）
        JSONObject prof = new Profile().toJson();
        ck("Profile.toJson 是真实 org.json 对象且含 name",
                prof.has("name") && prof.optString("name").length() > 0,
                "keys=" + prof.keys());

        // 2) 合法模板经真实 org.json 解析 + 计划
        try {
            Map<String, Object> bundle = ConfigTplIo.parse(sampleJson(
                    "{\"latency_down_ms\":220,\"down_kbps\":600}"));
            List<Map<String, Object>> plan = ConfigTplIo.plan(bundle, false);
            ck("parse+plan 合法模板返回 2 项动作", plan.size() == 2, "size=" + plan.size());
            Map<String, Object> up = firstBody(plan, "/api/upreset");
            Map<String, Object> cb = firstBody(plan, "/api/combo");
            ck("preset 名称/中文/emoji 经 JSON 往返一致",
                    up != null && "中文场景😀".equals(up.get("name")), String.valueOf(up));
            Map<String, Object> upProf = up == null ? null : (Map<String, Object>) up.get("profile");
            ck("preset profile 参数保留且不含 name",
                    upProf != null && Integer.valueOf(600).equals(upProf.get("down_kbps"))
                            && !upProf.containsKey("name"), String.valueOf(upProf));
            ck("combo loop/steps/trigger 经 JSON 往返保留",
                    cb != null && Boolean.TRUE.equals(cb.get("loop"))
                            && cb.get("steps") instanceof List
                            && ((List) cb.get("steps")).size() == 2
                            && cb.get("trigger") instanceof Map,
                    String.valueOf(cb));
            Map<String, Object> trig = cb == null ? null : (Map<String, Object>) cb.get("trigger");
            ck("trigger 规范化字段齐全",
                    trig != null && trig.containsKey("metric") && trig.containsKey("op")
                            && trig.containsKey("threshold") && trig.containsKey("action"),
                    String.valueOf(trig));
        } catch (Exception e) {
            ck("parse+plan 合法模板不抛异常", false, e.toString());
        }

        // 3) 导出风格：把真实 Profile.toJson() 直接塞进模板（旧机导出的历史形态）
        try {
            Map<String, Object> bundle = ConfigTplIo.parse(sampleJson(prof.toString()));
            List<Map<String, Object>> plan = ConfigTplIo.plan(bundle, false);
            Map<String, Object> up = firstBody(plan, "/api/upreset");
            Map<String, Object> upProf = up == null ? null : (Map<String, Object>) up.get("profile");
            ck("真实 Profile.toJson 模板可回导且 plan 剥掉 name",
                    upProf != null && !upProf.containsKey("name")
                            && upProf.containsKey("latency_down_ms"),
                    String.valueOf(upProf));
        } catch (Exception e) {
            ck("真实 Profile.toJson 模板可回导且 plan 剥掉 name", false, e.toString());
        }

        // 4) 旧模板兼容：profile 多带 name 仍接受，未知参数仍拒绝
        try {
            Map<String, Object> bundle = ConfigTplIo.parse(sampleJson(
                    "{\"latency_down_ms\":220,\"name\":\"旧模板脏字段\"}"));
            List<Map<String, Object>> plan = ConfigTplIo.plan(bundle, false);
            Map<String, Object> up = firstBody(plan, "/api/upreset");
            Map<String, Object> upProf = up == null ? null : (Map<String, Object>) up.get("profile");
            ck("旧模板 profile.name 被兼容剥离",
                    upProf != null && !upProf.containsKey("name")
                            && upProf.containsKey("latency_down_ms"), String.valueOf(upProf));
        } catch (Exception e) {
            ck("旧模板 profile.name 被兼容剥离", false, e.toString());
        }
        try {
            Map<String, Object> bundle = ConfigTplIo.parse(sampleJson(
                    "{\"latency_down_ms\":220,\"bogus_key\":1}"));
            ConfigTplIo.plan(bundle, false);
            ck("未知参数经桥接仍被拒绝", false, "未抛异常");
        } catch (IllegalArgumentException e) {
            ck("未知参数经桥接仍被拒绝", e.getMessage() != null
                    && e.getMessage().contains("未知参数"), String.valueOf(e.getMessage()));
        } catch (Exception e) {
            ck("未知参数经桥接仍被拒绝", false, e.toString());
        }

        // 5) 规格哈希不符 / 悬空引用 / 空文本 / 语法错误
        try {
            String raw = sampleJson("{\"latency_down_ms\":220}").replace(SpecGen.SPEC_HASH, "deadbeef");
            ConfigTplIo.plan(ConfigTplIo.parse(raw), false);
            ck("spec_hash 不符被拒绝", false, "未抛异常");
        } catch (IllegalArgumentException e) {
            ck("spec_hash 不符被拒绝", e.getMessage() != null
                    && e.getMessage().contains("规格哈希不匹配"), String.valueOf(e.getMessage()));
        } catch (Exception e) {
            ck("spec_hash 不符被拒绝", false, e.toString());
        }
        try {
            String raw = sampleJson("{\"latency_down_ms\":220}").replace("u:p1", "u:not_in_tpl");
            ConfigTplIo.plan(ConfigTplIo.parse(raw), false);
            ck("悬空 u: 引用被拒绝", false, "未抛异常");
        } catch (IllegalArgumentException e) {
            ck("悬空 u: 引用被拒绝", e.getMessage() != null
                    && e.getMessage().contains("悬空引用"), String.valueOf(e.getMessage()));
        } catch (Exception e) {
            ck("悬空 u: 引用被拒绝", false, e.toString());
        }
        try {
            ConfigTplIo.parse("");
            ck("空文本 parse 被拒绝", false, "未抛异常");
        } catch (IllegalArgumentException e) {
            ck("空文本 parse 被拒绝", true, "");
        } catch (Exception e) {
            ck("空文本 parse 被拒绝", false, e.toString());
        }
        try {
            ConfigTplIo.parse("{not valid json");
            ck("非法 JSON parse 抛异常", false, "未抛异常");
        } catch (Exception e) {
            ck("非法 JSON parse 抛异常", true, e.getClass().getSimpleName());
        }

        // 6) 慢流 UTF-8 跨 4096 边界：汉字 / 4 字节 emoji 不得被切成 U+FFFD
        final String text = repeat('a', 4095) + "汉字😀尾部";
        final byte[] bytes = text.getBytes(StandardCharsets.UTF_8);
        final boolean[] closed = {false};
        InputStream slow = new InputStream() {
            int pos = 0;

            @Override
            public int read() throws IOException {
                if (pos >= bytes.length) return -1;
                return bytes[pos++] & 0xff;
            }

            @Override
            public int read(byte[] b, int off, int len) {
                if (pos >= bytes.length) return -1;
                int n = Math.min(3, Math.min(len, bytes.length - pos));
                System.arraycopy(bytes, pos, b, off, n);
                pos += n;
                return n;
            }

            @Override
            public void close() {
                closed[0] = true;
            }
        };
        try {
            String got = ConfigTpl.readUtf8(slow);
            ck("readUtf8 慢流跨块读取逐字一致且无替换符",
                    text.equals(got) && got.indexOf('\uFFFD') < 0,
                    "len=" + got.length() + "/" + text.length()
                            + " repl=" + (got.indexOf('\uFFFD') >= 0));
            ck("readUtf8 读取后关闭输入流", closed[0], "closed=" + closed[0]);
        } catch (Exception e) {
            ck("readUtf8 慢流跨块读取逐字一致且无替换符", false, e.toString());
        }
        try {
            ck("readUtf8 空流返回空串",
                    "".equals(ConfigTpl.readUtf8(new ByteArrayInputStream(new byte[0]))), "");
        } catch (Exception e) {
            ck("readUtf8 空流返回空串", false, e.toString());
        }

        System.out.println("  -- " + pass + " PASS / " + fail + " FAIL");
        if (fail > 0) System.exit(1);
    }

    static String repeat(char c, int n) {
        StringBuilder sb = new StringBuilder(n);
        for (int i = 0; i < n; i++) sb.append(c);
        return sb.toString();
    }
}
