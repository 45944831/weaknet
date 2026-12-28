package com.weaknet.app;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Android 报告导出格式（HTML / CSV）纯 JDK 回归。
 * 对齐桌面版 tests/test_report_export_formats.py：三种格式同源、不重算、转义防注入。
 */
public class _ReportExportFormatsTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name + (extra == null ? "" : "  | " + extra)); }
        else { fail++; System.out.println("  FAIL  " + name + (extra == null ? "" : "  <- " + extra)); }
    }

    static boolean has(String text, String... parts) {
        for (String p : parts) if (text.indexOf(p) < 0) return false;
        return true;
    }

    @SuppressWarnings("unchecked")
    public static void main(String[] args) {
        System.out.println("== ReportGen HTML / CSV 导出格式 ==");
        Map<String, Object> s = _ReportGenTest.status();
        String md = ReportGen.build(s);
        String html = ReportGen.buildHtml(s);
        String csv = ReportGen.buildCsv(s);

        ck("HTML 自包含且无脚本", has(html, "<!DOCTYPE html>", "<meta charset=\"utf-8\">",
                "<style>", "<h1>", "<table>", "<th>", "<td>")
                && html.indexOf("<script") < 0 && html.indexOf("http://") < 0, null);
        ck("HTML 与 Markdown 同源数字", has(html, "1.1.19", "9990e03d")
                && has(md, "1.1.19", "9990e03d"), null);
        ck("CSV 三列表头与真值", has(csv, "key,value,note\n", "version,1.1.19",
                "spec_hash,9990e03d", "stat.total,0", "redacted,true"), null);
        ck("分发器与直调一致", ReportGen.buildForFormat("html", s).equals(html)
                && ReportGen.buildForFormat(".HTML", s).equals(html)
                && ReportGen.buildForFormat("csv", s).equals(csv)
                && ReportGen.buildForFormat("md", s).equals(md)
                && ReportGen.buildForFormat(null, s).equals(md), null);
        ck("按格式生成文件名", ReportGen.defaultFilename("20261228_200000", "html")
                .equals("WeakNet测试报告_20261228_200000.html")
                && ReportGen.defaultFilename("20261228_200000", "csv")
                .equals("WeakNet测试报告_20261228_200000.csv")
                && ReportGen.defaultFilename("20261228_200000").endsWith(".md"), null);

        // 注入转义：事件文案里的 <script> 不得原样进 HTML
        Map<String, Object> dirty = _ReportGenTest.status();
        List<Object> evs = new ArrayList<Object>();
        evs.add(_ReportGenTest.map("type", "config", "msg", "<script>alert(1)</script>", "t", "20:00:00"));
        dirty.put("events", evs);
        String dh = ReportGen.buildHtml(dirty);
        int at = dh.indexOf("script");
        ck("HTML 转义事件文本", dh.indexOf("<script") < 0 && dh.indexOf("&lt;script") >= 0,
                at >= 0 ? dh.substring(Math.max(0, at - 30), Math.min(dh.length(), at + 60)) : "no script token");

        // CSV 特殊字符按 RFC 4180 引号包裹 + IP 脱敏
        Map<String, Object> quirky = _ReportGenTest.status();
        quirky.put("profile", _ReportGenTest.profile("a,b\"c", "latency_down_ms", 150));
        String qc = ReportGen.buildCsv(quirky);
        ck("CSV 逗号/引号转义", qc.indexOf("\"a,b\"\"c\"") >= 0, null);
        ck("CSV 单元格转义", ReportGen.csvCell("a,b").equals("\"a,b\"")
                && ReportGen.csvCell("a\"b").equals("\"a\"\"b\"")
                && ReportGen.csvCell("plain").equals("plain"), null);
        Map<String, Object> ipSnap = _ReportGenTest.status();
        List<Object> ipevs = new ArrayList<Object>();
        ipevs.add(_ReportGenTest.map("type", "connect", "msg", "建连 10.0.0.1:443", "t", "20:00:00"));
        ipSnap.put("events", ipevs);
        ck("HTML/CSV 同样脱敏 IP", !ReportGen.buildHtml(ipSnap).contains("10.0.0.1:443")
                && !ReportGen.buildCsv(ipSnap).contains("10.0.0.1:443"), null);

        System.out.println("PASS " + pass + " / FAIL " + fail);
        if (fail > 0) System.exit(1);
    }
}
