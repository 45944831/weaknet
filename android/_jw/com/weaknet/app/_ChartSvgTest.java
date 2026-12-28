package com.weaknet.app;

import java.util.ArrayList;
import java.util.List;

/** 实时 RTT 曲线 SVG 导出回归：自包含、无脚本、转义、坐标与图例同源。 */
public class _ChartSvgTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String detail) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + "  <- " + detail); }
    }

    static List<long[]> samples(long... rtt) {
        List<long[]> out = new ArrayList<long[]>();
        for (int i = 0; i < rtt.length; i++) out.add(new long[]{1000L + i * 200L, rtt[i]});
        return out;
    }

    public static void main(String[] args) {
        System.out.println("== _ChartSvgTest ==");
        ck("niceCeil 1/2/5 档位", ChartSvg.niceCeil(0) == 1.0
                && ChartSvg.niceCeil(12) == 20.0
                && ChartSvg.niceCeil(250) == 500.0,
                ChartSvg.niceCeil(12) + "/" + ChartSvg.niceCeil(250));
        ck("scaleOf 空样本给 1", ChartSvg.scaleOf(new ArrayList<long[]>()) == 1.0,
                String.valueOf(ChartSvg.scaleOf(new ArrayList<long[]>())));
        ck("scaleOf 峰值留 20% 余量", ChartSvg.scaleOf(samples(50, 100, 80)) == 200.0,
                String.valueOf(ChartSvg.scaleOf(samples(50, 100, 80))));

        String empty = ChartSvg.renderSvg(new ArrayList<long[]>());
        ck("空样本不画折线、仍有网格与图例",
                empty.startsWith("<svg ") && empty.endsWith("</svg>")
                        && empty.indexOf("<path") < 0 && empty.indexOf("等待采样") >= 0, empty);
        String one = ChartSvg.renderSvg(samples(120));
        ck("单点样本不画折线", one.indexOf("<path") < 0, one);

        String svg = ChartSvg.renderSvg(samples(50, 120, 80));
        ck("多样本画出折线且纵轴刻度来自同一上限",
                svg.indexOf("<path d=\"M ") >= 0 && svg.indexOf("200 ms") >= 0,
                svg);
        ck("图例含真实峰值与最新值",
                svg.indexOf("峰值 120 ms") >= 0 && svg.indexOf("最新 80 ms") >= 0, svg);
        String withoutXmlns = svg.replace("xmlns=\"http://www.w3.org/2000/svg\"", "");
        ck("自包含无脚本与外链",
                svg.indexOf("<script") < 0 && withoutXmlns.indexOf("http://") < 0
                        && withoutXmlns.indexOf("https://") < 0
                        && svg.indexOf("xmlns=\"http://www.w3.org/2000/svg\"") >= 0, svg);
        ck("XML 转义防注入",
                ChartSvg.xmlEscape("<script>&\"'").equals("&lt;script&gt;&amp;&quot;&apos;"),
                ChartSvg.xmlEscape("<script>&\"'"));

        ck("文件名清洗并带时间戳",
                ChartSvg.defaultFilename("20261228_123456").equals("weaknet_rtt_20261228_123456.svg")
                        && ChartSvg.defaultFilename("../evil").equals("weaknet_rtt_evil.svg")
                        && ChartSvg.defaultFilename("").equals("weaknet_rtt_latest.svg"),
                ChartSvg.defaultFilename("../evil"));
        ck("自定义尺寸仍有效",
                ChartSvg.renderSvg(samples(10, 20), 320, 120, 4).indexOf("viewBox=\"0 0 320 120\"") >= 0,
                "size");

        System.out.println("结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
