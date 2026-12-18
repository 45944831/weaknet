package com.weaknet.app;

import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URI;
import java.util.ArrayList;
import java.util.List;

/** 弱网代理服务器：CONNECT 隧道 + 普通 HTTP 转发，注入延迟/抖动/限速/丢包/断连/故障 */
public class ProxyServer implements Runnable {
    /** 头部阶段最多等 30s：空闲连接不能一直占着线程 */
    private static final int HEAD_TIMEOUT_MS = 30000;

    private ServerSocket server;
    private volatile String host;
    private final int port;
    private volatile boolean stopped = false;

    public ProxyServer(String host, int port) throws IOException {
        this.host = host;
        this.port = port;
        open();
    }

    private void open() throws IOException {
        server = new ServerSocket();
        server.setReuseAddress(true);
        server.bind(new InetSocketAddress(host, port));
    }

    static boolean loopback(String h) {
        return h == null || "localhost".equals(h) || "::1".equals(h)
                || h.startsWith("127.");
    }

    public String host() {
        return host;
    }

    /** 代理是否绑在回环之外（用户把「允许同网段设备连接」打开时的 0.0.0.0） */
    private boolean exposed() {
        String h = host == null ? "" : host.trim().toLowerCase();
        return !(h.isEmpty() || "127.0.0.1".equals(h) || "localhost".equals(h)
                || "::1".equals(h) || "[::1]".equals(h));
    }

    public int port() {
        return port;
    }

    public void stop() {
        stopped = true;
        try {
            if (server != null) server.close();
        } catch (IOException e) {
            // ignore
        }
    }

    public void reopen(String newHost) throws IOException {
        stop();
        stopped = false;
        host = newHost;
        open();
    }

    public void run() {
        while (!stopped) {
            try {
                Socket c = server.accept();
                Thread t = new Thread(new Conn(c), "conn");
                t.setDaemon(true);
                t.start();
            } catch (IOException e) {
                if (stopped) break;
            }
        }
    }

    private static String reason(int code) {
        switch (code) {
            case 400: return "Bad Request";
            case 408: return "Request Timeout";
            case 413: return "Payload Too Large";
            case 431: return "Request Header Fields Too Large";
            default: return "Bad Request";
        }
    }

    class Conn implements Runnable {
        private final Socket client;

        Conn(Socket c) {
            client = c;
        }

        public void run() {
            WeakNet.I.connTotal.incrementAndGet();
            WeakNet.I.connActive.incrementAndGet();
            ConnCtx ctx = new ConnCtx(client);
            try {
                client.setSoTimeout(HEAD_TIMEOUT_MS);
                handle(ctx);
            } catch (Exception e) {
                // 连接异常，忽略
            } finally {
                WeakNet.I.connActive.decrementAndGet();
                ctx.cleanup();
            }
        }

