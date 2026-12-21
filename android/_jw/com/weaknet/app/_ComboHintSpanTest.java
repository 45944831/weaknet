package com.weaknet.app;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.BufferedReader;

/**
 * 组合编辑器闭环说明「点这里看详情」红色下划线链接的纯 JDK 回归单测。
 *
 * 背景：截图里这行提示整段灰色、看不出可点击。用户要求把「详情」几个字
 * 标红 + 加下划线。Android 的 Spannable 在 JDK stub 下无法实例化，所以这里
 * 分两层守：①纯逻辑 clHintText / clHintDetailStart 验证拼接与 span 区间；
 * ②读 ComboSheet.java 源码锁定 ForegroundColorSpan / UnderlineSpan / 点击
 * 三件事都在，防止有人改回去。
 */
public class _ComboHintSpanTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok) {
        ck(name, ok, "");
    }

    static void ck(String name, boolean ok, String extra) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name + (extra.length() > 0 ? "   " + extra : ""));
        } else {
            fail++;
            System.out.println("  FAIL  " + name + "  <- " + extra);
        }
    }

    static String src(String path) {
        File f = new File(path);
        if (!f.exists()) f = new File("../" + path);
        BufferedReader br = null;
        StringBuilder sb = new StringBuilder();
        try {
            br = new BufferedReader(new InputStreamReader(new FileInputStream(f), "UTF-8"));
            String ln;
            while ((ln = br.readLine()) != null) sb.append(ln).append('\n');
        } catch (Exception e) {
            return "";
        } finally {
            try {
                if (br != null) br.close();
            } catch (Exception ignored) {
                // ignore
            }
        }
        return sb.toString();
    }

    public static void main(String[] args) {
        String intro = "闭环触发让组合播放按实测结果自动反应：满足阈值就切到下一段或直接停下。";

        // ---- A 纯逻辑：拼接文本与 span 区间 ----
        String full = ComboSheet.clHintText(intro);
        ck("A1 说明后拼上详情后缀", full.equals(intro + ComboSheet.CL_DETAIL), full);
        ck("A2 详情后缀是「点这里看详情」", ComboSheet.CL_DETAIL.indexOf("点这里看详情") >= 0,
                ComboSheet.CL_DETAIL);
        ck("A3 详情起点正好是后缀第一个字（含前导空格）",
                ComboSheet.clHintDetailStart(intro) == intro.length(),
                "start=" + ComboSheet.clHintDetailStart(intro));

        int start = ComboSheet.clHintDetailStart(intro);
        String tail = full.substring(start);
        ck("A4 截取到的正是详情后缀", tail.equals(ComboSheet.CL_DETAIL), tail);
        ck("A5 span 区间合法且覆盖整段后缀",
                start >= 0 && start < full.length() && start + ComboSheet.CL_DETAIL.length() == full.length());

        // intro 为空 / 多行都要能兜住，不能让 span 起算错位
        ck("A6 空 intro 有兜底说明且后缀仍在末尾",
                ComboSheet.clHintText(null).endsWith(ComboSheet.CL_DETAIL)
                        && ComboSheet.clHintDetailStart(null) > 0);
        ck("A7 多行 intro 只取第一句",
                ComboSheet.clHintText("第一句\n第二句").startsWith("第一句")
                        && ComboSheet.clHintDetailStart("第一句\n第二句") == "第一句".length());

        // ---- B 源码：红色 + 下划线 + 点击三件事都在 ----
        String sheet = src("src/com/weaknet/app/ComboSheet.java");
        ck("B1 组合说明源码可读", sheet.length() > 0, "ComboSheet.java");
        ck("B2 详情段用红色 span",
                sheet.contains("new ForegroundColorSpan(CL_DETAIL_COLOR)")
                        && sheet.contains("CL_DETAIL_COLOR = 0xFFC0392B"));
        ck("B3 详情段用下划线 span",
                sheet.contains("new UnderlineSpan()")
                        && sheet.contains("Spanned.SPAN_EXCLUSIVE_EXCLUSIVE"));
        ck("B4 span 只覆盖详情后缀、不把整句染红",
                sheet.contains("clHintDetailStart(clIntro)")
                        && sheet.contains("clFull.length()"));
        ck("B5 点击仍能打开说明窗",
                sheet.contains("showClosedLoopHelp()"));
        ck("B6 说明主体仍为灰色",
                sheet.contains("clHint.setTextColor(0xFF6B7280)"));

        System.out.println();
        System.out.println("  " + pass + " pass, " + fail + " fail");
        if (fail > 0) System.exit(1);
    }
}
