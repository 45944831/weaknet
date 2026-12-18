package com.weaknet.app;

import java.util.Map;
import java.util.LinkedHashMap;

/** Field serialization shared by runtime snapshots and reports. */
final class ProfileSnapshot {
    static Map<String, Object> of(Profile p) {
        Map<String, Object> m = new LinkedHashMap<String, Object>();
        if (p == null) return m;
        m.put("name", p.name);
        m.put("latency_down_ms", p.latencyDownMs);
        m.put("latency_up_ms", p.latencyUpMs);
        m.put("jitter_ms", p.jitterMs);
        m.put("jitter_tail_pct", p.jitterTailPct);
        m.put("reorder_pct", p.reorderPct);
        m.put("reorder_depth", p.reorderDepth);
        m.put("down_kbps", p.downKbps);
        m.put("up_kbps", p.upKbps);
        m.put("loss_pct", p.lossPct);
        m.put("loss_up_pct", p.lossUpPct);
        m.put("loss_down_pct", p.lossDownPct);
        m.put("loss_burst_len", p.lossBurstLen);
        m.put("loss_gap_len", p.lossGapLen);
        m.put("stall_ms", p.stallMs);
        m.put("disconnect_pct", p.disconnectPct);
        m.put("timeout_pct", p.timeoutPct);
        m.put("dns_fail_pct", p.dnsFailPct);
        m.put("reject_pct", p.rejectPct);
        m.put("flap_sec", p.flapSec);
        m.put("flap_blackout_sec", p.flapBlackoutSec);
        return m;
    }

}
