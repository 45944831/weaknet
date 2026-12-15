package com.weaknet.app;

import java.io.OutputStream;
import java.io.IOException;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Runs production queue, accounting, cutoff and header paths without a device. */
public class _RepairAccountingTest {
    static void check(boolean value, String message) {
        if (!value) throw new AssertionError(message);
        System.out.println("PASS " + message);
    }
    public static void main(String[] args) throws Exception {
        final DelayLine dl = new DelayLine("drain-regression", 1024);
        final CountDownLatch entered = new CountDownLatch(1), release = new CountDownLatch(1);
        dl.offer(DelayLine.DIR_UP, 0, new Runnable() {
            public void run() {
                entered.countDown();
                try { release.await(); } catch (InterruptedException e) { throw new AssertionError(e); }
            }
        }, 100);
        check(entered.await(2, TimeUnit.SECONDS), "worker entered job");
        check(dl.pendingBytes() == 0, "reproduces dequeued but in-flight job");
        check(!dl.awaitDrained(40), "drain waits for in-flight output");
        release.countDown();
        check(dl.awaitDrained(2000), "drain completes after output");
        dl.close();
        DelayLine held = new DelayLine("held-regression", 1024);
        final CountDownLatch delivered = new CountDownLatch(1);
        held.post(0, new Runnable() { public void run() { delivered.countDown(); } }, 1, true);
        check(held.awaitDrained(2000) && delivered.getCount() == 0, "drain flushes last reordered block");
        held.close();
        final int[] discarded = {0, 0};
        DelayLine dropping = new DelayLine("discard-regression", 1024, new DelayLine.DiscardListener() {
            public void discarded(int dir, int bytes) { discarded[dir] += bytes; }
        });
        dropping.offer(DelayLine.DIR_UP, 10000, new Runnable() { public void run() {} }, 7);
        dropping.offer(DelayLine.DIR_DOWN, 10000, new Runnable() { public void run() {} }, 11, true);
        dropping.close(); dropping.close();
        check(discarded[0] == 7 && discarded[1] == 11, "close counts queued and held once, by direction");

        final WeakNet w = new WeakNet();
        final CountDownLatch counted = new CountDownLatch(1);
        Thread counter;
        synchronized (w) {
            counter = new Thread(new Runnable() {
                public void run() { w.recordWritten(true, 5); w.log("connect", "test"); counted.countDown(); }
            });
            counter.start();
            check(counted.await(2, TimeUnit.SECONDS), "data accounting and logs never take control lock");
        }
        counter.join(2000);
        // android.jar's JSON copy implementation is a Stub on desktop JVM.
        Profile p = new Profile() {
            public Profile copy() {
                Profile out = new Profile(); out.name = name; out.downKbps = downKbps; return out;
            }
        };
        p.name = "slow"; p.downKbps = 500;
        w.setLimitOn(true, p);
        w.recordWritten(false, 1024);
        w.setLimitOn(false, null);
        Map<String, Object> frozen = w.sessionMap();
        w.recordWritten(false, 777);
        check(frozen.equals(w.sessionMap()), "stop freezes session despite later writes");
        frozen.put("down", Long.valueOf(999));
        check(((Number)w.sessionMap().get("down")).longValue() == 1024, "exports are detached copies");
        w.setLimitOn(true, p);
        check(((Number)w.sessionMap().get("down")).longValue() == 0, "new session has new baseline");
        w.setLimitOn(false, null);

        // 复审 07：受限时记 10B → 手动切直连 → 再记 20B，会话应冻结在 10B
        final WeakNet w3 = new WeakNet();
        Profile slow = new Profile() {
            public Profile copy() {
                Profile out = new Profile(); out.name = name; out.downKbps = downKbps; return out;
            }
        };
        slow.name = "慢速"; slow.downKbps = 100;
        Profile direct = new Profile() {
            public Profile copy() {
                Profile out = new Profile(); out.name = name; out.downKbps = downKbps; return out;
            }
        };
        direct.name = "直连";
        w3.setLimitOn(true, slow);
        w3.recordWritten(false, 10);
        w3.selectScene(direct, "direct");
        w3.recordWritten(false, 20);
        Map<String, Object> s3 = w3.sessionMap();
        check(!w3.limitOn, "manual direct turns limit off");
        check("closed".equals(s3.get("state")), "manual direct freezes the session: " + s3.get("state"));
        check(((Number) s3.get("down")).longValue() == 10,
                "post-direct traffic not counted: " + s3.get("down"));

        WeakNet.I.setProfile(new Profile(), "direct");
        long before = WeakNet.I.bytesUp.get();
        boolean failed = false;
        try {
            Pipe.writeDelayed(new OutputStream() {
                public void write(int b) throws IOException { throw new IOException("failed"); }
            }, new byte[12], true);
        } catch (IllegalStateException expected) { failed = true; }
        check(failed && WeakNet.I.bytesUp.get() == before, "failed header never counts as sent or silently succeeds");
        final int[] consumed = {0};
        WeakNet.I.upBucket = new Pipe.Bucket(0) {
            public synchronized void consume(int n) { consumed[0] += n; }
        };
        Pipe.writeDelayed(new java.io.ByteArrayOutputStream(), new byte[7], true);
        check(consumed[0] == 7 && WeakNet.I.bytesUp.get() == before + 7, "header is rate limited and counted once");
    }
}
