package com.weaknet.app;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;

/**
 * HttpIn.readLine 行长上限回归（纯 JDK 可跑）。
 *
 * 回归背景：旧实现只给「写入缓冲的字节」计数，`\r` 被 continue 丢掉不计数。
 * 攻击者/坏实现连续发 \r 就能让读循环既不增长缓冲也不触发 MAX_LINE，
 * 单行无限长 —— 代理线程被拖死（审计② PR4 的 Java 必补测试）。
 */
public class _HttpInTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, String extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + "  <- " + extra); }
    }

    /** 统计实际读了多少字节，验证「连续 \r 会触发上限而不是无限循环」。 */
    static int feedCrs(int count) {
        byte[] raw = new byte[count];
        for (int i = 0; i < count; i++) raw[i] = '\r';
        InputStream in = new ByteArrayInputStream(raw);
        try {
            HttpIn.readLine(in);
        } catch (HttpIn.Bad e) {
            return e.code;
        } catch (IOException e) {
            return -2;
        }
        return -1; // 没抛异常 = 未拦截
    }

    public static void main(String[] a) throws Exception {
        int max = HttpIn.MAX_LINE;

        // 1) 连续 \r 超过 MAX_LINE 必须抛 431（旧实现会一直读到 EOF 返回空行）
        ck("连续 \\r 超限抛 431",
           feedCrs(max + 32) == 431, "code=" + feedCrs(max + 32));

        // 2) 恰好在上限内不抛（边界不能误杀正常长行）
        byte[] just = new byte[max];
        for (int i = 0; i < max; i++) just[i] = 'a';
        try {
            String s = HttpIn.readLine(new ByteArrayInputStream(just));
            ck("恰好 MAX_LINE 字节放行", s.length() == max, "len=" + s.length());
        } catch (IOException e) {
            ck("恰好 MAX_LINE 字节放行", false, "抛了 " + e);
        }

        // 3) \r\n 正常行尾：中间的 \r 被丢弃，值和长度正确
        try {
            String s = HttpIn.readLine(new ByteArrayInputStream("Host: a:b\r\n".getBytes("ISO-8859-1")));
            ck("\\r\\n 行尾解析正确", "Host: a:b".equals(s), "s=" + s);
        } catch (IOException e) {
            ck("\\r\\n 行尾解析正确", false, "抛了 " + e);
        }

        // 4) 空输入返回 null（EOF 且无字节）
        try {
            String s = HttpIn.readLine(new ByteArrayInputStream(new byte[0]));
            ck("空输入返回 null", s == null, "s=" + s);
        } catch (IOException e) {
            ck("空输入返回 null", false, "抛了 " + e);
        }

        // 5) \r 和普通字节混合：总字节数（含 \r）计数，混合行也触发上限
        byte[] mixed = new byte[max + 16];
        for (int i = 0; i < mixed.length; i++) mixed[i] = (byte) ((i % 2 == 0) ? '\r' : 'x');
        InputStream in = new ByteArrayInputStream(mixed);
        int code = -1;
        try { HttpIn.readLine(in); }
        catch (HttpIn.Bad e) { code = e.code; }
        catch (IOException e) { code = -2; }
        ck("\\r 与字节混合超限抛 431", code == 431, "code=" + code);

        System.out.println();
        System.out.println(pass + " 项通过 / " + fail + " 项失败");
        if (fail > 0) System.exit(1);
    }
}
