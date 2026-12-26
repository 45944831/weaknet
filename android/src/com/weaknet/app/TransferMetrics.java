package com.weaknet.app;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

/** Independent data-plane lock. Never calls back into the control runtime. */
final class TransferMetrics {
    private final Map<String, Map<String, Long>> stages = new LinkedHashMap<String, Map<String, Long>>();
    private final AtomicLong up, down;
    private final java.util.concurrent.ConcurrentLinkedDeque<long[]> bytesSamples;
    static final long BYTE_SAMPLE_STEP_MS = 200L;
    private long bytesSampleLastMs = -1L;
    TransferMetrics(AtomicLong up, AtomicLong down,
                    java.util.concurrent.ConcurrentLinkedDeque<long[]> bytesSamples) {
        this.up = up; this.down = down; this.bytesSamples = bytesSamples;
    }

    synchronized void record(boolean upward, long n, String stage) {
        if (n <= 0) return;
        Map<String, Long> counts = stages.get(stage);
        if (counts == null) { counts = new LinkedHashMap<String, Long>(); stages.put(stage, counts); }
        String dir = upward ? "up" : "down";
        Long old = counts.get(dir);
        counts.put(dir, Long.valueOf((old == null ? 0 : old.longValue()) + n));
    }
    synchronized void written(boolean upward, long n) {
        writtenAt(upward, n, MonoClock.millis());
    }

    /** 固定 200ms 节拍记录累计下行字节：避免高吞吐把 300 点挤成零点几秒。 */
    synchronized void writtenAt(boolean upward, long n, long nowMs) {
        if (n <= 0) return;
        record(upward, n, "write_succeeded");
        long total = (upward ? up : down).addAndGet(n);
        if (!upward && bytesSamples != null
                && (bytesSampleLastMs < 0 || nowMs - bytesSampleLastMs >= BYTE_SAMPLE_STEP_MS)) {
            bytesSampleLastMs = nowMs;
            bytesSamples.addLast(new long[]{nowMs, total});
            while (bytesSamples.size() > 300) bytesSamples.pollFirst();
        }
    }

    synchronized void resetByteSamples() {
        if (bytesSamples != null) bytesSamples.clear();
        bytesSampleLastMs = -1L;
    }
    synchronized Snapshot capture() {
        Map<String, Map<String, Long>> out = new LinkedHashMap<String, Map<String, Long>>();
        for (Map.Entry<String, Map<String, Long>> e : stages.entrySet())
            out.put(e.getKey(), new LinkedHashMap<String, Long>(e.getValue()));
        return new Snapshot(up.get(), down.get(), out);
    }
    static final class Snapshot {
        final long up, down;
        final Map<String, Map<String, Long>> stages;
        Snapshot(long up, long down, Map<String, Map<String, Long>> stages) {
            this.up = up; this.down = down; this.stages = stages;
        }
    }
}
