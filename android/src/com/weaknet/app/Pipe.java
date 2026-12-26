package com.weaknet.app;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.util.Arrays;

/** 管道：延迟 + 抖动 + 令牌桶限速 + 丢包卡顿 + 随机断连 */
public class Pipe {
    static DelayLine deliveryLine(String name, int capacity, final boolean up) {
        return new DelayLine(name, capacity, new DelayLine.DiscardListener() {
            public void discarded(int dir, int bytes) { WeakNet.I.recordBytes(up, bytes, "discarded"); }
        });
    }
    public static void run(InputStream in, OutputStream out, Bucket bucket, boolean up, ConnCtx ctx) {
        run(in, out, bucket, up, ctx, null);
    }

    /**
     * eofAction：本方向读到 EOF（对端半关闭）后的收尾动作。
     * 原来固定 out.close()——Java 里关 socket 输出流等于关掉整个 socket，
     * 客户端「发完请求就 shutdown 写端」的常见行为（curl/nc/POST）
     * 会被传导成连接全关，下行响应一个字节都出不去。
     * 正确做法是 shutdownOutput 只关本方向，对向继续跑到 EOF。
     */
    public static void run(InputStream in, OutputStream out, Bucket bucket, boolean up, ConnCtx ctx, Runnable eofAction) {
        // 延迟投递队列：延迟和带宽解耦，不能每块 sleep——那样同一时刻只有一块在途，
        // 吞吐退化成「1 块/RTT」。与 tun 路径的 TcpSession 用同一个 DelayLine。
        // 原来这里只在函数开头 Thread.sleep 一次：CONNECT 隧道里第一个请求之后
        // 完全零延迟（HTTPS / WebSocket 这类长连接延迟参数等于没设）。
        DelayLine dl = deliveryLine("pipe-" + (up ? "up" : "down"), 1 << 20, up);
        // 丢包状态：这条隧道这个方向一份（突发相关性要跨块保持）
        LossState loss = new LossState();
        int unscheduled = 0;
        try {
            byte[] buf = new byte[65536];
            while (true) {
                int n = in.read(buf);
                if (n < 0) break;
                if (up) ctx.onUpRead();
                WeakNet.I.recordBytes(up, n, "accepted");
                unscheduled = n;

                Profile cur = WeakNet.I.profile;
                // 丢包 -> 传输停顿。方向取率：上行/下行可以各配一个丢包率，
                // 方向项为 0 时沿用总丢包率（与桌面端 loss_rate 同一口径）。
                if (loss.hit(up ? cur.lossRateUp() : cur.lossRateDown(), cur.lossBurstLen, WeakNet.I.profileGen, cur.lossGapLen)) {
                    WeakNet.I.recordLossHit();
                    Thread.sleep((long) (cur.stallMs * (0.5 + Math.random())));
                }
                final boolean reorder = cur.reorderPct > 0
                        && Math.random() * 100 < cur.reorderPct;
                // 随机断连 -> 掐断整条连接
                if (cur.disconnectPct > 0 && Math.random() * 100 < cur.disconnectPct) {
                    WeakNet.I.log("disconnect", "模拟断连：" + ctx.label);
                    WeakNet.I.recordBytes(up, n, "discarded");
                    unscheduled = 0;
                    ctx.closeAll();
                    break;
                }
                bucket.consume(n);
                // 每块都按当前场景算延迟（切场景对已在途的连接立即生效）。
                // 必须拷贝：buf 下一轮 read 就覆写，而 job 是异步跑的。
                final byte[] blk = Arrays.copyOf(buf, n);
                final OutputStream w = out;
                WeakNet.I.recordBytes(up, n, "scheduled");
                unscheduled = 0;
                dl.post(DelayLine.delayMs(up), new Runnable() {
                    public void run() {
                        try {
                            w.write(blk, 0, blk.length);
                            w.flush();
                            WeakNet.I.recordWritten(up, blk.length);
                            if (!up) ctx.onDownFlushed();
                        } catch (Exception e) {
                            WeakNet.I.recordBytes(up, blk.length, "write_failed");
                            ctx.closeAll();
                        }
                    }
                }, n, reorder);
            }
        } catch (Exception e) {
            WeakNet.I.recordBytes(up, unscheduled, "discarded");
            ctx.closeAll();
        } finally {
            if (ctx.isAborted()) {
                dl.close();                     // 已掐断：积压数据不必投递
            } else {
                if (!drain(dl)) ctx.closeAll();
            }
            try {
                if (eofAction != null && !ctx.isAborted()) eofAction.run();
                else out.close();
            } catch (Exception e) {
                // ignore
            }
        }
    }

