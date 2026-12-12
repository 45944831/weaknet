package com.weaknet.app;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Control-owner session journal. Receives snapshots; no engine or report dependency. */
final class SessionTracker {
    volatile boolean open;
    private int seq, baseTotal;
    private long startedWall, startedMono;
    private TransferMetrics.Snapshot base;
    private Map<String, Integer> faultBase;
    private Map<String, Object> closed;
    private final List<Object> scenes = new ArrayList<Object>();

    void begin(int seq, long wall, int total, TransferMetrics.Snapshot writes,
               Map<String, Integer> faults) {
        this.seq = seq; startedWall = wall; startedMono = MonoClock.millis();
        baseTotal = total; base = writes; faultBase = faults;
        scenes.clear(); closed = null; open = true;
    }
    void scene(Profile profile, String key) {
        if (!open) return;
        Map<String, Object> row = new LinkedHashMap<String, Object>();
        row.put("key", key); row.put("name", profile.name);
        row.put("profile", ProfileSnapshot.of(profile));
        row.put("elapsed_ms", Long.valueOf(Math.max(0L, MonoClock.millis() - startedMono)));
        if (scenes.isEmpty() || !((Map<?, ?>)scenes.get(scenes.size()-1)).get("profile").equals(row.get("profile")))
            scenes.add(row);
    }
    Map<String, Object> snapshot(int total, int active, TransferMetrics.Snapshot writes,
                                 Map<String, Integer> faults) {
        if (seq <= 0) return null;
        if (!open && closed != null) return deepCopyMap(closed);
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        out.put("seq", Integer.valueOf(seq)); out.put("started_at", Long.valueOf(startedWall / 1000));
        out.put("elapsed", Long.valueOf(Math.max(0L, MonoClock.millis() - startedMono) / 1000));
        out.put("state", open ? "running" : "closed"); out.put("cutoff_policy", "stop_instant");
        out.put("total", Integer.valueOf(Math.max(0, total - baseTotal)));
        out.put("active", Integer.valueOf(active));
        out.put("up", Long.valueOf(Math.max(0L, writes.up - base.up)));
        out.put("down", Long.valueOf(Math.max(0L, writes.down - base.down)));
        out.put("bypass", Integer.valueOf(0));
        Map<String, Map<String, Long>> delta = new LinkedHashMap<String, Map<String, Long>>();
        for (Map.Entry<String, Map<String, Long>> e : writes.stages.entrySet()) {
            Map<String, Long> counts = new LinkedHashMap<String, Long>();
            Map<String, Long> before = base.stages.get(e.getKey());
            for (Map.Entry<String, Long> d : e.getValue().entrySet()) {
                Long v = before == null ? null : before.get(d.getKey());
                counts.put(d.getKey(), Long.valueOf(Math.max(0L, d.getValue().longValue() - (v == null ? 0L : v.longValue()))));
            }
            delta.put(e.getKey(), counts);
        }
        out.put("metrics", delta); out.put("scenes", scenes);
        Map<String, Object> diffs = new LinkedHashMap<String, Object>();
        for (String k : faults.keySet()) {
            Integer v = faultBase.get(k);
            diffs.put(k, Integer.valueOf(Math.max(0, faults.get(k).intValue() - (v == null ? 0 : v.intValue()))));
        }
        out.put("faults", diffs);
        return deepCopyMap(out);
    }
    void end(int total, int active, TransferMetrics.Snapshot writes, Map<String, Integer> faults) {
        if (!open) return;
        closed = snapshot(total, active, writes, faults);
        closed.put("state", "closed");
        closed.put("ended_at", Long.valueOf(System.currentTimeMillis() / 1000));
        open = false;
    }
    @SuppressWarnings("unchecked")
    static Map<String, Object> deepCopyMap(Map<String, Object> source) {
        return (Map<String, Object>)copy(source);
    }
    private static Object copy(Object value) {
        if (value instanceof Map) {
            Map<String, Object> out = new LinkedHashMap<String, Object>();
            for (Map.Entry<?, ?> e : ((Map<?, ?>)value).entrySet()) out.put(String.valueOf(e.getKey()), copy(e.getValue()));
            return out;
        }
        if (value instanceof List) {
            List<Object> out = new ArrayList<Object>();
            for (Object item : (List<?>)value) out.add(copy(item));
            return out;
        }
        return value;
    }
}
