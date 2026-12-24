package com.weaknet.app;

import java.util.HashMap;
import java.util.Map;

/** 闭环条件触发（纯 JDK）：实测指标判定 + 冷却/回落 + spec 白名单 */
public class _ClosedLoopTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name + (extra == null ? "" : "  " + extra));
        } else {
            fail++;
            System.out.println("  FAIL  " + name + "  <- " + extra);
        }
    }

    static MyCombos.Trigger rule(String metric, String op, double threshold, String action) {
        MyCombos.Trigger t = new MyCombos.Trigger();
        t.metric = metric;
        t.op = op;
        t.threshold = threshold;
        t.action = action;
        t.minSamples = 3;
        t.cooldownSec = 60;
        return t;
    }

    public static void main(String[] args) {
        boolean known = false;
        for (String m : SpecGen.CL_METRICS) if ("rtt_ms".equals(m)) known = true;
        ck("指标白名单来自 spec", known && SpecGen.CL_METRICS.length == 3
                && SpecGen.CL_OPS.length == 2 && SpecGen.CL_ACTIONS.length == 2, "");
        // 三个字段必须各自命中：任一命中就放行的写法会把非法规则存成死规则
        ck("未知指标被拒", !MyCombos.Trigger.valid("unknown", ">=", "next"), "");
        ck("未知比较符被拒", !MyCombos.Trigger.valid("rtt_ms", "==", "next"), "");
        ck("未知动作被拒", !MyCombos.Trigger.valid("rtt_ms", ">=", "jump"), "");
        ck("合法三元组通过", MyCombos.Trigger.valid("rtt_ms", ">=", "next"), "");
        // 阈值必须有限且在 0-1000000：NaN/Infinity 与任何数比较都为 false，会变成死规则
        ck("阈值 0 与上限合法", MyCombos.Trigger.validThreshold(0)
                && MyCombos.Trigger.validThreshold(300)
                && MyCombos.Trigger.validThreshold(1000000), "");
        ck("阈值负数/超上限被拒", !MyCombos.Trigger.validThreshold(-1)
                && !MyCombos.Trigger.validThreshold(1000001), "");
        ck("阈值 NaN/Infinity 被拒", !MyCombos.Trigger.validThreshold(Double.NaN)
                && !MyCombos.Trigger.validThreshold(Double.POSITIVE_INFINITY)
                && !MyCombos.Trigger.validThreshold(Double.NEGATIVE_INFINITY), "");
        ck("规格默认窗口与冷却来自 spec", SpecGen.CL_WINDOW_SEC > 0
                && SpecGen.CL_MIN_SAMPLES >= 1 && SpecGen.CL_COOLDOWN_SEC >= 0, "");

        WeakNet w = new WeakNet();
        long now = MonoClock.millis();
        Map<String, Integer> base = new HashMap<String, Integer>();
        MyCombos.Trigger t = rule("rtt_ms", ">=", 300, "next");
        for (int i = 0; i < 3; i++) w.rttSamples.addLast(new long[]{now - 100, 500L});
        ck("RTT 中位数越阈触发跳段", w.evalTrigger(t, base) == 1, "");
        ck("冷却期内不重复触发", w.evalTrigger(t, base) == 0, "");

        w.rttSamples.clear();
        for (int i = 0; i < 3; i++) w.rttSamples.addLast(new long[]{now, 80L});
        ck("条件回落解除武装", w.evalTrigger(t, base) == 0, "");
        w.rttSamples.clear();
        for (int i = 0; i < 3; i++) w.rttSamples.addLast(new long[]{now, 600L});
        w.comboTriggerLastMs = 0;
        w.comboTriggerFired = false;
        ck("回落后再次满足可触发", w.evalTrigger(t, base) == 1, "");

        MyCombos.Trigger loss = rule("loss_hits", ">=", 3, "stop");
        w.lossHits.clear();
        for (int i = 0; i < 4; i++) w.lossHits.addLast(Long.valueOf(now - 100));
        w.comboTriggerLastMs = 0;
        w.comboTriggerArmed = true;
        w.comboTriggerFired = false;
        ck("丢包命中触发停止", w.evalTrigger(loss, base) == 2, "");

        // 冷启动回归（CI 临时 Linux VM / 刚开机设备）：单调时钟起点 < 冷却秒数时，
        // lastMs==0 不能被当成「刚触发过、还在冷却」，首次触发必须生效。
        WeakNet fresh = new WeakNet();
        long t0 = MonoClock.millis();
        for (int i = 0; i < 3; i++) fresh.rttSamples.addLast(new long[]{t0, 500L});
        ck("时钟起点小于冷却时首次触发不被吞", fresh.evalTrigger(t, base) == 1, "");

        // 摘要文案与桌面 combo_trigger_text 同格式，不能只有桌面看得到闭环规则
        MyCombos.Trigger tx = rule("rtt_ms", ">=", 300, "next");
        ck("规则文案与桌面一致", "RTT >= 300.0 → 下一段".equals(tx.text()), tx.text());
        MyCombos.Trigger tl = rule("loss_hits", ">=", 5, "stop");
        ck("丢包规则文案", "丢包次数 >= 5.0 → 停止".equals(tl.text()), tl.text());
        MyCombos.Trigger tf = rule("fault_count", "<=", 2, "next");
        ck("故障规则文案", "故障次数 <= 2.0 → 下一段".equals(tf.text()), tf.text());
        MyCombos.Item item = new MyCombos.Item();
        item.name = "文案";
        MyCombos.Step st = new MyCombos.Step();
        st.key = "4g";
        st.seconds = 30;
        item.steps.add(st);
        item.trigger = tx;
        ck("组合摘要带闭环规则", WeakNet.summaryOf(item).endsWith("｜闭环：RTT >= 300.0 → 下一段"),
                WeakNet.summaryOf(item));
        item.trigger = null;
        ck("无规则时摘要不出现闭环字样", !WeakNet.summaryOf(item).contains("闭环"),
                WeakNet.summaryOf(item));

        System.out.println("  -- " + pass + " PASS / " + fail + " FAIL");
        if (fail > 0) System.exit(1);
    }
}
