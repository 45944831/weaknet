package com.weaknet.app;

import java.util.Map;

/** 停止态草稿落盘编解码（W4/W12）纯 JDK 回归。 */
public class _DraftStoreTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name + (extra == null ? "" : "  | " + extra)); }
        else { fail++; System.out.println("  FAIL  " + name + (extra == null ? "" : "  <- " + extra)); }
    }

    public static void main(String[] args) {
        System.out.println("== DraftStore 停止态草稿 ==");
        Profile p = new Profile();
        p.name = "未开启";
        p.latencyDownMs = 800;
        p.downKbps = 512;
        p.lossPct = 3.5;
        String raw = DraftStore.encode("custom", p);
        ck("带版本编码", raw.startsWith("1|custom|"), raw);
        Map<String, Object> got = DraftStore.decode(raw);
        ck("往返还原参数", got != null && "custom".equals(got.get("key"))
                && ((Profile) got.get("profile")).latencyDownMs == 800
                && ((Profile) got.get("profile")).downKbps == 512
                && Math.abs(((Profile) got.get("profile")).lossPct - 3.5) < 1e-6, null);
        ck("旧版本草稿丢弃", DraftStore.decode("0|custom|latency_down_ms=800") == null, null);
        ck("坏结构草稿丢弃", DraftStore.decode("1|custom|notavalid") == null
                && DraftStore.decode("1|custom|latency_down_ms=NaN") == null
                && DraftStore.decode("") == null, null);
        ck("组合 key 不落草稿", DraftStore.encode("c:1", p).length() == 0, null);
        Profile q = Profile.fromMap(java.util.Collections.singletonMap("latency_down_ms", Double.valueOf(999999)));
        ck("来源值按 spec 夹取", q.latencyDownMs == SpecGen.paramMax("latency_down_ms"), null);
        System.out.println("PASS " + pass + " / FAIL " + fail);
        if (fail > 0) System.exit(1);
    }
}