    /** 等延迟队列排空（慢档位 256kbps 下 1MB 积压需要 32s，120s 留足余量） */
    static boolean drain(DelayLine dl) {
        boolean complete = dl.awaitDrained(120000);
        if (!complete)
            WeakNet.I.log("error", "延迟队列未完整排空（超时/取消）");
        dl.close();
        return complete;
    }

    /**
     * 单块数据的延迟写出。用于代理路径的请求头：普通 HTTP 的请求是逐行 read 的，
     * 读到的瞬间就离开管道、不经过 DelayLine——不在这里补一下，上行延迟对
     * 正文为空的 GET 完全不生效（实测 RTT 只有设定值的一半）。
     */
    public static void writeDelayed(OutputStream out, byte[] data, boolean up) {
        WeakNet.I.recordBytes(up, data.length, "accepted");
        try {
            (up ? WeakNet.I.upBucket : WeakNet.I.downBucket).consume(data.length);
        } catch (Exception e) {
            WeakNet.I.recordBytes(up, data.length, "discarded");
            Thread.currentThread().interrupt();
            throw new IllegalStateException("header write interrupted", e);
        }
        DelayLine dl = deliveryLine("pipe-hdr", 0, up);
        final java.util.concurrent.atomic.AtomicReference<Exception> failure =
                new java.util.concurrent.atomic.AtomicReference<Exception>();
        WeakNet.I.recordBytes(up, data.length, "scheduled");
        dl.post(DelayLine.delayMs(up), new Runnable() {
            public void run() {
                try {
                    out.write(data);
                    out.flush();
                    WeakNet.I.recordWritten(up, data.length);
                } catch (Exception e) {
                    WeakNet.I.recordBytes(up, data.length, "write_failed");
                    failure.set(e);
                }
            }
        }, data.length);
        boolean drained = dl.awaitDrained(120000);
        dl.close();
        if (!drained || failure.get() != null)
            throw new IllegalStateException("header write incomplete", failure.get());
    }

    /** 令牌桶限速器（字节/秒） */
    public static class Bucket {
        /** 桶容量 = rate × BURST_SEC（时间额度，不是固定字节）。
         *  与 Windows 端 Bucket.BURST_SEC=0.25 同源：桶是全局共享的，空闲攒满后
         *  一个 4MB 下载能一口气吃掉整秒配额。曾经用 1.0s，与 Windows
         *  的 0.25s 差 4 倍，违反 precision.md §5 「两端一致」承诺（复测 §4.4）。
         *  构造时起始为空（同 Windows）：额度随空闲时间按 cap 攒。 */
        static final double BURST_SEC = 0.25;
        private double rate;
        private double tokens;
        private long last;

        public Bucket(int kbps) {
            rate = kbps > 0 ? kbps * 128.0 : 0;
            tokens = 0;                     // èµ·å§ä¸ºç©ºï¼ç­æ ·æ¬æµçæ¯çº¯éçï¼ä¸å«èµ·å§çªå
            last = System.nanoTime();
        }

        /**
         * 原地更新速率（场景切换 / 停止模拟时调用）。
         * 必须原地改而不是 new 一个新桶：已在途的连接持有的是旧桶引用，
         * 换成新对象的话它们会一直按旧速率跑，表现为「点了停止但还是慢」。
         */
        public synchronized void setKbps(int kbps) {
            refill();
            rate = kbps > 0 ? kbps * 128.0 : 0;
            tokens = Math.min(tokens, cap());
            if (rate <= 0) tokens = 0;      // 不限速：把欠账清零
            notifyAll();                    // 唤醒正在等令牌的线程，立即恢复
        }

        /**
         * 预扣式令牌桶：先扣除再等待，保证多线程共享时总速率不超上限。
         * （若先等待再扣除，并发线程都会看到"有令牌"，导致实际速率成倍超标）
         */
        public synchronized void consume(int n) throws InterruptedException {
            if (rate <= 0) return;
            refill();
            tokens -= n;                    // 预扣（允许为负）
            try {
                while (tokens < 0) {
                    if (rate <= 0) {        // 限速被取消：立刻放行，避免除零与永久等待
                        tokens = 0;
                        return;
                    }
                    long ms = (long) Math.ceil((-tokens) / rate * 1000);
                    wait(Math.max(1, Math.min(ms, 250)));
                    refill();
                }
            } catch (InterruptedException ie) {
                // 补偿预扣：本次没等到令牌就放行了，这笔账不能留在桶里。
                // 否则会话关闭打断 worker 线程时，每次中断都留下一笔"幽灵欠债"，
                // 并发连接多、中断多，欠债会累积到远超实际流量的规模 ——
                // 实测 8 并发后单连接 256KB 卡 90s 以上、要几分钟才自然还清。
                tokens = Math.min(tokens + n, cap());
                throw ie;
            }
        }

