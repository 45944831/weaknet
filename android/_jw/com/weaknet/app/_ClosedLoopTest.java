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
        ck("回落后再次满足可触发", w.evalTrigger(t, base) == 1, "");

        MyCombos.Trigger loss = rule("loss_hits", ">=", 3, "stop");
        w.lossHits.clear();
        for (int i = 0; i < 4; i++) w.lossHits.addLast(Long.valueOf(now - 100));
        w.comboTriggerLastMs = 0;
        w.comboTriggerArmed = true;
        ck("丢包命中触发停止", w.evalTrigger(loss, base) == 2, "");

        System.out.println("  -- " + pass + " PASS / " + fail + " FAIL");
        if (fail > 0) System.exit(1);
    }
}
