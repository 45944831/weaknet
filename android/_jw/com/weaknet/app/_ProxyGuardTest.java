package com.weaknet.app;

/**
 * ProxyServer 的目标拦截回归（纯 JDK，不需要设备）。
 *
 * 背景：`POST /api/listen {"host":"0.0.0.0"}` 把代理开到全网段后，同网段
 * 任意设备可以 `CONNECT 127.0.0.1:8899`，经代理隧道打进只服务本机的控制口
 * —— 控制口的 Host 校验看到的是代理自己填的 `Host: 127.0.0.1:8899`，必然
 * 放行，于是不用 PIN 就能读 PIN、改参数、开关 VPN。桌面版一直有
 * `_proxy_target_blocked`，Android 此前完全缺失。
 *
 * 同时验证拦截**不误伤**：绑回环时本机连本机服务、普通域名、远端同端口
 * 服务都必须照常转发，否则就是「为了安全把正常用法封掉」。
 */
public class _ProxyGuardTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok, Object extra) {
        if (ok) { pass++; System.out.println("  PASS  " + name); }
        else { fail++; System.out.println("  FAIL  " + name + (extra == null ? "" : "  <- " + extra)); }
    }

    public static void main(String[] args) {
        System.out.println("== 控制口 / 共享口：一律拒 ==");
        ck("控制口 8899 拒（绑回环）", ProxyServer.blockedTarget("example.com", 8899, false), null);
        ck("控制口 8899 拒（绑 0.0.0.0）", ProxyServer.blockedTarget("example.com", 8899, true), null);
        ck("控制口 8899 拒（目标是回环）", ProxyServer.blockedTarget("127.0.0.1", 8899, false), null);
        ck("共享口 8900 拒", ProxyServer.blockedTarget("example.com", 8900, true), null);

        System.out.println("== 回环目标：只在代理对外暴露时拒 ==");
        ck("绑回环时本机服务放行（测本机 8080）",
                !ProxyServer.blockedTarget("127.0.0.1", 8080, false), null);
        ck("绑 0.0.0.0 时回环目标拒",
                ProxyServer.blockedTarget("127.0.0.1", 8080, true), null);
        ck("绑 0.0.0.0 时 localhost 拒",
                ProxyServer.blockedTarget("localhost", 8080, true), null);
        ck("IPv4-mapped IPv6 回环拒",
                ProxyServer.blockedTarget("::ffff:127.0.0.1", 8080, true), null);
        ck("IPv6 回环拒", ProxyServer.blockedTarget("::1", 8080, true), null);
        ck("未指定地址 0.0.0.0 拒",
                ProxyServer.blockedTarget("0.0.0.0", 8080, true), null);
        ck("localhost. 末尾点拒",
                ProxyServer.blockedTarget("localhost.", 8080, true), null);
        ck("子域 .localhost 拒",
                ProxyServer.blockedTarget("evil.localhost", 8080, true), null);

        System.out.println("== 不误伤 ==");
        ck("普通域名放行", !ProxyServer.blockedTarget("example.com", 443, true), null);
        ck("远端 8899 也拒（有意取舍，见注释）",
                ProxyServer.blockedTarget("192.0.2.10", 8899, true), null);
        ck("远端 8900 也拒",
                ProxyServer.blockedTarget("192.0.2.10", 8900, true), null);
        ck("远端 8080 放行", !ProxyServer.blockedTarget("192.0.2.10", 8080, true), null);
        ck("localhost.example.com 是普通域名",
                !ProxyServer.blockedTarget("localhost.example.com", 443, true), null);
        ck("127.example.com 是普通域名",
                !ProxyServer.blockedTarget("127.example.com", 443, true), null);

        System.out.println("== 嵌套代理：代理自身端口一律拒 ==");
        // 真机回归（tests/_t_phone_proxy_e2e.py 的 guard_checks）实测打出过
        // `CONNECT 127.0.0.1:8888` → 隧道内再 `CONNECT 127.0.0.1:8899`：
        // 第二跳的目标校验发生在代理内部、看不到外层发起者，绑局域网时可绕控制口。
        ck("代理端口 8888 回环也拒（原口径放行，是真漏洞）",
                ProxyServer.blockedTarget("127.0.0.1", 8888, false), null);
        ck("代理端口 8888 绑 0.0.0.0 也拒",
                ProxyServer.blockedTarget("127.0.0.1", 8888, true), null);
        ck("代理端口 8888 远端同样拒（口径同控制口）",
                ProxyServer.blockedTarget("192.0.2.10", 8888, true), null);
        ck("IPv6 回环 + 代理端口拒",
                ProxyServer.blockedTarget("::1", 8888, false), null);
        ck("本机 8080 仍放行（绑回环，不误伤开发服务）",
                !ProxyServer.blockedTarget("127.0.0.1", 8080, false), null);

        System.out.println("== CONNECT 目标解析 ==");
        ck("IPv4 带端口", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com:8443"),
                new String[]{"example.com", "8443"}), null);
        ck("裸主机名默认 443", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com"),
                new String[]{"example.com", "443"}), null);
        ck("IPv6 方括号带端口", java.util.Arrays.equals(
                ProxyServer.splitHostPort("[2606:4700::1111]:443"),
                new String[]{"2606:4700::1111", "443"}), null);
        ck("IPv6 方括号不带端口", java.util.Arrays.equals(
                ProxyServer.splitHostPort("[::1]"),
                new String[]{"::1", "443"}), null);
        ck("方括号不完整返回 null", ProxyServer.splitHostPort("[::1") == null, null);
        ck("畸形端口回落 443", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com:abc"),
                new String[]{"example.com", "443"}), null);
        ck("IPv6 回环解析后可被拦", ProxyServer.blockedTarget(
                ProxyServer.splitHostPort("[::ffff:127.0.0.1]:8080")[0], 8080, true), null);

        System.out.println("== 畸形目标收敛（与桌面版 _split_host_port 同口径）==");
        ck("方括号后跟垃圾判无效", ProxyServer.splitHostPort("[::1]evil]:443") == null, null);
        ck("端口负数回落 443", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com:-1"),
                new String[]{"example.com", "443"}), null);
        ck("端口超上限回落 443", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com:999999"),
                new String[]{"example.com", "443"}), null);
        ck("端口 0 回落 443", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com:0"),
                new String[]{"example.com", "443"}), null);
        ck("端口 65535 保留", java.util.Arrays.equals(
                ProxyServer.splitHostPort("example.com:65535"),
                new String[]{"example.com", "65535"}), null);
        ck("两个冒号整体当 host", java.util.Arrays.equals(
                ProxyServer.splitHostPort("a:b:c"),
                new String[]{"a:b:c", "443"}), null);
        ck("裸 IPv6 整体当 host", java.util.Arrays.equals(
                ProxyServer.splitHostPort("::1"),
                new String[]{"::1", "443"}), null);

        System.out.println("== 明文 WebSocket 请求头 ==");
        java.util.List<String> plain = java.util.Arrays.asList(
                "Host: example.com", "Connection: keep-alive", "Proxy-Connection: keep-alive");
        String[] h1 = ProxyServer.buildUpstreamHead("GET", "/x", plain);
        ck("普通请求以 Connection: close 收尾", h1[0].endsWith("Connection: close\r\n\r\n"), h1[0]);
        ck("普通请求不标 Upgrade", "0".equals(h1[1]), h1[1]);
        ck("Proxy-Connection 被丢弃", !h1[0].toLowerCase().contains("proxy-connection"), h1[0]);

        java.util.List<String> ws = java.util.Arrays.asList(
                "Host: example.com", "Connection: Upgrade", "Upgrade: websocket",
                "Sec-WebSocket-Version: 13");
        String[] h2 = ProxyServer.buildUpstreamHead("GET", "/ws", ws);
        ck("Upgrade 请求保留 Upgrade 头", h2[0].toLowerCase().contains("upgrade: websocket"), h2[0]);
        ck("Upgrade 请求以 Connection: Upgrade 收尾",
                h2[0].endsWith("Connection: Upgrade\r\n\r\n"), h2[0]);
        ck("Upgrade 请求标记为 1", "1".equals(h2[1]), h2[1]);
        ck("Upgrade 请求不被改写成 close", !h2[0].endsWith("Connection: close\r\n\r\n"), h2[0]);

        System.out.println("\n结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
