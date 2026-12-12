package com.weaknet.app;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

/** Independent data-plane lock. Never calls back into the control runtime. */
final class TransferMetrics {
    private final Map<String, Map<String, Long>> stages = new LinkedHashMap<String, Map<String, Long>>();
    private final AtomicLong up, down;
    TransferMetrics(AtomicLong up, AtomicLong down) { this.up = up; this.down = down; }

    synchronized void record(boolean upward, long n, String stage) {
        if (n <= 0) return;
        Map<String, Long> counts = stages.get(stage);
        if (counts == null) { counts = new LinkedHashMap<String, Long>(); stages.put(stage, counts); }
        String dir = upward ? "up" : "down";
        Long old = counts.get(dir);
        counts.put(dir, Long.valueOf((old == null ? 0 : old.longValue()) + n));
    }
    synchronized void written(boolean upward, long n) {
        if (n <= 0) return;
        record(upward, n, "write_succeeded");
        (upward ? up : down).addAndGet(n);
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
