package com.weaknet.app;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * ReportGen.java 的纯 JDK 回归。对齐桌面版 tests/test_report_gen.py 的关键断言：
 *   1) 8 段结构齐全
 *   2) stopped-limit（测完停限速）不误报「全程直连」，且列出测过的场景序列
 *   3) 场景序列按发生先后（events 是最新在前，要翻回正序）
 *   4) 参数快照只列非默认项、带中文 label 与说明
 *   5) 脏数据/空快照不崩
 * 输入用 Map/List（android.jar 的 org.json 是 Stub，纯 JDK 跑不了）。
 */
public class _ReportGenTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name + (extra == null ? "" : "  | " + extra)); }
        else { fail++; System.out.println("  FAIL  " + name + (extra == null ? "" : "  <- " + extra)); }
    }

    static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<String, Object>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }

    static Map<String, Object> profile(String name, Object... kv) {
        Map<String, Object> p = map(kv);
        p.put("name", name);
        return p;
    }

    static Map<String, Object> status() {
        Map<String, Object> s = map(
            "version", "1.1.19", "build", 129, "spec_hash", "9990e03d",
            "profile", profile("直连（不限制）"),
            "preset_key", "direct", "limit_on", false, "gate_open", true,
            "vpn_active", false,
            "listen", map("host", "127.0.0.1", "port", 8888),
            "scope", map("mode", "all", "list", new ArrayList<Object>()),
            "stats", map("total", 0L, "active", 0L, "up", 0L, "down", 0L,
                         "bypass", 0L, "uptime", 0L),
            "events", new ArrayList<Object>(),
            "generated_at", "2026-11-19 19:00:00");
        return s;
    }

    static List<Object> events(String... msgs) {
        List<Object> a = new ArrayList<Object>();
        for (String m : msgs) {
            if (m.startsWith("@")) {
                String[] p = m.substring(1).split(":", 2);
                a.add(map("type", p[0], "msg", p.length > 1 ? p[1] : "", "t", "19:00:00"));
            } else {
                a.add(map("type", "config", "msg", m, "t", "19:00:00"));
            }
        }
        return a;
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> statsOf(Map<String, Object> s) {
        return (Map<String, Object>) s.get("stats");
    }

    static boolean has(String text, String... parts) {
        for (String p : parts) if (text.indexOf(p) < 0) return false;
        return true;
    }

    public static void main(String[] args) {
        System.out.println("== ReportGen 报告生成器 ==");

        // 1) 结构完整
        String r0 = ReportGen.build(status());
        ck("8 段结构齐全", has(r0, "一句话结论", "测试概况", "流量统计", "参数快照",
                "事件汇总", "口径说明", "产物指纹"), null);
        ck("表头与平台", r0.startsWith("# WeakNet 弱网测试报告") && r0.contains("| 平台 | Android |"), null);
        ck("口径说明含丢包停顿", r0.contains("不是 TCP 重传语义"), null);
        ck("指纹含 spec_hash", r0.contains("9990e03d"), null);

        // 2) stopped-limit 不误报直连（events 最新在前）
        Map<String, Object> s1 = status();
        s1.put("last_profile", profile("高丢包（30% 丢包）", "loss_pct", 30.0));
        s1.put("events", events(
                "停止限速（恢复直连）",
                "切换场景：高丢包（30% 丢包）",
                "切换场景：4G LTE",
                "切换场景：直连（不限制）"));
        statsOf(s1).put("total", 3L); statsOf(s1).put("down", 4096L);
        statsOf(s1).put("uptime", 30L);
        String r1 = ReportGen.build(s1);
        ck("停限速后不误报全程直连",
                r1.contains("本次依次测过") && !r1.contains("当前**未开启限速（直连）**，共"), null);
        ck("场景序列正序", r1.contains("直连（不限制） → 4G LTE → 高丢包（30% 丢包）"), null);
        ck("最后一次生效参数入表", r1.contains("丢包率") && r1.contains("30"), null);

        // 3) 非默认参数只列改动项、带 label 与单位
        Map<String, Object> s2 = status();
        s2.put("profile", profile("自定义", "latency_down_ms", 150, "down_kbps", 8000));
        s2.put("limit_on", true);
        String r2 = ReportGen.build(s2);
        ck("非默认参数带单位", has(r2, "下行延迟", "150 ms", "下行带宽", "8000 kbps"), null);
        ck("默认参数不占篇幅", r2.indexOf("DNS失败") < 0, null);

        // 4) 故障注入要点名（config 不算故障）
        Map<String, Object> s3 = status();
        s3.put("limit_on", true);
        s3.put("events", events("@dns:模拟 DNS 故障", "@disconnect:模拟断连", "切换场景"));
        String r3 = ReportGen.build(s3);
        ck("故障事件点名", has(r3, "DNS 故障", "模拟断连"), null);

        // 5) 主界面「开始弱网测试」与各入口组合文案都得认（真机报告暴露的 bug）
        Map<String, Object> s5 = status();
        s5.put("last_profile", profile("5G（良好覆盖）", "latency_down_ms", 20.0));
        s5.put("events", events(
                "停止弱网测试（场景保留：5g）",
                "@disconnect:模拟断连：内网网关",
                "开始弱网测试：5G（良好覆盖）"));
        statsOf(s5).put("total", 80L); statsOf(s5).put("down", 326756L);
        statsOf(s5).put("up", 153763L); statsOf(s5).put("uptime", 99L);
        String r5 = ReportGen.build(s5);
        ck("主入口场景入序列", r5.contains("5G（良好覆盖）")
                && !r5.contains("(仅直连，未施加弱网)"),
                r5.contains("(仅直连，未施加弱网)") ? "仍误报仅直连" : null);
        ck("未生效选择不算落地", ReportGen.sceneName("选择场景（未开启限速，未生效）：4G LTE").length() == 0
                && ReportGen.sceneName("开始弱网测试：5G（良好覆盖）").equals("5G（良好覆盖）"), null);
        List<String> seq = ReportGen.sceneSequence(map("events", events(
                "开始播放组合「弱网三连」：3 段",
                "飘窗切换场景：高丢包（30% 丢包）",
                "开始弱网测试：5G（良好覆盖）",
                "开始弱网测试：5G（良好覆盖）")));
        ck("主入口+组合文案正序去重", seq.size() == 3
                && seq.get(0).equals("5G（良好覆盖）")
                && seq.get(2).equals("弱网三连"), String.valueOf(seq));

        // 6) 脏数据/空快照不崩
        String r4 = ReportGen.build(new LinkedHashMap<String, Object>());
        ck("空快照不崩", r4.contains("测试报告") && r4.contains("没有记录到事件"), null);
        ck("默认文件名", ReportGen.defaultFilename("20261119_190000")
                .equals("WeakNet测试报告_20261119_190000.md"), null);

        // 7) 解读总结（给开发的一眼定位）
        ck("解读总结段存在", r0.contains("## 解读总结（给开发）")
                && has(r0, "**数据有效性**", "**关注点**", "**下一步**"), null);
        Map<String, Object> s6 = status();
        List<String> i6 = ReportGen.interpretation(s6, new LinkedHashMap<String, Integer>(),
                new ArrayList<String>(), profile("直连（不限制）"));
        String i6s = ReportGen.join(i6, "\n");
        ck("空跑判为不可用并给补测步骤", i6s.contains("不能用于评估弱网效果")
                && i6s.contains("开启接管"), null);

        Map<String, Object> s7 = status();
        s7.put("limit_on", false);
        s7.put("last_profile", profile("4G 弱网", "latency_down_ms", 150, "down_kbps", 8000));
        s7.put("events", events("开始弱网测试：4G 弱网", "@disconnect:模拟断连",
                "@error:连接重置", "@error:超时"));
        statsOf(s7).put("total", 12L); statsOf(s7).put("active", 2L);
        statsOf(s7).put("bypass", 512L); statsOf(s7).put("uptime", 30L);
        Map<String, Integer> c7 = ReportGen.summarizeEvents(s7);
        List<String> i7 = ReportGen.interpretation(s7, c7,
                ReportGen.sceneSequence(s7), ReportGen.testedProfile(s7));
        String i7s = ReportGen.join(i7, "\n");
        ck("有效判定+故障次数+参数变更+停限速提醒", i7s.contains("**有效**")
                && i7s.contains("模拟断连×1") && i7s.contains("4G 弱网")
                && i7s.contains("下行延迟=150ms") && i7s.contains("导出时限速已停止"), null);
        ck("错误事件与活跃/直通流量进关注点", i7s.contains("出现 2 次错误事件")
                && i7s.contains("活跃连接未结束") && i7s.contains("直通流量未计入"), null);

        // 8) 真机回归：场景事件被环形缓冲挤出，靠 last_profile 兜底判有效
        Map<String, Object> s8 = status();
        s8.put("limit_on", true);
        s8.put("preset_key", "high_loss");
        s8.put("last_profile", profile("高丢包（30% 丢包）", "latency_down_ms", 150.0, "loss_pct", 30.0));
        List<Object> ev8 = new ArrayList<Object>();
        for (int i = 0; i < 5; i++) ev8.add(map("type", "connect", "msg", "TCP ...", "t", "11:00:00"));
        for (int i = 0; i < 3; i++) ev8.add(map("type", "error", "msg", "连接失败", "t", "11:00:01"));
        s8.put("events", ev8);
        statsOf(s8).put("total", 121L); statsOf(s8).put("down", 2000L);
        statsOf(s8).put("up", 1000L); statsOf(s8).put("uptime", 300L);
        String r8 = ReportGen.build(s8);
        ck("事件挤出时仍判有效且用 last_profile 兜底", r8.contains("**有效**")
                && !r8.contains("可能全程直连") && r8.contains("高丢包")
                && r8.contains("环形缓冲覆盖"), null);
        ck("概况表场景不误报仅直连", !r8.contains("(仅直连，未施加弱网)"), null);

        // 9) 工具函数
        ck("humanBytes", ReportGen.humanBytes(1024).equals("1.0 KB")
                && ReportGen.humanBytes(1048576).equals("1.00 MB"), null);
        ck("humanDuration", ReportGen.humanDuration(125).equals("2 分 5 秒"), null);
        ck("cell 转义竖线", ReportGen.cell("a|b").equals("a\\|b"), null);

        // 10) 全量故障计数（C4：events 只给最近 60 条，故障次数不能跟着截断）
        Map<String, Object> s9 = status();
        s9.put("fault_counts_full", map("dns", 7, "disconnect", 3, "connect", 120));
        s9.put("events", events("切换场景：4G LTE", "@error:连接失败"));
        statsOf(s9).put("total", 5L);
        String r9 = ReportGen.build(s9);
        ck("全量故障计数优先于 events", has(r9, "DNS 故障×7", "模拟断连×3", "| DNS 故障 | 7 |"), null);
        ck("全量计数不被 events 覆盖", ReportGen.summarizeEvents(s9).get("dns").equals(7), null);
        Map<String, Object> s10 = status();
        s10.put("events", events("@dns:模拟 DNS 故障", "切换场景：4G LTE"));
        statsOf(s10).put("total", 3L);   // 0 连接时判「empty」，不会输出故障次数
        String r10 = ReportGen.build(s10);
        ck("缺字段时回退 events 统计", r10.contains("DNS 故障×1"), null);
        ck("选择场景不算落地", ReportGen.sceneName("选择场景：4G LTE").length() == 0
                && ReportGen.sceneName("切换场景：4G LTE").equals("4G LTE"), null);

        // 11) 口径说明 5 条与桌面版逐字一致（N2 / L4）
        String[] caveats = {
            "延迟是**逐包注入**的，不是只在建连时加一次；一次往返约等于上行延迟 + 下行延迟。",
            "丢包由停顿（`stall_ms`）实现，**不是 TCP 重传语义**——别按重传模型去推断吞吐。",
            "新快照的上下行字节为本地 write/drain 或 write/flush 成功量，不代表对端应用已接收；"
                    + "计入负载与改写后的 HTTP 头，不含直通流量及 IP/TCP 头。旧快照沿用其原采集口径。",
            "五类故障（断连 / DNS / 超时 / 拒连 / 网络切换）取**累计计数**，"
                    + "不受 300 条事件环形缓冲影响；其余事件仍是最新 300 条的快照。",
            "运行时长是**引擎本次启动**至今的时间；「测试会话」的已运行时间才是本次测试的时长。"
        };
        for (int i = 0; i < caveats.length; i++) {
            ck("口径说明第 " + (i + 1) + " 条与桌面版逐字一致",
                    r0.contains("- " + caveats[i]), null);
        }

        // 12) fault_counts_full 预填 0 值键不得误报「注入了故障」
        Map<String, Object> s11 = status();
        s11.put("fault_counts_full", map("connect", 5, "dns", 0, "disconnect", 0,
                "timeout", 0, "reject", 0, "flap", 0));
        s11.put("events", events("切换场景：4G LTE"));
        statsOf(s11).put("total", 5L);
        String r11 = ReportGen.build(s11);
        ck("0 值故障键不误报注入", !r11.contains("注入了") && !r11.contains("故障注入")
                && !r11.contains("模拟断连×"), null);

        Map<String, Object> s12 = status();
        s12.put("fault_counts_full", map("dns", 2, "disconnect", 0));
        s12.put("events", events("切换场景：4G LTE"));
        statsOf(s12).put("total", 5L);
        String r12 = ReportGen.build(s12);
        ck("正数故障键照常点名", has(r12, "注入了DNS 故障", "DNS 故障×2")
                && !r12.contains("模拟断连×"), null);

        // 13) 整份报告脱敏：规则与桌面版 report_gen.redact_text 一致
        ck("正常 IPv4 掩成前两段",
                ReportGen.redactText("建连 192.168.1.100:443").equals("建连 192.168.x.x:443"),
                ReportGen.redactText("建连 192.168.1.100:443"));
        ck("句尾的 . 不挡掩码",
                ReportGen.redactText("host 10.0.0.1.").equals("host 10.0.x.x."),
                ReportGen.redactText("host 10.0.0.1."));
        ck("五段只掩前四段，第五段按独立串保留",
                ReportGen.redactText("10.0.0.1.2").equals("10.0.x.x.2"),
                ReportGen.redactText("10.0.0.1.2"));
        ck("全数字 IPv6 也脱敏（8 组标准地址）",
                ReportGen.redactText("1111:2222:3333:4444:5555:6666:7777:8888")
                        .equals("1111:****"),
                ReportGen.redactText("1111:2222:3333:4444:5555:6666:7777:8888"));
        ck("时间戳不被当成 IPv6",
                ReportGen.redactText("19:00:00").equals("19:00:00"),
                ReportGen.redactText("19:00:00"));
        ck("版本号保留（v / 版本 前缀，首段 1~9）",
                ReportGen.redactText("v1.2.3.4 与 版本 1.2.3").equals("v1.2.3.4 与 版本 1.2.3"),
                ReportGen.redactText("v1.2.3.4 与 版本 1.2.3"));
        ck("v10.0.0.1 是真实 IP，不按版本号放过",
                ReportGen.redactText("v10.0.0.1").equals("v10.0.x.x"),
                ReportGen.redactText("v10.0.0.1"));
        ck("回环 127.0.0.1 保留",
                ReportGen.redactText("监听 127.0.0.1:8888").equals("监听 127.0.0.1:8888"),
                ReportGen.redactText("监听 127.0.0.1:8888"));
        ck("监听地址 0.0.0.0 保留",
                ReportGen.redactText("0.0.0.0").equals("0.0.0.0"),
                ReportGen.redactText("0.0.0.0"));
        ck("域名不动",
                ReportGen.redactText("mirrors.tuna.tsinghua.edu.cn")
                        .equals("mirrors.tuna.tsinghua.edu.cn"),
                ReportGen.redactText("mirrors.tuna.tsinghua.edu.cn"));
        ck("非法段（>255）不动",
                ReportGen.redactText("999.1.1.1").equals("999.1.1.1"),
                ReportGen.redactText("999.1.1.1"));

        // 整份报告（不只是工具函数）：事件里的对端 IP 必须已被掩掉
        Map<String, Object> s13 = status();
        s13.put("events", events("@connect:TCP 10.1.2.3:5555 → 93.184.216.34:443"));
        statsOf(s13).put("total", 1L);
        String r13 = ReportGen.build(s13);
        ck("build() 输出已脱敏，不含完整对端 IP",
                !r13.contains("93.184.216.34") && !r13.contains("10.1.2.3")
                        && has(r13, "10.1.x.x", "93.184.x.x"), null);

        // 14) 测试会话：历史连接不能冒充本次样本（外部审查）
        Map<String, Object> s14 = status();
        s14.put("limit_on", true);
        s14.put("last_profile", profile("4G LTE"));
        s14.put("events", events("测试会话 #3 开始"));
        statsOf(s14).put("total", 12L);      // 引擎累计：全是开始测试前的
        statsOf(s14).put("up", 1000L);
        statsOf(s14).put("down", 2000L);
        s14.put("session", map("seq", 3, "started_at", 1700000000L, "elapsed", 20L,
                "total", 0L, "up", 0L, "down", 0L, "bypass", 0L,
                "faults", map("timeout", 0)));
        Map<String, Integer> c14 = ReportGen.summarizeEvents(s14);
        String i14 = ReportGen.join(ReportGen.interpretation(s14, c14,
                ReportGen.sceneSequence(s14), ReportGen.testedProfile(s14)), "\n");
        ck("本次零流量：历史连接不算有效样本",
                i14.contains("不能用于评估弱网效果") && i14.contains("历史连接"), null);
        String r14 = ReportGen.build(s14);
        ck("流量表标本次增量并另列累计",
                r14.contains("本次测试增量") && r14.contains("本次连接数")
                        && r14.contains("引擎累计连接"), null);
        ck("流量表实际读取会话数值，累计只作参考",
                r14.contains("| 本次连接数 | 0 |") && r14.contains("| 引擎累计连接（参考） | 12 |")
                && r14.contains("| 本次下行字节 | 0 B（0 B） |"), null);

        // 15) 会话增量：结论/有效性只看本次
        Map<String, Object> s15 = status();
        s15.put("limit_on", true);
        s15.put("last_profile", profile("4G LTE"));
        s15.put("events", events("测试会话 #4 开始", "切换场景：4G LTE"));
        statsOf(s15).put("total", 100L);
        s15.put("session", map("seq", 4, "started_at", 1700000100L, "elapsed", 30L,
                "total", 7L, "up", 300L, "down", 400L, "bypass", 0L,
                "faults", map("timeout", 2)));
        Map<String, Integer> c15 = ReportGen.summarizeEvents(s15);
        String i15 = ReportGen.join(ReportGen.interpretation(s15, c15,
                ReportGen.sceneSequence(s15), ReportGen.testedProfile(s15)), "\n");
        ck("会话增量进结论与故障计数",
                i15.contains("捕获 7 条连接") && i15.contains("黑洞超时×2")
                        && !i15.contains("100 条连接"), null);

        // 16) 复审 05：空闲周期断网（只有 flap 事件、零连接零字节）不算有效样本
        Map<String, Object> s16 = status();
        s16.put("limit_on", true);
        s16.put("profile", profile("周期断网"));
        s16.put("events", events("测试会话 #5 开始", "@flap:网络切换：全部连接中断 1s"));
        s16.put("session", map("seq", 5, "started_at", 1700000200L, "elapsed", 10L,
                "total", 0L, "up", 0L, "down", 0L, "bypass", 0L,
                "faults", map("flap", 1)));
        Map<String, Integer> c16 = ReportGen.summarizeEvents(s16);
        String i16 = ReportGen.join(ReportGen.interpretation(s16, c16,
                ReportGen.sceneSequence(s16), ReportGen.testedProfile(s16)), "\n");
        ck("空闲周期断网不算有效样本",
                i16.contains("不能用于评估弱网效果") && !i16.contains("**有效**"), null);
        ck("空闲周期断网结论不说存量连接参与",
                ReportGen.build(s16).contains("尚未捕获"), null);

        // 17) 复审 05：纯直连配置 + 有字节 → 基线（direct），不是「有效」
        Map<String, Object> s17 = status();
        s17.put("limit_on", false);
        s17.put("profile", profile("直连（不限制）"));
        s17.put("events", events("测试会话 #6 开始", "切换场景：直连（不限制）"));
        s17.put("session", map("seq", 6, "started_at", 1700000300L, "elapsed", 10L,
                "total", 0L, "up", 10L, "down", 0L, "bypass", 0L,
                "faults", map()));
        Map<String, Integer> c17 = ReportGen.summarizeEvents(s17);
        String i17 = ReportGen.join(ReportGen.interpretation(s17, c17,
                ReportGen.sceneSequence(s17), ReportGen.testedProfile(s17)), "\n");
        ck("纯直连只标基线不判有效",
                i17.contains("可能全程直连") && !i17.contains("**有效**"), null);

        // 18) P2-1：Android 报告补「### 闭环触发时间线」，标题与消息顺序对齐 Windows
        Map<String, Object> s18 = status();
        s18.put("closed_loop_events", Arrays.asList(
                map("t", "12:00:01", "metric", "rtt_ms", "op", ">=", "threshold", 300,
                        "value", 828, "action", "5g", "samples", 3)));
        String r18 = ReportGen.build(s18);
        ck("闭环触发时间线小节与字段顺序",
                r18.contains("### 闭环触发时间线")
                        && r18.contains("组合按实测结果自动换段 / 停止的决策（按发生顺序，共 1 次）：")
                        && r18.contains("闭环触发：rtt_ms \\>= 300（实测 828）→ 5g")
                        && r18.contains("- `[12:00:01]`"),
                r18.substring(Math.max(0, r18.indexOf("### 闭环触发时间线"))));
        Map<String, Object> s19 = status();
        s19.put("events", events("闭环触发：fault_count >= 2（实测 2）→ stop"));
        ck("闭环时间线回退事件流", ReportGen.build(s19).contains("### 闭环触发时间线"), null);
        ck("闭环时间线为空不输出空小节",
                !ReportGen.build(status()).contains("### 闭环触发时间线"), null);

        System.out.println("\n结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
