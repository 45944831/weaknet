package com.weaknet.app;

import java.util.HashMap;
import java.util.List;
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
        ck("指标白名单来自 spec", known && SpecGen.CL_METRICS.length == 5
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

        // 新增指标：jitter_ms（相邻 RTT 差绝对值均值）与 throughput_kbps（窗口字节差折算）
        MyCombos.Trigger tj = rule("jitter_ms", ">=", 50, "next");
        w.rttSamples.clear();
        w.rttSamples.addLast(new long[]{now, 100L});
        w.rttSamples.addLast(new long[]{now, 200L});
        w.rttSamples.addLast(new long[]{now, 300L});
        w.comboTriggerArmed = true; w.comboTriggerFired = false; w.comboTriggerLastMs = 0;
        // 相邻差 100、100 → 均值 100 ≥ 50，样本 3 ≥ minSamples
        ck("抖动指标越阈触发", w.evalTrigger(tj, base) == 1, "");
        w.rttSamples.clear();
        for (int i = 0; i < 3; i++) w.rttSamples.addLast(new long[]{now, 100L});
        w.comboTriggerArmed = true; w.comboTriggerFired = false; w.comboTriggerLastMs = 0;
        ck("抖动为 0 不触发", w.evalTrigger(tj, base) == 0, "");

        MyCombos.Trigger tp = rule("throughput_kbps", "<=", 500, "stop");
        w.bytesSamples.clear();
        // 1 秒内 100KB → 约 800 kbps（>500，不触发 <=）
        w.bytesSamples.addLast(new long[]{now - 1000, 0L});
        w.bytesSamples.addLast(new long[]{now - 500, 51200L});
        w.bytesSamples.addLast(new long[]{now, 102400L});
        w.comboTriggerArmed = true; w.comboTriggerFired = false; w.comboTriggerLastMs = 0;
        ck("吞吐高于阈值不触发低阈", w.evalTrigger(tp, base) == 0, "");
        w.bytesSamples.clear();
        // 1 秒内 10KB → 约 80 kbps（<=500，触发 stop）
        w.bytesSamples.addLast(new long[]{now - 1000, 0L});
        w.bytesSamples.addLast(new long[]{now - 500, 5120L});
        w.bytesSamples.addLast(new long[]{now, 10240L});
        w.comboTriggerArmed = true; w.comboTriggerFired = false; w.comboTriggerLastMs = 0;
        ck("吞吐低于阈值触发停止", w.evalTrigger(tp, base) == 2, "");
        ck("新指标文案与桌面一致", "抖动 >= 50.0 → 下一段".equals(
                rule("jitter_ms", ">=", 50, "next").text())
                && "下行吞吐 <= 500.0 → 停止".equals(tp.text()), "");

        // 中文标签与代码双向映射（顺序与 CL_METRICS / CL_ACTIONS 对齐）
        String[] ml = MyCombos.metricLabels();
        ck("指标中文标签数量与顺序对齐", ml.length == SpecGen.CL_METRICS.length
                && "下行吞吐 (throughput_kbps)".equals(ml[4])
                && "抖动 (jitter_ms)".equals(ml[3]), "");
        boolean roundTrip = true;
        for (int i = 0; i < ml.length; i++) {
            if (!SpecGen.CL_METRICS[i].equals(MyCombos.metricLabelToCode(ml[i]))) roundTrip = false;
            if (!SpecGen.CL_METRICS[i].equals(MyCombos.metricLabelToCode(SpecGen.CL_METRICS[i]))) roundTrip = false;
        }
        ck("指标标签/代码双向映射无损", roundTrip, "");
        ck("动作标签与反向映射", "跳下一段 (next)".equals(MyCombos.actionLabels()[0])
                && "停止 (stop)".equals(MyCombos.actionLabels()[1])
                && "stop".equals(MyCombos.actionLabelToCode("停止 (stop)"))
                && "next".equals(MyCombos.actionLabelToCode("next")), "");

        // 结构化闭环触发记录已累积（前面用例触发过抖动与吞吐）
        List<WeakNet.ClosedLoopRecord> clRecs = w.closedLoopEventsSnapshot();
        boolean sawJitter = false;
        for (WeakNet.ClosedLoopRecord r : clRecs) {
            if ("jitter_ms".equals(r.metric) && r.value >= 50.0 && r.samples >= 3) sawJitter = true;
        }
        ck("触发写入结构化闭环记录", sawJitter && clRecs.size() <= 50, "");

        // 字节采样固定 200ms 节拍：密集写入不刷屏、跨 200ms 必出点、复位后立即出首点
        java.util.concurrent.atomic.AtomicLong upC = new java.util.concurrent.atomic.AtomicLong();
        java.util.concurrent.atomic.AtomicLong downC = new java.util.concurrent.atomic.AtomicLong();
        java.util.concurrent.ConcurrentLinkedDeque<long[]> bs =
                new java.util.concurrent.ConcurrentLinkedDeque<long[]>();
        TransferMetrics tm = new TransferMetrics(upC, downC, bs);
        tm.writtenAt(false, 1000, 1000L);
        tm.writtenAt(false, 1000, 1050L);
        tm.writtenAt(false, 1000, 1199L);
        tm.writtenAt(false, 1000, 1200L);
        ck("字节采样按 200ms 节拍节流", bs.size() == 2
                && bs.peekFirst()[1] == 1000L && bs.peekLast()[1] == 4000L, "");
        tm.resetByteSamples();
        tm.writtenAt(false, 500, 1230L);
        ck("重置字节采样后立即出首点", bs.size() == 1 && bs.peekFirst()[1] == 4500L, "");

        // ---- 全覆盖补测暴露的闭环缺陷回归 ----
        ck("小阈值 >= 默认样本数不超过阈值",
                MyCombos.Trigger.defaultMinSamples(2, ">=") == 2
                        && MyCombos.Trigger.defaultMinSamples(1, ">=") == 1
                        && MyCombos.Trigger.defaultMinSamples(0.5, ">=") == 1
                        && MyCombos.Trigger.defaultMinSamples(10, ">=") == SpecGen.CL_MIN_SAMPLES
                        && MyCombos.Trigger.defaultMinSamples(2, "<=") == SpecGen.CL_MIN_SAMPLES, "");

        // throughput_kbps：不足 1s 的首突发不能折算成链路吞吐触发
        MyCombos.Trigger tpGe = rule("throughput_kbps", ">=", 1200, "next");
        tpGe.minSamples = 3;
        w.bytesSamples.clear();
        w.bytesSamples.addLast(new long[]{now - 200, 0L});
        w.bytesSamples.addLast(new long[]{now - 100, 24000L});
        w.bytesSamples.addLast(new long[]{now, 48000L});
        w.comboTriggerArmed = true; w.comboTriggerFired = false; w.comboTriggerLastMs = 0;
        ck("吞吐 0.2s 短跨度首突发不触发", w.evalTrigger(tpGe, base) == 0, "");

        // 闭环 stop 必须同时关闭限速开关并撤掉参数回直连（与手动停止同口径）
        WeakNet wStop = new WeakNet();
        MyCombos.Item cStop = new MyCombos.Item();
        cStop.id = "jdk-cl-stop";
        cStop.name = "闭环停止测试";
        cStop.loop = false;
        MyCombos.Step s0 = new MyCombos.Step();
        s0.key = "direct"; s0.seconds = 30;
        cStop.steps.add(s0);
        MyCombos.Trigger tStop = rule("rtt_ms", ">=", 100, "stop");
        tStop.minSamples = 1; tStop.cooldownSec = 0;
        cStop.trigger = tStop;
        wStop.limitOn = true;
        Thread feedStop = new Thread(new Runnable() {
            public void run() {
                try { Thread.sleep(350); } catch (InterruptedException e) { return; }
                Profile lim = new Profile();
                lim.latencyUpMs = 400;
                wStop.profile = lim;
                wStop.rttSamples.addLast(new long[]{MonoClock.millis(), 500L});
            }
        });
        feedStop.setDaemon(true);
        feedStop.start();
        ck("闭环停止组合已进入播放", wStop.selectCombo(cStop), "");
        long stopDeadline = System.currentTimeMillis() + 4000;
        while (wStop.comboId != null && System.currentTimeMillis() < stopDeadline) {
            try { Thread.sleep(50); } catch (InterruptedException e) { break; }
        }
        try { feedStop.join(1000); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        ck("闭环 stop 后 limitOn=false 且参数回直连",
                !wStop.limitOn && !wStop.profile.hasLimits() && wStop.comboId == null,
                "limitOn=" + wStop.limitOn + " comboId=" + wStop.comboId);

        // 冷却跨段有效：60s 冷却内即使触发 next 跳段，新段也不得立刻再触发连跳
        WeakNet wCd = new WeakNet();
        MyCombos.Item cCd = new MyCombos.Item();
        cCd.id = "jdk-cl-cd";
        cCd.name = "跨段冷却测试";
        cCd.loop = true;
        for (int k = 0; k < 3; k++) {
            MyCombos.Step sk = new MyCombos.Step();
            sk.key = "direct"; sk.seconds = 30;
            cCd.steps.add(sk);
        }
        MyCombos.Trigger tCd = rule("rtt_ms", ">=", 100, "next");
        tCd.minSamples = 1; tCd.cooldownSec = 60;
        cCd.trigger = tCd;
        wCd.limitOn = true;
        final long feedEnd = System.currentTimeMillis() + 1600;
        Thread feedCd = new Thread(new Runnable() {
            public void run() {
                while (System.currentTimeMillis() < feedEnd) {
                    wCd.rttSamples.addLast(new long[]{MonoClock.millis(), 500L});
                    try { Thread.sleep(50); } catch (InterruptedException e) { return; }
                }
            }
        });
        feedCd.setDaemon(true);
        feedCd.start();
        wCd.selectCombo(cCd);
        try { Thread.sleep(1500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        wCd.setLimitOn(false, null);
        try { feedCd.join(1000); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        ck("60s 冷却期内跨段不连跳（1.5s 内最多触发 1 次）",
                wCd.closedLoopEventsSnapshot().size() <= 1,
                "触发次数=" + wCd.closedLoopEventsSnapshot().size());

        System.out.println("  -- " + pass + " PASS / " + fail + " FAIL");
        if (fail > 0) System.exit(1);
    }
}
