package com.weaknet.app;

/**
 * 控制口的 Host / Origin 校验（防 DNS rebinding 与浏览器跨站请求）。
 *
 * 控制口只绑回环，但网页仍能把请求发到 127.0.0.1:port；Windows 端用 ctrl_host_ok
 * 挡这一层，Android 端此前缺失。与 Windows 端同语义：Host 必须指向回环，
 * 且任何非空 Origin 一律拒绝（包括 sandbox iframe 的 opaque origin "null"）。
 * 无 Origin 的 curl / adb 请求照常通行，不需要 token 或特殊 Content-Type。
 *
 * 纯 JDK 类：不碰 Android / org.json，_jw 下可直接单测（见 _CtrlHostCheckTest）。
 */
public final class CtrlHostCheck {
    private CtrlHostCheck() {
    }

    /**
     * @param hostHeader Host 头原始值（HttpIn.Req.header("host")）
     * @param originHeader Origin 头原始值，可为 null
     * @param port 控制口实际监听端口
     */
    public static boolean ok(String hostHeader, String originHeader, int port) {
        if (!hostIsLoopback(hostHeader)) return false;
        // 对齐 Windows ctrl_host_ok（`if headers.get("origin"): return False`）：
        // 任何非空 Origin 一律拒绝，包括 sandbox iframe 的 opaque origin "null"
        // （旧代码专门放行它，攻击者可借 <iframe sandbox> + no-cors 打通控制口）。
        // 无 Origin 的 curl / adb 请求照常通行；不要求 Content-Type、不加 token。
        // port 保留在签名里仅为兼容调用方：Host 不校验端口（见 hostIsLoopback）。
        if (originHeader != null && originHeader.trim().length() > 0) return false;
        return true;
    }

    /** Host 只校验主机名，**不校验端口**。
     *
     *  为什么：`adb forward tcp:18899 tcp:8899` 会把 Host 改写成
     *  `127.0.0.1:18899`，与实际监听端口不同——要求端口一致会把官方调试
     *  通道、以及所有真机自动化脚本挡在门外（实测 403）。
     *  端口校验也挡不住攻击：攻击者本来就能把请求发到正确端口、写正确的
     *  Host。真正起作用的是「Host 必须是回环字面量」（防 DNS rebinding）
     *  与「拒绝一切非空 Origin」（防跨站）。Windows 端 ctrl_host_ok 同样不看端口。
     */
    private static boolean hostIsLoopback(String raw) {
        if (raw == null) return false;
        String h = raw.trim().toLowerCase();
        if (h.length() == 0) return false;
        String hostPart;
        if (h.startsWith("[")) {                  // [::1]:18899
            int end = h.indexOf(']');
            if (end < 0) return false;
            // 方括号后面只允许 ":纯数字端口" 或什么都没有：
            //   `[::1]evil]`      旧实现只取 ']' 之前的部分，会被判成 `[::1]` 放行；
            //   `[::1]:8899extra` 旧实现只看是否以 ':' 开头，等于承认垃圾是端口。
            // 端口数值本身不校验（与桌面版同口径，见上方注释）。
            String rest = h.substring(end + 1);
            if (rest.length() > 0) {
                if (!rest.startsWith(":")) return false;
                if (!allDigits(rest.substring(1))) return false;
            }
            hostPart = h.substring(0, end + 1);
        } else {
            int colon = h.lastIndexOf(':');
            if (colon >= 0) {
                // 冒号后必须是纯数字端口；`127.0.0.1:8899extra` 不是合法 Host
                if (!allDigits(h.substring(colon + 1))) return false;
                hostPart = h.substring(0, colon);
            } else {
                hostPart = h;
            }
        }
        return "127.0.0.1".equals(hostPart) || "localhost".equals(hostPart)
                || "[::1]".equals(hostPart);
    }

    /** 只认 ASCII 数字：Character.isDigit 会接受全角/阿拉伯-印度数字，
     *  那些不是合法端口写法，放行等于扩大可被利用的 Host 集合。 */
    private static boolean allDigits(String s) {
        if (s.length() == 0) return false;
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c < '0' || c > '9') return false;
        }
        return true;
    }

}
