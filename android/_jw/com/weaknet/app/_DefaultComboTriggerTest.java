package com.weaknet.app;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.BufferedReader;

/**
 * 出厂默认组合演示闭环触发的纯 JDK 回归单测。
 *
 * 3 支「示例·」组合分别演示 RTT 跳段 / 丢包跳段 / 故障停止。Android 的
 * JSONObject 在 JDK stub 下会抛 Stub!，不能实例化，所以这里用源码文本断言：
 * ①SpecGen 常量里 3 支示例 + trigger 字段都在；②DefaultItems.seedCombos
 * 用 Trigger.from 解析并传给 5 参数 save；③桌面 spec 同源。
 */
public class _DefaultComboTriggerTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok) {
        ck(name, ok, "");
    }

    static void ck(String name, boolean ok, String extra) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name + (extra.length() > 0 ? "   " + extra : ""));
        } else {
            fail++;
            System.out.println("  FAIL  " + name + "  <- " + extra);
        }
    }

    static String src(String path) {
        File f = new File(path);
        if (!f.exists()) f = new File("../" + path);
        BufferedReader br = null;
        StringBuilder sb = new StringBuilder();
        try {
            br = new BufferedReader(new InputStreamReader(new FileInputStream(f), "UTF-8"));
            String ln;
            while ((ln = br.readLine()) != null) sb.append(ln).append('\n');
        } catch (Exception e) {
            return "";
        } finally {
            try {
                if (br != null) br.close();
            } catch (Exception ignored) {
                // ignore
            }
        }
        return sb.toString();
    }

    /** SpecGen.java 里中文是反斜杠 u 加四位的 unicode 转义，这里解出来再比对 */
    static boolean hasUnicode(String src, String chinese) {
        StringBuilder esc = new StringBuilder();
        for (int i = 0; i < chinese.length(); i++) {
            // 拆开写，避免 Java 编译器把字符串里的反斜杠 u 当转义预处理
            esc.append(String.format("\\" + "u%04x", (int) chinese.charAt(i)));
        }
        return src.contains(esc.toString());
    }

    public static void main(String[] args) {
        String specGen = src("src/com/weaknet/app/SpecGen.java");
        String seedJava = src("src/com/weaknet/app/DefaultItems.java");
        String specJson = src("../spec/spec.json");
        String pySeed = src("../wn_preset.py");

        // ---- A 源码可读 ----
        ck("A1 SpecGen / DefaultItems / spec 可读",
                specGen.length() > 0 && seedJava.length() > 0 && specJson.length() > 0);

        // ---- B seed 升版 + 3 支示例组合 ----
        ck("B1 seed 升到 v2（老用户重新注入一轮默认组合）",
                specGen.contains("DEFAULT_SEED = \"v2\""));
        ck("B2 三支示例组合名都在 spec 里",
                specJson.contains("示例·延迟自动换段")
                        && specJson.contains("示例·丢包自动换段")
                        && specJson.contains("示例·故障即停"));
        ck("B3 三支示例组合名都进了生成的 Java 常量",
                hasUnicode(specGen, "示例·延迟自动换段")
                        && hasUnicode(specGen, "示例·丢包自动换段")
                        && hasUnicode(specGen, "示例·故障即停"));
        ck("B4 三种闭环指标各一支",
                specJson.contains("\"metric\": \"rtt_ms\"")
                        && specJson.contains("\"metric\": \"loss_hits\"")
                        && specJson.contains("\"metric\": \"fault_count\""));
        ck("B5 两种动作都覆盖（next 跳段 + stop 停止）",
                specJson.contains("\"action\": \"next\"")
                        && specJson.contains("\"action\": \"stop\""));

        // ---- C Android seed 注入带 trigger ----
        ck("C1 seedCombos 用 Trigger.from 解析规则",
                seedJava.contains("MyCombos.Trigger.from(o.optJSONObject(\"trigger\"))"));
        ck("C2 seedCombos 用带 trigger 的 5 参数 save",
                seedJava.contains("MyCombos.save(null, name, o.optBoolean(\"loop\", false), steps, trig)"));
        ck("C3 非法规则当普通组合用（不能塞死规则）",
                seedJava.contains("Trigger.from") && seedJava.contains("非法规则返回 null"));

        // ---- D 桌面同源 ----
        ck("D1 桌面 seed 也用 norm_combo_trigger 处理默认组合",
                pySeed.contains("norm_combo_trigger(d.get(\"trigger\"))"));
        ck("D2 桌面默认组合数量与 spec 一致（8 支）",
                src("../tests/test_unit_defaults.py").contains("len(W.DEFAULT_COMBOS) == 8"));

        System.out.println();
        System.out.println("  " + pass + " pass, " + fail + " fail");
        if (fail > 0) System.exit(1);
    }
}
