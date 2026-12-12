package com.weaknet.app;

import java.util.Map;
import java.util.List;
import java.util.ArrayList;
import java.util.LinkedHashMap;

/** Serializes runtime state; byte totals and stages share a single capture. */
final class StatusSnapshot {
    private static long sequence;
    public static Map<String, Object> collect(String version, int build,
                                              Map<String, Object> frames) {
        synchronized (WeakNet.I) { return captureLocked(version, build, frames); }
    }

    private static Map<String, Object> captureLocked(String version, int build,
                                              Map<String, Object> frames) {
        TransferMetrics.Snapshot writes = WeakNet.I.transferSnapshot();
        Map<String, Object> m = new LinkedHashMap<String, Object>();
        m.put("schema_version", Integer.valueOf(2));
        m.put("snapshot_id", Long.valueOf(++sequence));
        m.put("captured_at", Double.valueOf(System.currentTimeMillis() / 1000.0));
        m.put("captured_mono", Double.valueOf(MonoClock.millis() / 1000.0));
        m.put("metrics_contract", "local_write_succeeded; payload/rewritten_HTTP_headers; not_peer_receipt");
        m.put("metrics", writes.stages);
        m.put("version", version == null ? "?" : version);
        m.put("build", build);
        m.put("spec_hash", SpecGen.SPEC_HASH);
        // 接管范围（本端口径）：与桌面端同源、内容按平台不同
        m.put("scope_note", SpecGen.SCOPE_NOTE);
        m.put("profile", ProfileSnapshot.of(WeakNet.I.profile));
        m.put("last_profile", WeakNet.I.lastProfile == null ? null
                : ProfileSnapshot.of(WeakNet.I.lastProfile));
        m.put("preset_key", WeakNet.I.presetKey);
        m.put("limit_on", WeakNet.I.limitOn);
        m.put("gate_open", WeakNet.I.gateOpen);
        m.put("vpn_active", VpnNetService.active);
        Map<String, Object> listen = new LinkedHashMap<String, Object>();
        listen.put("host", "127.0.0.1");
        listen.put("port", NetService.PROXY_PORT);
        m.put("listen", listen);
        Map<String, Object> scope = new LinkedHashMap<String, Object>();
        scope.put("mode", WeakNet.I.scopeMode);
        scope.put("list", new ArrayList<Object>(WeakNet.I.scopePkgs));
        scope.put("effective_note", VpnNetService.scopeNote());
        m.put("scope", scope);
        Map<String, Object> stats = new LinkedHashMap<String, Object>();
        stats.put("total", WeakNet.I.connTotal.get());
        stats.put("active", WeakNet.I.connActive.get());
        stats.put("up", writes.up);
        stats.put("down", writes.down);
        stats.put("uptime", Math.max(0L, MonoClock.millis() - WeakNet.I.startedMono) / 1000);
        m.put("stats", stats);
        // 本次测试增量：报告优先按它判定有效性。没有会话（还没开始过测试）时
        // 写 null，老逻辑按 stats 累计口径兜底。
        m.put("session", WeakNet.I.sessionMap(writes));
        // 与 /api/status.fault_counts_full 同语义：全量事件按 type 聚合，
        // 报告不再因为界面只留最近 60 条而漏算故障次数。
        Map<String, Object> full = new LinkedHashMap<String, Object>();
        synchronized (WeakNet.I.events) {
            for (String[] e : WeakNet.I.events) {
                String type = e[1];
                Object old = full.get(type);
                full.put(type, old == null ? Integer.valueOf(1)
                        : Integer.valueOf(((Integer) old).intValue() + 1));
            }
        }
        synchronized (WeakNet.I.faultCum) { full.putAll(WeakNet.I.faultCum); }
        m.put("fault_counts_full", full);
        List<Object> evs = new ArrayList<Object>();
        synchronized (WeakNet.I.events) {
            List<String[]> src = WeakNet.I.events;
            int from = Math.max(0, src.size() - 60);
            for (int i = src.size() - 1; i >= from; i--) {
                String[] e = src.get(i);
                Map<String, Object> j = new LinkedHashMap<String, Object>();
                j.put("t", e[0]); j.put("type", e[1]); j.put("msg", e[2]);
                j.put("session_id", Integer.valueOf(e.length > 3 ? e[3] : "0"));
                evs.add(j);
            }
        }
        m.put("events", evs);
        if (frames != null) m.put("frames", frames);
        m.put("generated_at", java.text.DateFormat.getDateTimeInstance().format(new java.util.Date()));
        return m;
    }
}