        private double cap() {
            return rate * BURST_SEC;
        }

        private void refill() {
            long now = System.nanoTime();
            if (tokens < cap()) {
                tokens = Math.min(tokens + (now - last) / 1e9 * rate, cap());
            }
            last = now;
        }
    }
}

class ConnCtx {
    public final Socket client;
    public Socket upstream;
    public String label = "?";
    private volatile boolean aborted = false;   // 模拟断连标记：积压数据不必投递
    private final java.util.concurrent.atomic.AtomicLong rttStartNanos =
            new java.util.concurrent.atomic.AtomicLong(0L);

    ConnCtx(Socket client) {
        this.client = client;
    }

    /** 开始一次闭环往返计时（在请求头注入上行延迟之前调用） */
    public void beginRtt() {
        rttStartNanos.set(System.nanoTime());
    }

    /** 隧道上行载荷到达：尚未计时则起算（CONNECT 隧道不含握手本身） */
    public void onUpRead() {
        rttStartNanos.compareAndSet(0L, System.nanoTime());
    }

    /** 下行载荷经延迟队列真正写给客户端后结算一次 RTT */
    public void onDownFlushed() {
        long st = rttStartNanos.getAndSet(0L);
        if (st > 0L) WeakNet.I.recordRtt((System.nanoTime() - st) / 1000000L);
    }

    public void attach(Socket up, String label) {
        this.upstream = up;
        this.label = label;
    }

    public void closeAll() {
        aborted = true;
        cleanup();
    }

    public boolean isAborted() {
        return aborted;
    }

    public void cleanup() {
        WeakNet.I.unregister(client);
        WeakNet.I.unregister(upstream);
        close(client);
        close(upstream);
    }

    private static void close(Socket s) {
        if (s == null) return;
        try {
            s.close();
        } catch (Exception e) {
            // ignore
        }
    }
}

class Util {
    /** 按 ISO-8859-1 读取一行（不含换行符） */
    public static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream bo = new ByteArrayOutputStream();
        int c = -1;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            bo.write(c);
        }
        if (c == -1 && bo.size() == 0) return null;
        String s = new String(bo.toByteArray(), "ISO-8859-1");
        if (s.endsWith("\r")) s = s.substring(0, s.length() - 1);
        return s;
    }

    public static void writeAscii(Socket s, String text) {
        try {
            s.getOutputStream().write(text.getBytes("ISO-8859-1"));
            s.getOutputStream().flush();
        } catch (Exception e) {
            // ignore
        }
    }

    public static String safe(String s) {
        if (s == null) return "";
        return s.length() > 80 ? s.substring(0, 80) : s;
    }

    /**
     * 日志 / 事件 / 报告里的 URL：只保留路径与参数名，参数值一律打码。
     *
     * 与桌面版 `_redact_url` 同语义。connect 事件会进日志并随报告导出，
     * query 里的 token、一次性 code、搜索词不该跟着外发；参数名保留，
     * 排查「哪个接口慢」还要靠它。
     */
    public static String redactUrl(String s) {
        if (s == null) return "";
        int q = s.indexOf('?');
        if (q < 0) return s;
        String base = s.substring(0, q);
        String rest = s.substring(q + 1);
        if (rest.isEmpty()) return base + "?";
        int end = rest.length();
        for (int i = 0; i < rest.length(); i++) {
            char ch = rest.charAt(i);
            if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n'
                    || ch == '"' || ch == '\'') {
                end = i;
                break;
            }
        }
        String query = rest.substring(0, end);
        String tail = rest.substring(end);
        StringBuilder sb = new StringBuilder();
        for (String seg : query.split("&")) {
            if (seg.isEmpty()) continue;
            if (sb.length() > 0) sb.append('&');
            int eq = seg.indexOf('=');
            sb.append(eq >= 0 ? seg.substring(0, eq) : seg).append("=***");
        }
        return base + "?" + sb + tail;
    }
}
