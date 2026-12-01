package com.weaknet.app;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * DelayLine.tryPost 原子性回归（纯 JDK 可跑）。
 *
 * 回归背景：旧版 tryPost 先在锁内检查 pendingBytes，出锁后再调 post()，
 * 而 post() 在超限时会 wait(50) 阻塞。并发提交时两个线程都能通过检查，
 * 后到者被卡住 —— UDP「满了就丢、绝不阻塞」的约定被打破。
 */
public class _DelayLineTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + "  <- " + extra); }
    }

    static Runnable noop() {
        return new Runnable() {
            public void run() {
            }
        };
    }

    /** 记录投递顺序 + 计数，用来验证「谁先到」 */
    static Runnable mark(final StringBuilder sb, final String tag, final CountDownLatch c) {
        return new Runnable() {
            public void run() {
                synchronized (sb) {
                    sb.append(tag);
                }
                c.countDown();
            }
        };
    }

    public static void main(String[] a) throws Exception {
        // 1) 容量上限：maxPending=1000，每包 200 字节，只收得下 5 个
        DelayLine dl = new DelayLine("t-cap", 1000);
        int ok = 0, dropped = 0;
        long worst = 0;
        for (int i = 0; i < 10; i++) {
            long t0 = System.nanoTime();
            boolean r = dl.tryPost(5000, noop(), 200);
            long ms = (System.nanoTime() - t0) / 1000000;
            if (ms > worst) worst = ms;
            if (r) ok++; else dropped++;
        }
        ck("容量内全部入队", ok == 5, "ok=" + ok);
        ck("超限立即丢弃", dropped == 5, "dropped=" + dropped);
        ck("pendingBytes 不超过上限", dl.pendingBytes() <= 1000, "pending=" + dl.pendingBytes());
        ck("单次调用不阻塞（<50ms）", worst < 50, "worst=" + worst + "ms");
        dl.close();

        // 2) 并发压测：4 线程 × 200 次，任何一次都不得被容量等待卡住
        final DelayLine cd = new DelayLine("t-conc", 8192);
        final int threads = 4, per = 200, size = 128;
        final AtomicInteger accepted = new AtomicInteger();
        final AtomicInteger rejected = new AtomicInteger();
        final AtomicLong worstMs = new AtomicLong();
        final CountDownLatch start = new CountDownLatch(1);
        final CountDownLatch done = new CountDownLatch(threads);
        for (int t = 0; t < threads; t++) {
            Thread th = new Thread(new Runnable() {
                public void run() {
                    try {
                        start.await();
                    } catch (InterruptedException e) {
                        return;
                    }
                    for (int i = 0; i < per; i++) {
                        long t0 = System.nanoTime();
                        boolean r = cd.tryPost(5000, noop(), size);
                        long ms = (System.nanoTime() - t0) / 1000000;
                        long prev;
                        while (ms > (prev = worstMs.get()) && !worstMs.compareAndSet(prev, ms)) {
                            // CAS 重试
                        }
                        if (r) accepted.incrementAndGet(); else rejected.incrementAndGet();
                    }
                    done.countDown();
                }
            }, "try-" + t);
            th.setDaemon(true);
            th.start();
        }
        start.countDown();
        done.await();
        int total = threads * per;
        ck("提交次数守恒", accepted.get() + rejected.get() == total,
           "acc=" + accepted.get() + " rej=" + rejected.get());
        ck("确实发生了丢弃", rejected.get() > 0, "rej=" + rejected.get());
        ck("并发下单次调用不阻塞（<50ms）", worstMs.get() < 50, "worst=" + worstMs.get() + "ms");
        ck("并发下不超上限", cd.pendingBytes() <= 8192, "pending=" + cd.pendingBytes());
        cd.close();

        // 3) close 之后一律拒绝
        DelayLine cl = new DelayLine("t-closed", 1024);
        cl.close();
        ck("closed 后 tryPost 返回 false", !cl.tryPost(0, noop(), 10), "should reject");

        // 4) 零延迟且队列空时内联执行（提交返回前就已经跑完）
        DelayLine il = new DelayLine("t-inline", 1024);
        final AtomicInteger ran = new AtomicInteger();
        boolean posted = il.tryPost(0, new Runnable() {
            public void run() {
                ran.incrementAndGet();
            }
        }, 10);
        ck("零延迟内联执行", posted && ran.get() == 1, "posted=" + posted + " ran=" + ran.get());
        il.close();

        // 5) 延迟投递确实延后执行
        DelayLine d2 = new DelayLine("t-delay", 1024);
        final AtomicInteger late = new AtomicInteger();
        d2.tryPost(300, new Runnable() {
            public void run() {
                late.incrementAndGet();
            }
        }, 10);
        ck("延迟项未立即执行", late.get() == 0, "ran=" + late.get());
        Thread.sleep(800);
        ck("延迟到期后执行", late.get() == 1, "ran=" + late.get());
        d2.close();

        // 6) 乱序：相邻交换。押住前一块，等下一块入队后把它放到后面。
        //    这是「乱序率」的实现核心 —— 抖动只改到期时间，队列本身按 due 排序，
        //    所以光靠抖动永远换不了序，必须有一条独立的注入路径。
        DelayLine ro = new DelayLine("t-reorder", 65536);
        final StringBuilder seq = new StringBuilder();
        final CountDownLatch two = new CountDownLatch(2);
        ro.post(0, mark(seq, "A", two), 10, true);
        ro.post(0, mark(seq, "B", two), 10, false);
        boolean bothRan = two.await(2, TimeUnit.SECONDS);
        ck("乱序：两块都投递（不丢块）", bothRan, "seq=" + seq);
        ck("乱序：确实换了序（先 B 后 A）", "BA".equals(seq.toString()), "seq=" + seq);
        ro.close();

        // 7) 超时兜底：末块命中乱序后等不到「下一块」，必须自己放出去。
        //    没有这条兜底，一段响应的最后一块会永远压在手里 —— 表现为响应尾部
        //    永不返回（界面一直转圈），比乱序本身严重得多。
        DelayLine ho = new DelayLine("t-hold-timeout", 65536);
        final CountDownLatch one = new CountDownLatch(1);
        final AtomicLong ranAt = new AtomicLong();
        final long t0 = System.currentTimeMillis();
        ho.post(0, new Runnable() {
            public void run() {
                ranAt.set(System.currentTimeMillis());
                one.countDown();
            }
        }, 10, true);
        boolean flushed = one.await(1, TimeUnit.SECONDS);
        long held = flushed ? ranAt.get() - t0 : -1;
        ck("押住的末块不会永远不返回", flushed, "waited=" + held + "ms");
        ck("押住时长确实被延迟过（≥20ms）", flushed && held >= 20, "waited=" + held + "ms");
        ck("超时放行后 pendingBytes 归零", ho.pendingBytes() == 0, "pending=" + ho.pendingBytes());
        ho.close();

        // 8) 带乱序时零延迟也不能走内联快路径：内联会绕过 enqueueLocked，
        //    押住的块就没人放行了（而且要换序就必须先攒着）。
        DelayLine ri = new DelayLine("t-reorder-inline", 65536);
        final AtomicInteger rn = new AtomicInteger();
        ri.post(0, new Runnable() {
            public void run() {
                rn.incrementAndGet();
            }
        }, 10, true);
        ck("带乱序时零延迟不内联", rn.get() == 0, "ran=" + rn.get());
        Thread.sleep(200);
        ck("不内联但最终仍执行", rn.get() == 1, "ran=" + rn.get());
        ri.close();

        // 8b) 水位必须覆盖 held 块的 due+1：否则紧跟着的第三块会插到 held 前面，
        //     把「相邻交换」放大成「隔块交换」。用零延迟 + 连续押块来锁定。
        DelayLine wm = new DelayLine("t-watermark", 65536);
        final StringBuilder ws = new StringBuilder();
        final CountDownLatch three = new CountDownLatch(3);
        wm.post(0, mark(ws, "A", three), 10, true);   // A 被押住
        wm.post(0, mark(ws, "B", three), 10, true);   // B 入队、A 放到 B 后（due+1）
        wm.post(0, mark(ws, "C", three), 10, false);  // C 不得插到 A 前面
        boolean wmDone = three.await(2, TimeUnit.SECONDS);
        ck("水位修复：三块都投递", wmDone && ws.length() == 3, "seq=" + ws);
        ck("水位修复：乱序深度不放大（B A C）", "BAC".equals(ws.toString()), "seq=" + ws);
        wm.close();

        // 9) 连续两次命中乱序：第二块不再另押一个槽位，两块都要投递且只交换一对
        DelayLine cc = new DelayLine("t-reorder-twice", 65536);
        final StringBuilder s2 = new StringBuilder();
        final CountDownLatch two2 = new CountDownLatch(2);
        cc.post(0, mark(s2, "A", two2), 10, true);
        cc.post(0, mark(s2, "B", two2), 10, true);
        boolean got2 = two2.await(2, TimeUnit.SECONDS);
        ck("连续两次命中不丢块", got2 && s2.length() == 2, "seq=" + s2);
        ck("连续两次命中仍只交换一对", "BA".equals(s2.toString()), "seq=" + s2);
        cc.close();

        // 10) 内联快路径的并发顺序：一个 job 在锁外跑时，后到的包不得抢先。
        //     回归背景：旧实现内联不记 inFlight，第二个 post 也判为空闲再次内联，
        //     两个 job 各跑各的，锁外执行顺序无法保证 —— 表现为数据块顺序颠倒。
        DelayLine io = new DelayLine("t-inline-order", 65536);
        final CountDownLatch aStart = new CountDownLatch(1);
        final CountDownLatch aRelease = new CountDownLatch(1);
        final StringBuilder ios = new StringBuilder();
        Thread ta = new Thread(new Runnable() {
            public void run() {
                io.post(0, new Runnable() {
                    public void run() {
                        synchronized (ios) { ios.append("A"); }
                        aStart.countDown();
                        try { aRelease.await(2, TimeUnit.SECONDS); } catch (InterruptedException e) { }
                    }
                }, 10);
            }
        }, "inline-A");
        ta.setDaemon(true);
        ta.start();
        ck("内联 job 已开始", aStart.await(2, TimeUnit.SECONDS), "未开始");
        // A 还在锁外执行（持 inFlight），此时 B 必须入队而不是内联抢跑
        io.post(0, new Runnable() {
            public void run() {
                synchronized (ios) { ios.append("B"); }
            }
        }, 10);
        ck("内联执行期间后包不抢跑", "A".equals(ios.toString()), "seq=" + ios);
        aRelease.countDown();
        ta.join(2000);
        Thread.sleep(150);
        ck("内联完成后后包才投递", "AB".equals(ios.toString()), "seq=" + ios);
        io.close();

        // 10b) tryPost 带乱序：UDP 路径专用重载必须真的换序，且不走内联
        DelayLine tp = new DelayLine("t-trypost-reorder", 65536);
        final StringBuilder ts = new StringBuilder();
        final CountDownLatch t3 = new CountDownLatch(2);
        boolean t1ok = tp.tryPost(DelayLine.DIR_UP, 0, mark(ts, "A", t3), 10, true);
        boolean t2ok = tp.tryPost(DelayLine.DIR_UP, 0, mark(ts, "B", t3), 10, false);
        boolean t3ok = t3.await(2, TimeUnit.SECONDS);
        ck("tryPost 带乱序：两块都收", t1ok && t2ok && t3ok, "seq=" + ts);
        ck("tryPost 带乱序：确实换了序", "BA".equals(ts.toString()), "seq=" + ts);
        tp.close();

        // 11) 方向隔离：上行押住不得拖住下行（两条流互不构成顺序约束）
        DelayLine dd = new DelayLine("t-reorder-dir", 65536);
        final CountDownLatch upL = new CountDownLatch(1);
        final CountDownLatch downL = new CountDownLatch(1);
        dd.post(DelayLine.DIR_UP, 0, new Runnable() {
            public void run() {
                upL.countDown();
            }
        }, 10, true);
        long d0 = System.currentTimeMillis();
        dd.post(DelayLine.DIR_DOWN, 0, new Runnable() {
            public void run() {
                downL.countDown();
            }
        }, 10, false);
        boolean dn = downL.await(500, TimeUnit.MILLISECONDS);
        long dms = System.currentTimeMillis() - d0;
        ck("上行押住不拖住下行", dn && dms < 30, "down=" + dms + "ms");
        dd.close();

        System.out.println();
        System.out.println(pass + " 项通过 / " + fail + " 项失败");
        if (fail > 0) System.exit(1);
    }
}
