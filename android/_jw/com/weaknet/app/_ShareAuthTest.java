package com.weaknet.app;

/** ShareNet 推送鉴权的纯 JDK 回归：409/403/放行三档与 Windows 侧对齐。 */
public class _ShareAuthTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, Object extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + (extra == null ? "" : "  <- " + extra)); }
    }

    static int code(Integer v) {
        return v == null ? 0 : v.intValue();
    }

    public static void main(String[] args) {
        int cur = ShareNet.SHARE_VER;
        int old = cur - 1;

        System.out.println("== 版本判定 ==");
        ck("旧版未开 legacy → 409",
                code(ShareNet.authVerdict(old, "1234", "1234", false)) == 409, null);
        ck("旧版开了 legacy → 放行",
                ShareNet.authVerdict(old, "", "1234", true) == null, null);
        ck("新版 → 不看 legacy 标志",
                ShareNet.authVerdict(cur, "1234", "1234", false) == null, null);

        System.out.println("== PIN 判定 ==");
        ck("PIN 正确 → 放行",
                ShareNet.authVerdict(cur, "1234", "1234", false) == null, null);
        ck("PIN 错误 → 403",
                code(ShareNet.authVerdict(cur, "0000", "1234", false)) == 403, null);
        ck("空 PIN → 403",
                code(ShareNet.authVerdict(cur, "", "1234", false)) == 403, null);
        ck("非数字字符被 normPin 剔除后匹配 → 放行",
                ShareNet.authVerdict(cur, "12ab34", "1234", false) == null, null);
        ck("数字不足 4 位 → 403",
                code(ShareNet.authVerdict(cur, "123", "1234", false)) == 403, null);
        ck("带空格 PIN 规范化后匹配 → 放行",
                ShareNet.authVerdict(cur, " 1 2 3 4 ", "1234", false) == null, null);

        System.out.println("== fail-closed ==");
        ck("本机未设 PIN → 409（不得 fail-open）",
                code(ShareNet.authVerdict(cur, "1234", "", false)) == 409, null);
        ck("本机 PIN 为 null → 409",
                code(ShareNet.authVerdict(cur, "1234", null, false)) == 409, null);
        // 旧版分支即使本机没 PIN 也只看 legacy：保持与 Windows 侧一致
        ck("旧版+legacy+本机无PIN → 放行（只进收件箱）",
                ShareNet.authVerdict(old, "", "", true) == null, null);

        System.out.println("== 错误文案 ==");
        ck("409 文案提到旧版/未设 PIN",
                ShareNet.authErrorText(409).length() > 0, null);
        ck("403 文案是 PIN 不正确",
                "PIN 不正确".equals(ShareNet.authErrorText(403)), null);

        System.out.println("== 推送 PIN 补全（resolvePushPin） ==");
        java.util.List<ShareNet.Peer> known = new java.util.ArrayList<ShareNet.Peer>();
        ShareNet.Peer kp = new ShareNet.Peer();
        kp.id = "peer-a"; kp.ip = "10.0.0.2"; kp.pin = "5678";
        known.add(kp);
        ck("只传 ip 时从已知 peers 补 PIN",
                "5678".equals(ShareNet.resolvePushPin("", "peer-a", "10.0.0.2", known)), null);
        ck("只传 ip（id 为空）也补 PIN",
                "5678".equals(ShareNet.resolvePushPin(null, "", "10.0.0.2", known)), null);
        ck("显式 PIN 优先，不被 peers 里的值覆盖",
                "1234".equals(ShareNet.resolvePushPin("1234", "peer-a", "10.0.0.2", known)), null);
        ck("对端不在 peers 且未给 PIN → 仍返回空（不 fail-open）",
                "".equals(ShareNet.resolvePushPin("", "nobody", "10.9.9.9", known)), null);
        ck("畸形显式 PIN 回退 peers 补全",
                "5678".equals(ShareNet.resolvePushPin("ab", "peer-a", "10.0.0.2", known)), null);

        System.out.println("== 子网定向广播掩码（D11） ==");
        ck("/16 下 172.16.3.10 的定向广播是 172.16.255.255",
                "172.16.255.255".equals(ShareNet.subnetBroadcast("172.16.3.10", 16)),
                ShareNet.subnetBroadcast("172.16.3.10", 16));
        ck("/24 下 192.168.16.50 的定向广播是 192.168.16.255",
                "192.168.16.255".equals(ShareNet.subnetBroadcast("192.168.16.50", 24)),
                ShareNet.subnetBroadcast("192.168.16.50", 24));
        ck("/21 下 10.1.5.20 的定向广播是 10.1.7.255（不靠末位改 255）",
                "10.1.7.255".equals(ShareNet.subnetBroadcast("10.1.5.20", 21)),
                ShareNet.subnetBroadcast("10.1.5.20", 21));
        ck("回环地址不算定向广播", ShareNet.subnetBroadcast("127.0.0.1", 8) == null, null);
        ck("/32 无子网广播返回 null", ShareNet.subnetBroadcast("10.0.0.5", 32) == null, null);
        ck("非法 IP 返回 null", ShareNet.subnetBroadcast("abc", 24) == null, null);
        ck("prefixLen 越界返回 null",
                ShareNet.subnetBroadcast("10.0.0.5", -1) == null
                        && ShareNet.subnetBroadcast("10.0.0.5", 33) == null, null);

        System.out.println("== 分享回执 / 收件箱辅助纯逻辑（D6/D7） ==");
        ck("收件箱合法动作仅 keep/overwrite/rename",
                ShareNet.isValidInboxAction("keep") && ShareNet.isValidInboxAction("overwrite")
                        && ShareNet.isValidInboxAction("rename")
                        && !ShareNet.isValidInboxAction("overwrit")
                        && !ShareNet.isValidInboxAction("")
                        && !ShareNet.isValidInboxAction(null), null);
        String pd = ShareNet.partialDropReason("第2段（缺场景参数）");
        ck("部分丢段原因标明部分未采用且含丢段详情",
                pd.startsWith("部分段未采用") && pd.contains("第2段（缺场景参数）"), pd);
        ck("规则不支持原因文案明确点出 Android 与规则",
                ShareNet.ANDROID_RULES_REASON.contains("Android")
                        && ShareNet.ANDROID_RULES_REASON.contains("规则"), null);
        ck("全丢（accepted/pending 均空且有 dropped）不算送达",
                !ShareNet.pushDelivered(true, 0, 0, 1), null);
        ck("部分成功（accepted 非空）算送达", ShareNet.pushDelivered(true, 1, 0, 1), null);
        ck("只进收件箱（pending 非空）算送达", ShareNet.pushDelivered(true, 0, 1, 0), null);
        ck("HTTP/引擎层 ok=false 一律不算送达",
                !ShareNet.pushDelivered(false, 1, 1, 0), null);

        java.util.List<String> acc1 = java.util.Arrays.asList("🔀 半可用");
        java.util.List<String> pend0 = new java.util.ArrayList<String>();
        java.util.List<String> drop1 = java.util.Arrays.asList(
                "半可用（" + ShareNet.partialDropReason("第2段（缺场景参数）") + "）");
        String mPart = ShareNet.buildPushMessage(true, "对端", acc1, pend0, drop1);
        ck("部分丢段推送文案既含已推送又含丢段原因",
                mPart.startsWith("已推送给 对端：") && mPart.contains("第2段（缺场景参数）"), mPart);
        String mAllDrop = ShareNet.buildPushMessage(false, "对端",
                new java.util.ArrayList<String>(), new java.util.ArrayList<String>(), drop1);
        ck("全丢推送文案不以「已推送给」开头且带原因",
                !mAllDrop.startsWith("已推送给") && mAllDrop.contains("第2段（缺场景参数）"), mAllDrop);

        System.out.println("\n结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
