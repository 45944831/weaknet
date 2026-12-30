package com.weaknet.app;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * 实时 RTT 曲线 SVG 导出（与 Windows 端 gui/chart.py render_svg 对齐的能力）。
 *
 * 数据真源：WeakNet.I.rttSamples 的 {MonoClock.millis(), rtt_ms}，与闭环触发
 * rtt_ms 指标完全同源，不另起一套采集口径。Windows 端曲线画的是下行/上行速率，
 * Android 端画的是实测往返 RTT（毫秒）——两端都导出自包含、无脚本、无外链的 SVG。
 * 轻量定位：只画 RTT 折线与网格刻度，不含分段色带与闭环竖线 marks，
 * 与 Windows 实时速率曲线图并不等价（范围说明见 docs/guide.md）。
 *
 * 纯 JDK 类：不碰 android.* / org.json，可在 _jw 单测里直接跑。
 */
public final class ChartSvg {
    public static final int DEFAULT_WIDTH = 640;
    public static final int DEFAULT_HEIGHT = 220;
    public static final int DEFAULT_PAD = 6;
    private static final double HEADROOM = 1.2;

    private ChartSvg() {}

    /** 上界取到 1/2/5×10^n，刻度好看；v<=0 时给 1 避免除零。 */
    public static double niceCeil(double v) {
        if (v <= 0 || Double.isNaN(v) || Double.isInfinite(v)) return 1.0;
        double exp = Math.floor(Math.log10(v));
        double base = Math.pow(10.0, exp);
        double[] mult = {1.0, 2.0, 5.0, 10.0};
        for (double m : mult) {
            if (v <= m * base) return m * base;
        }
        return 10.0 * base;
    }

    /** 纵轴上限：峰值 × 余量后向上取整；空样本返回 1。 */
    public static double scaleOf(List<long[]> samples) {
        if (samples == null || samples.isEmpty()) return 1.0;
        double peak = 0;
        for (long[] s : samples) {
            if (s != null && s.length >= 2 && s[1] > peak) peak = s[1];
        }
        return niceCeil(peak * HEADROOM);
    }

    /** 图例：真实峰值与最新 RTT 一起显示，避免超出上界的值被误读。 */
    public static String legend(List<long[]> samples, double yMax) {
        if (samples == null || samples.isEmpty()) return "实时 RTT 曲线：等待采样…";
        double peak = 0;
        long latest = 0;
        int n = 0;
        for (long[] s : samples) {
            if (s == null || s.length < 2) continue;
            if (s[1] > peak) peak = s[1];
            latest = s[1];
            n++;
        }
        if (n == 0) return "实时 RTT 曲线：等待采样…";
        return String.format(Locale.US,
                "最近 %d 个样本 · 上限 %.0f ms · 峰值 %.0f ms · 最新 %.0f ms",
                n, yMax, peak, (double) latest);
    }

    /** 与 gui/chart.py 同样的 XML 转义，防事件标签/名称注入 SVG。 */
    public static String xmlEscape(Object v) {
        String s = v == null ? "" : String.valueOf(v);
        return s.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\"", "&quot;")
                .replace("'", "&apos;");
    }

    /**
     * 把当前 RTT 采样渲染成自包含 SVG（无脚本、无外链、可离线归档）。
     * 少于 2 个有效样本时只画网格与图例，不画折线。
     */
    public static String renderSvg(List<long[]> samples, int width, int height, int pad) {
        int w = width > 2 * DEFAULT_PAD ? width : DEFAULT_WIDTH;
        int h = height > 2 * DEFAULT_PAD ? height : DEFAULT_HEIGHT;
        int p = pad >= 0 && pad * 2 < Math.min(w, h) ? pad : DEFAULT_PAD;
        double yMax = scaleOf(samples);
        List<long[]> vals = new ArrayList<long[]>();
        if (samples != null) {
            for (long[] s : samples) if (s != null && s.length >= 2) vals.add(s);
        }
        StringBuilder out = new StringBuilder();
        out.append("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 ")
                .append(w).append(' ').append(h).append("\" width=\"")
                .append(w).append("\" height=\"").append(h).append("\">\n");
        out.append("<rect width=\"100%\" height=\"100%\" fill=\"#FFFFFF\"/>\n");
        for (int i = 0; i <= 2; i++) {
            double frac = i / 2.0;
            double y = p + (h - 2 * p) * (1.0 - frac);
            out.append(String.format(Locale.US,
                    "<line x1=\"%d\" y1=\"%.1f\" x2=\"%d\" y2=\"%.1f\" stroke=\"#E3E9F2\"/>\n",
                    p, y, w - p, y));
            out.append(String.format(Locale.US,
                    "<text x=\"4\" y=\"%.1f\" font-size=\"10\" fill=\"#7A8699\">%.0f ms</text>\n",
                    y + 10, yMax * frac));
        }
        if (vals.size() >= 2) {
            double spanX = w - 2 * p;
            double spanY = h - 2 * p;
            int last = vals.size() - 1;
            StringBuilder d = new StringBuilder("M ");
            for (int i = 0; i < vals.size(); i++) {
                double x = p + spanX * i / last;
                double v = Math.min(vals.get(i)[1], yMax);
                double y = p + spanY * (1.0 - v / yMax);
                if (i > 0) d.append(" L ");
                d.append(String.format(Locale.US, "%.1f %.1f", x, y));
            }
            out.append("<path d=\"").append(d)
                    .append("\" fill=\"none\" stroke=\"#2563EB\" stroke-width=\"2\"/>\n");
        }
        out.append(String.format(Locale.US,
                "<text x=\"%d\" y=\"%d\" font-size=\"11\" fill=\"#7A8699\">%s</text>\n",
                p, h - 2, xmlEscape(legend(vals, yMax))));
        out.append("</svg>");
        return out.toString();
    }

    public static String renderSvg(List<long[]> samples) {
        return renderSvg(samples, DEFAULT_WIDTH, DEFAULT_HEIGHT, DEFAULT_PAD);
    }

    public static String defaultFilename(String ymdHms) {
        String safe = ymdHms == null ? "" : ymdHms.replaceAll("[^0-9A-Za-z_]", "");
        if (safe.length() == 0) safe = "latest";
        return "weaknet_rtt_" + safe + ".svg";
    }
}
