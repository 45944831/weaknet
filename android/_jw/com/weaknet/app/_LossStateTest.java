package com.weaknet.app;

/**
 * 丢包模型（方向取率 + 突发相关性）单测（纯 JDK）。
 *
 * <p>为什么值得单独测：突发用的是两状态马尔可夫链，最容易写错的地方是
 * 「长期丢包率被放大」—— 写成「命中后连续 N 块都丢」的计数器，
 * 5% × 8 块实际会变成 40%，「丢包率」这个参数名就不再成立。
 * 这里用统计断言把长期比例钉死，而不是只测「函数能跑」。
 */
public class _LossStateTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name + (extra == null || extra.length() == 0 ? "" : "  " + extra));
        } else {
            fail++;
            System.out.println("  FAIL  " + name + "  <- " + extra);
        }
    }

    /** 连续命中段的长度列表 */
    static int[] runs(boolean[] seq) {
        java.util.List<Integer> out = new java.util.ArrayList<Integer>();
        int cur = 0;
        for (int i = 0; i < seq.length; i++) {
            if (seq[i]) cur++;
            else if (cur > 0) { out.add(Integer.valueOf(cur)); cur = 0; }
        }
        if (cur > 0) out.add(Integer.valueOf(cur));
        int[] r = new int[out.size()];
        for (int i = 0; i < r.length; i++) r[i] = out.get(i).intValue();
        return r;
    }

    static int maxOf(int[] a) {
        int m = 0;
        for (int i = 0; i < a.length; i++) if (a[i] > m) m = a[i];
        return m;
    }

    static double meanOf(int[] a) {
        if (a.length == 0) return 0;
        double s = 0;
        for (int i = 0; i < a.length; i++) s += a[i];
        return s / a.length;
    }

    public static void main(String[] a) {
        // 1) 0% 永不命中
        LossState z = new LossState();
        boolean any = false;
        for (int i = 0; i < 500; i++) if (z.hit(0, 8)) any = true;
        ck("0% 永不命中", !any, "");

        // 2) 100% 必命中
        LossState f = new LossState();
        boolean all = true;
        for (int i = 0; i < 200; i++) if (!f.hit(100, 8)) all = false;
        ck("100% 必命中", all, "");

        // 3) 突发 = 1 与旧行为一致：独立掷骰
        LossState ind = new LossState();
        int n = 20000, hits = 0;
        boolean[] seq1 = new boolean[n];
        for (int i = 0; i < n; i++) {
            seq1[i] = ind.hit(10, 1);
            if (seq1[i]) hits++;
        }
        double rate1 = hits / (double) n;
        ck("突发=1 时 10% 独立", rate1 >= 0.085 && rate1 <= 0.115,
                String.format(java.util.Locale.US, "实测 %.3f", rate1));
        ck("突发=1 不产生长连击", maxOf(runs(seq1)) <= 8,
                "最长 " + maxOf(runs(seq1)));

        // 4) 突发 = 8：长期丢包率仍是 5%（这是最关键的一条）
        LossState bu = new LossState();
        int n2 = 40000, hits2 = 0;
        boolean[] seq8 = new boolean[n2];
        for (int i = 0; i < n2; i++) {
            seq8[i] = bu.hit(5, 8);
            if (seq8[i]) hits2++;
        }
        double rate8 = hits2 / (double) n2;
        ck("突发=8 时长期仍是 5%", rate8 >= 0.040 && rate8 <= 0.060,
                String.format(java.util.Locale.US, "实测 %.3f", rate8));

        // 5) 平均连续段长度接近 8（马尔可夫链的 1/pBg）
        int[] r8 = runs(seq8);
        double mean8 = meanOf(r8);
        ck("突发=8 的平均段长≈8", r8.length > 0 && mean8 >= 5.5 && mean8 <= 11.0,
                String.format(java.util.Locale.US, "%.1f（%d 段）", mean8, r8.length));

        // 6) 突发比独立更成串：更少、更长的段
        int[] r1 = runs(seq1);
        ck("突发比独立更成串", r8.length < r1.length && maxOf(r8) > maxOf(r1),
                r8.length + " 段 / " + r1.length + " 段");

        // 7) 丢包率改回 0 必须清掉「坏状态」，否则切场景后会继续丢
        LossState rs = new LossState();
        for (int i = 0; i < 2000; i++) rs.hit(50, 8);
        rs.hit(0, 8);
        ck("改回 0 后清状态", !rs.hit(0, 8), "");

        // 8) 切场景（代数变化）清掉上一段的突发状态
        //    不能在切场景的那次 hit 后直接断言 !hitBad()：那次掷骰仍可能以
        //    pGb≈0.66% 重新进入坏状态，断言本身是概率性的（实测踩到过）。
        //    代数更新做确定性断言；状态清空用大样本首次命中率验证：
        //    清空后 ≈pGb=0.0066，没清空则 ≈pBg=0.125，阈值 0.03 余量充足。
        LossState gs = new LossState();
        for (int i = 0; i < 2000 && !gs.hitBad(); i++) gs.hit(50, 8, 1);
        ck("切换前处于坏状态", gs.hitBad(), "gen=" + gs.sceneGen());
        gs.hit(5, 8, 2);
        ck("切场景后代数更新", gs.sceneGen() == 2, "gen=" + gs.sceneGen());
        int trials = 5000, ready = 0, badAfterSwitch = 0;
        for (int i = 0; i < trials; i++) {
            LossState t = new LossState();
            for (int j = 0; j < 100 && !t.hitBad(); j++) t.hit(50, 8, 1);
            if (!t.hitBad()) continue;
            ready++;
            t.hit(5, 8, 2);
            if (t.hitBad()) badAfterSwitch++;
        }
        double firstRate = badAfterSwitch / (double) Math.max(1, ready);
        ck("切场景清坏状态（首次命中率≈0.6%）", ready > 4900 && firstRate < 0.03,
                String.format(java.util.Locale.US, "实测 %.4f（%d/%d）", firstRate, badAfterSwitch, ready));
        int n3 = 20000, h3 = 0;
        for (int i = 0; i < n3; i++) if (gs.hit(50, 8, 2)) h3++;
        double r3 = h3 / (double) n3;
        ck("代数不变时状态延续（命中率≈50%）", r3 >= 0.45 && r3 <= 0.55,
                String.format(java.util.Locale.US, "实测 %.3f", r3));

        // 9) 方向取率：方向项 > 0 覆盖总丢包率，= 0 沿用
        Profile p = new Profile();
        p.lossPct = 5;
        ck("方向缺省沿用总丢包率", p.lossRateUp() == 5 && p.lossRateDown() == 5, "");
        p.lossDownPct = 2;
        ck("方向项覆盖本方向", p.lossRateUp() == 5 && p.lossRateDown() == 2,
                p.lossRateUp() + "/" + p.lossRateDown());
        Profile q = new Profile();
        q.lossPct = 0;
        q.lossDownPct = 3;
        ck("只让下行丢（总丢包填 0）", q.lossRateUp() == 0 && q.lossRateDown() == 3,
                q.lossRateUp() + "/" + q.lossRateDown());

        // 10) 只改「丢包突发」不算开启限速
        Profile h = new Profile();
        h.lossBurstLen = 8;
        ck("只改突发不算限速", !h.hasLimits(), "");
        h.reorderPct = 1;
        ck("乱序算限速", h.hasLimits(), "");


        // 11) 丢包间隔：只改节奏，不放大长期丢包率
        LossState distG = new LossState();
        int distHits = 0;
        for (int i = 0; i < 20000; i++) if (distG.hit(5, 8, 3, 4)) distHits++;
        double distRate = distHits / 20000.0;
        ck("间隔保持长期丢包率", distRate >= 0.03 && distRate <= 0.07,
                String.format(java.util.Locale.US, "实测 %.3f", distRate));

        // 12) 间隔强制静默：突发恢复后至少连续 gap 块不丢（首次命中前的起始静默不算间隔）
        LossState distGap = new LossState();
        int minGap = Integer.MAX_VALUE, silent = 0;
        boolean seenHit = false;
        for (int i = 0; i < 20000; i++) {
            boolean hdr = distGap.hit(20, 8, 4, 6);
            if (hdr) {
                if (seenHit && silent > 0 && silent < minGap) minGap = silent;
                seenHit = true;
                silent = 0;
            } else if (seenHit) {
                silent++;
            }
        }
        ck("突发后至少空 6 块", seenHit && minGap >= 6, "实测最短 " + minGap);

        // 13) 新增的分布参数单独改不算限速，且两端共享 20 项参数表
        Profile distP = new Profile();
        distP.jitterTailPct = 50;
        distP.lossGapLen = 8;
        distP.reorderDepth = 4;
        ck("三项分布参数都不算限速", !distP.hasLimits(), "");
        distP.reorderPct = 1;
        ck("乱序率仍算限速", distP.hasLimits(), "");
        boolean distHasAll = false;
        for (String k : SpecGen.PARAM_KEYS) {
            if ("jitter_tail_pct".equals(k)) distHasAll = true;
        }
        ck("spec 参数表含新分布项", SpecGen.PARAM_KEYS.length == 20 && distHasAll,
                "共 " + SpecGen.PARAM_KEYS.length + " 项");


        System.out.println("  -- " + pass + " PASS / " + fail + " FAIL");
        if (fail > 0) System.exit(1);
    }
}