        private void handle(ConnCtx ctx) throws Exception {
            if (!WeakNet.I.gateOpen) {
                WeakNet.I.log("flap", "黑窗期：拒绝新连接");
                ctx.cleanup();
                return;
            }
            BufferedInputStream in = new BufferedInputStream(client.getInputStream());
            HttpIn.Req req;
            try {
                req = HttpIn.readHead(in);
            } catch (HttpIn.Bad bad) {
                Util.writeAscii(client, "HTTP/1.1 " + bad.code + " " + reason(bad.code)
                        + "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("error", "代理请求头被拒（" + bad.getMessage() + "）");
                return;
            } catch (java.net.SocketTimeoutException e) {
                Util.writeAscii(client, "HTTP/1.1 408 Request Timeout\r\nContent-Length: 0\r\n"
                        + "Connection: close\r\n\r\n");
                return;
            }
            if (req == null) return;
            // 绑定 0.0.0.0 时不做代理层鉴权：Android 原生 Wi-Fi 代理没有凭据
            // 输入口，任何鉴权都会让「手机把自己当网关」这条路径直接不可用。
            // 头部读完，后面是长连接/隧道：清掉超时，交给空闲回收
            client.setSoTimeout(0);
            String method = req.method;
            String target = req.path;
            List<String> headers = req.head.subList(1, req.head.size());

            Profile p = WeakNet.I.profile;

            // 故障模拟（每连接判定）
            if (p.rejectPct > 0 && Math.random() * 100 < p.rejectPct) {
                Util.writeAscii(client, "HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("reject", "模拟拒连（完全断网）：" + Util.safe(Util.redactUrl(target)));
                return;
            }
            if (p.timeoutPct > 0 && Math.random() * 100 < p.timeoutPct) {
                WeakNet.I.log("timeout", "模拟黑洞（无响应）：" + Util.safe(Util.redactUrl(target)));
                // 挂起期间用户切换场景 / 点停止 → 立即放行并按新参数继续处理
                if (!WeakNet.I.sleepInterruptible(600000)) return;
                WeakNet.I.log("config", "黑洞解除，恢复处理：" + Util.safe(target));
                p = WeakNet.I.profile;
            }
            // DNS 故障只影响「需要解析域名」的连接；IP 字面量（含 HTTPDNS / 固定 IP 的 App）
            // 不经过 DNS，与 VpnNetService 路径（只对 UDP 53 生效）保持一致
            if (p.dnsFailPct > 0 && !isIpLiteral(target)
                    && Math.random() * 100 < p.dnsFailPct) {
                Util.writeAscii(client, "HTTP/1.1 502 DNS resolution failed (simulated)\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("dns", "模拟 DNS 故障：" + Util.safe(Util.redactUrl(target)));
                return;
            }

            if ("CONNECT".equals(method)) {
                doConnect(ctx, target, in);
            } else if (target.startsWith("http://") || target.startsWith("https://")) {
                doHttp(ctx, method, target, headers, in);
            }
        }

        private void doConnect(ConnCtx ctx, String target, BufferedInputStream in) throws Exception {
            String[] hp = splitHostPort(target);
            if (hp == null) {
                Util.writeAscii(client, "HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("error", "CONNECT 目标方括号不完整：" + Util.safe(target));
                return;
            }
            String host = hp[0];
            int port = Integer.parseInt(hp[1]);
            if (blockedTarget(host, port, exposed())) {
                Util.writeAscii(client, "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("share", "代理拒绝转发到本机/控制口目标：" + Util.safe(host) + ":" + port);
                return;
            }
            Socket up = new Socket();
            long rttStart = System.nanoTime();
            try {
                up.connect(new InetSocketAddress(host, port), 15000);
                WeakNet.I.recordRtt((System.nanoTime() - rttStart) / 1000000L);
            } catch (Exception e) {
                Util.writeAscii(client, "HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("error", host + ":" + port + " 上游连接失败");
                return;
            }
            ctx.attach(up, host + ":" + port);
            WeakNet.I.register(client);
            WeakNet.I.register(up);
            WeakNet.I.log("connect", "建立隧道 " + host + ":" + port);
            Util.writeAscii(client, "HTTP/1.1 200 Connection Established\r\n\r\n");
            pump(ctx, in, up);
        }

        private void doHttp(ConnCtx ctx, String method, String target, List<String> headers, BufferedInputStream in) throws Exception {
            URI u = new URI(target);
            String host = u.getHost();
            int port = u.getPort() > 0 ? u.getPort() : ("https".equals(u.getScheme()) ? 443 : 80);
            String path = (u.getRawPath() == null || u.getRawPath().length() == 0) ? "/" : u.getRawPath();
            if (u.getRawQuery() != null) path = path + "?" + u.getRawQuery();

            if (blockedTarget(host, port, exposed())) {
                Util.writeAscii(client, "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("share", "代理拒绝转发到本机/控制口目标：" + Util.safe(host) + ":" + port);
                return;
            }

            Socket up = new Socket();
            long rttStart = System.nanoTime();
            try {
                up.connect(new InetSocketAddress(host, port), 15000);
                WeakNet.I.recordRtt((System.nanoTime() - rttStart) / 1000000L);
            } catch (Exception e) {
                Util.writeAscii(client, "HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                WeakNet.I.log("error", host + ":" + port + " 上游连接失败");
                return;
            }
            ctx.attach(up, host + ":" + port);
            WeakNet.I.register(client);
            WeakNet.I.register(up);

            String[] upHead = buildUpstreamHead(method, path, headers);
            OutputStream uout = up.getOutputStream();
            // 请求头也要吃上行延迟：请求是逐行 read 的，读到的瞬间就离开管道，
            // 不经过 DelayLine——正文为空的 GET 会只能吃到单向延迟，RTT 少一半。
            Pipe.writeDelayed(uout, upHead[0].getBytes("ISO-8859-1"), true);
            WeakNet.I.log("connect", "HTTP 代理 " + host + ":" + port + Util.redactUrl(path));
            pump(ctx, in, up);
        }

    private void pump(ConnCtx ctx, BufferedInputStream cin, Socket up) throws Exception {
            Profile p = WeakNet.I.profile;
            final OutputStream cout = client.getOutputStream();
            final InputStream uin = up.getInputStream();
            final OutputStream uout = up.getOutputStream();
            // 用整机共享的令牌桶：① 并发连接不会叠加超速；② 切场景/停止时 WeakNet.setProfile
            // 会原地更新速率，已在途的连接立即跟上（每条连接 new 一个桶会一直按旧速率跑完）
            final Pipe.Bucket upBucket = WeakNet.I.upBucket;
            final Pipe.Bucket downBucket = WeakNet.I.downBucket;

            // EOF 收尾用 shutdownOutput 只关本方向（Java 里 close 输出流会连整个
            // socket 一起关掉）。客户端「发完请求就 shutdown 写端」时，上行读到 EOF
            // 不能把下行一起掐死——否则响应一个字节都出不去。
            final Socket fUp = up;
            final Socket fClient = client;
            Thread t1 = new Thread(new Runnable() {
                public void run() {
                    Pipe.run(cin, uout, upBucket, true, ctx, new Runnable() {
                        public void run() {
                            try { fUp.shutdownOutput(); }
                            catch (Exception e) { try { fUp.close(); } catch (Exception e2) {} }
                        }
                    });
                }
            }, "pipe-up");
            t1.setDaemon(true);
            t1.start();
            // 下行直接在 conn 线程里跑：每连接从 3 个线程降到 2 个（conn 兼作 pipe-down）。
            // conn 线程的工作本来就是「起上行、等下行、收尾」，内联后只是少了一次
            // 线程创建与 join，语义完全一致。
            try {
                Pipe.run(uin, cout, downBucket, false, ctx, new Runnable() {
                    public void run() {
                        try { fClient.shutdownOutput(); }
                        catch (Exception e) { try { fClient.close(); } catch (Exception e2) {} }
                    }
                });
            } finally {
                // 必须等上行也彻底结束再收尾。原来这里是 t2.join(2000)：客户端一发完请求
                // 就半关闭（curl / nc / 带 body 的 POST 都这样），慢档位下大响应要几十秒，
                // 2s 后 cleanup() 直接掐断连接，响应尾部整段丢掉（下载总是差最后一段）。
                // 300s 只是兜底，正常路径靠 EOF 自然结束。
                try {
                    t1.join(300000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
                ctx.cleanup();
            }
        }
    }

    /**
     * 这个转发目标是否属于「绝不该被代理转发」的一类。
     *
     * 与桌面版 weaknet.py 的 `_proxy_target_blocked` 同语义，缺了它会出现一个
     * 真实提权路径：`POST /api/listen {"host":"0.0.0.0"}` 把代理开到全网段后，
     * 同网段任意设备可以 `CONNECT 127.0.0.1:8899`，经代理隧道打进只服务本机
     * 的控制口 —— 控制口的 Host 校验看到的是 `Host: 127.0.0.1:8899`（代理
     * 自己填的），必然放行，于是不用 PIN 就能读 PIN、改参数、开关 VPN。
     *
     * 两类目标：
     *  - 控制口 / 共享口 / 代理自身：一律拒（转发到它们没有正常用途）；
     *  - 回环地址：只在代理绑到回环之外时才拒 —— 绑 127.0.0.1 时代理本来
     *    只有本机进程能用，而本机进程直接连 127.0.0.1 不需要绕代理。
     *
     * 代理自身也必须拦：拦了 8899/8900 却不拦 8888，等于给嵌套代理留门。
     * 攻击链是「CONNECT 127.0.0.1:8888 → 隧道内再发 CONNECT 127.0.0.1:8899」，
     * 第二层的目标校验发生在代理内部、看不到外层是谁发起的；而代理绑到
     * 局域网时，外网请求经第一层隧道进来后，第二层仍能命中控制口。
     * 桌面版 `_target_forbidden` 早已把回环一律拒（因此 8888 同样被拒），
     * 这里与之一致：回环目标在暴露时全拒，端口白名单只是给「非回环但恰好
     * 是这几个端口」的远端主机兜底。
     *
     * 拦的是「目标」，不是「用户」，不增加任何使用门槛。
     */
    static boolean blockedTarget(String h, int p, boolean exposed) {
        if (p == NetService.CTRL_PORT || p == ShareNet.SHARE_PORT
                || p == NetService.PROXY_PORT) {
            return true;
        }
        return exposed && isLoopbackHost(h);
    }

    /**
     * 把 CONNECT 目标拆成 {host, port}；方括号不完整时返回 null。
     *
     * IPv6 字面量必须带方括号（RFC 3986 §3.2.2）：`[::1]:443`。
     * 旧实现按第一个冒号切分，得到 host="["、port 解析抛异常，整条 IPv6
     * 隧道路径直接不可用（桌面版 `_split_host_port` 早已处理这种写法）。
     */
    static String[] splitHostPort(String target) {
        String t = target == null ? "" : target.trim();
        if (t.startsWith("[")) {
            int end = t.indexOf(']');
            if (end < 0) return null;
            String host = t.substring(1, end);
            String rest = t.substring(end + 1);
            if (rest.isEmpty()) return new String[]{host, "443"};
            // 方括号后只允许 :端口。`[::1]evil]:443` 宽松解析会得到 host="::1"，
            // 等于把畸形目标当成合法回环地址；判无效交给调用方回 400，
            // 与桌面版 _split_host_port 的口径一致。
            if (!rest.startsWith(":")) return null;
            return new String[]{host, String.valueOf(portOr(rest.substring(1), 443))};
        }
        // 只有「恰好一个冒号」才拆端口：`a:b:c` 与裸 IPv6 都没有端口可拆，
        // 整体当 host（与桌面版 count(":")==1 对齐；旧实现用 lastIndexOf
        // 会把 `a:b:c` 拆成 host="a:b" port="c"，两端行为不一致）。
        int first = t.indexOf(':');
        if (first >= 0 && first == t.lastIndexOf(':')) {
            return new String[]{t.substring(0, first),
                    String.valueOf(portOr(t.substring(first + 1), 443))};
        }
        return new String[]{t, "443"};
    }

    /** 端口必须落在 1..65535；越界或非数字一律回落到默认端口。
     *
     * 不做这个收敛时，`CONNECT host:-1` 会让 InetSocketAddress 抛
     * IllegalArgumentException，`host:999999` 同样 —— 被外层 catch 成 502，
     * 日志里却是一条看起来正常的目标，排查时会被误导。
     */
    static int portOr(String raw, int dflt) {
        try {
            int n = Integer.parseInt(raw.trim());
            return (n >= 1 && n <= 65535) ? n : dflt;
        } catch (NumberFormatException e) {
            return dflt;
        }
    }

    /** 主机名是否指向本机（回环 / 未指定地址），含 IPv4-mapped IPv6 写法 */
    static boolean isLoopbackHost(String h) {
        String s = h == null ? "" : h.trim().toLowerCase();
        while (s.startsWith("[")) s = s.substring(1);
        while (s.endsWith("]")) s = s.substring(0, s.length() - 1);
        while (s.endsWith(".")) s = s.substring(0, s.length() - 1);
        if (s.isEmpty()) return true;
        if (s.equals("localhost") || s.endsWith(".localhost")) return true;
        if (s.indexOf(':') >= 0) {
            // 含冒号必是 IPv6 字面量（域名不含冒号）：getByName 不会查 DNS，
            // 交给它才能覆盖 ::ffff:7f00:1 这类十六进制写法
            try {
                java.net.InetAddress a = java.net.InetAddress.getByName(s);
                return a.isLoopbackAddress() || a.isAnyLocalAddress();
            } catch (Exception e) {
                return false;
            }
        }
        return isIpv4Loopback(s);
    }

    /**
     * 构造发往源站的请求头。返回 {head, "1"/"0"}，第二项表示是否 Upgrade。
     *
     * 单独提取是为了能单测：Upgrade 请求（明文 WebSocket）必须把
     * `Connection: Upgrade` 与 `Upgrade: xxx` 原样带到上游。旧实现无条件
     * 丢弃 Connection 并追加 `Connection: close`，源站永远不回 101 ——
     * 表现为「Android 上 ws:// 连不上，wss:// 正常」（后者走 CONNECT 隧道）。
     */
    static String[] buildUpstreamHead(String method, String path, List<String> headers) {
        StringBuilder req = new StringBuilder();
        req.append(method).append(" ").append(path).append(" HTTP/1.1\r\n");
        boolean upgrade = false;
        for (String h : headers) {
            String lower = h.toLowerCase();
            if (lower.startsWith("proxy-connection") || lower.startsWith("keep-alive")) continue;
            if (lower.startsWith("connection")) {
                if (lower.contains("upgrade")) upgrade = true;
                continue;
            }
            if (lower.startsWith("upgrade")) upgrade = true;
            req.append(h).append("\r\n");
        }
        req.append(upgrade ? "Connection: Upgrade\r\n\r\n" : "Connection: close\r\n\r\n");
        return new String[]{req.toString(), upgrade ? "1" : "0"};
    }

    /**
     * IPv4 字面量是否回环。
     *
     * 不用 `startsWith("127.")`：`127.example.com` 是普通域名，前缀匹配会误伤
     * （与桌面版 `_target_forbidden` 的口径一致：那里用 ipaddress 解析，
     * 解析失败即放行）。也不用 `InetAddress.getByName`：它会为域名查 DNS，
     * 既阻塞又给 DNS rebinding 留了口子。
     */
    private static boolean isIpv4Loopback(String s) {
        String[] parts = s.split("\\.", -1);
        if (parts.length != 4) return false;
        for (int i = 0; i < 4; i++) {
            String p = parts[i];
            if (p.isEmpty() || p.length() > 3) return false;
            for (int j = 0; j < p.length(); j++) {
                if (!Character.isDigit(p.charAt(j))) return false;
            }
            if (Integer.parseInt(p) > 255) return false;
        }
        boolean allZero = true;
        for (int i = 0; i < 4; i++) {
            if (!"0".equals(parts[i])) allZero = false;
        }
        return "127".equals(parts[0]) || allZero;
    }

    /** 请求目标是否为 IP 字面量（v4/v6）。IP 直连不经过 DNS */
    static boolean isIpLiteral(String target) {
        String t = target == null ? "" : target;
        int sl = t.indexOf("://");
        if (sl >= 0) t = t.substring(sl + 3);
        int sp = t.indexOf('/');
        if (sp >= 0) t = t.substring(0, sp);
        if (t.startsWith("[")) {                    // IPv6 [::1]:443
            int e = t.indexOf(']');
            return e > 1;
        }
        int c = t.lastIndexOf(':');
        if (c > 0) t = t.substring(0, c);
        if (t.length() == 0) return false;
        boolean digits = true;
        for (int i = 0; i < t.length(); i++) {
            char ch = t.charAt(i);
            if (!(Character.isDigit(ch) || ch == '.' || ch == ':' || (ch >= 'a' && ch <= 'f')
                    || (ch >= 'A' && ch <= 'F'))) {
                digits = false;
                break;
            }
        }
        return digits;
    }
}
