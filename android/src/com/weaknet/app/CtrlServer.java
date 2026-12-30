package com.weaknet.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** 控制 HTTP 服务：只提供 /api/*（界面改为 App 原生 MainActivity） */
public class CtrlServer implements Runnable {
    private static final String JSON_CT = "application/json; charset=utf-8";

    private final int port;
    private final ProxyServer proxy;
    private final android.content.Context ctx;
    private ServerSocket server;
    private volatile boolean stopped = false;
    /** 控制请求处理池：GUI 每 500ms poll 一次 /api/status，来一个请求建一个线程
     *  纯属浪费；控制接口都是低频小请求，4 个线程足够（多客户端同时 poll 也不堵）。
     *  队列必须有界：newFixedThreadPool 默认用无界 LinkedBlockingQueue，慢请求会
     *  无限堆积直到 OOM；满了直接回 503（见 BUSY_REJECT），绝不让 accept 线程
     *  代跑 Handler —— CallerRuns 会在 accept 线程里解析请求体，30s 的 socket
     *  超时足以把整个 accept 循环停摆，后续请求全部连不进来。 */
    private static final int QUEUE_CTRL = 64;
    private static final int QUEUE_PUSH = 32;

    /** 队列饱和时的拒绝策略：在提交线程（accept）只写一个极短响应就关 socket，
     *  不解析请求体、不执行业务。推送任务不带 socket，饱和时直接丢弃即可。 */
    private static final java.util.concurrent.RejectedExecutionHandler BUSY_REJECT =
            new java.util.concurrent.RejectedExecutionHandler() {
                public void rejectedExecution(Runnable r,
                        java.util.concurrent.ThreadPoolExecutor e) {
                    if (r instanceof Handler) ((Handler) r).rejectBusy();
                }
            };
    private final java.util.concurrent.ThreadPoolExecutor pool =
            new java.util.concurrent.ThreadPoolExecutor(4, 4, 0L,
                    java.util.concurrent.TimeUnit.MILLISECONDS,
                    new java.util.concurrent.LinkedBlockingQueue<Runnable>(QUEUE_CTRL),
                    new java.util.concurrent.ThreadFactory() {
                        public Thread newThread(Runnable r) {
                            Thread t = new Thread(r, "ctrl-req");
                            t.setDaemon(true);
                            return t;
                        }
                    },
                    BUSY_REJECT);
    /** 推送独立成池：同步 HTTP 最长要等十几秒，不能占着控制池把状态轮询全堵住 */
    private final java.util.concurrent.ThreadPoolExecutor pushPool =
            new java.util.concurrent.ThreadPoolExecutor(2, 2, 0L,
                    java.util.concurrent.TimeUnit.MILLISECONDS,
                    new java.util.concurrent.LinkedBlockingQueue<Runnable>(QUEUE_PUSH),
                    new java.util.concurrent.ThreadFactory() {
                        public Thread newThread(Runnable r) {
                            Thread t = new Thread(r, "share-push");
                            t.setDaemon(true);
                            return t;
                        }
                    },
                    BUSY_REJECT);

    public CtrlServer(int port, ProxyServer proxy, android.content.Context ctx) {
        this.port = port;
        this.proxy = proxy;
        this.ctx = ctx;
        MyPresets.bind(ctx);        // 自定义场景要落 SharedPreferences，先把上下文备好
        MyCombos.bind(ctx);         // 弱网组合同理（同一个 weaknet 存储，不同 key）
        FloatSettings.bind(ctx);    // 悬浮窗设置同理
    }

    public void run() {
        try {
            server = new ServerSocket();
            server.setReuseAddress(true);
            server.bind(new InetSocketAddress("127.0.0.1", port));
        } catch (IOException e) {
            WeakNet.I.log("error", "控制台启动失败：" + e.getMessage());
            return;
        }
        WeakNet.I.log("config", "控制台启动 127.0.0.1:" + port);
        while (!stopped) {
            try {
                Socket c = server.accept();
                pool.execute(new Handler(c));
            } catch (IOException e) {
                if (stopped) break;
            }
        }
    }

    public void stop() {
        stopped = true;
        try {
            if (server != null) server.close();
        } catch (Exception e) {
            // ignore
        }
        pool.shutdownNow();
        pushPool.shutdownNow();
    }

    /** JSON 数组 → 字符串列表（没有就给个空列表，省得每个路由都判一遍 null） */
    /** 限速开关的 enable 只认真正的布尔，与 Windows 端 /api/run 同构。
     *
     *  不能用 JSONObject.optBoolean：它对字符串 "false" 返回 false、对 "true"
     *  返回 true，而 Windows 端对任何非布尔一律 400（历史缺陷 bool("false")==True
     *  就是这么来的，见 tests/test_integration_ctrl_config.py）。两端对同一份
     *  {"enable":"false"} 一个 200 一个 400，是跨端行为语义漂移。这里改为：
     *  只有 JSON true/false 才返回 Boolean，其余（字符串/数字/缺省）返回 null
     *  表示「非法」，由调用方回 400。
     *
     *  参数是 JSONObject.opt("enable") 的结果 Object 而非 JSONObject 本身，
     *  这样纯 JVM 测试（android.jar 的 org.json 是运行时 Stub，new 不出来）
     *  也能直接喂 Boolean/String/Integer/null 验证判定。null 是合法 opt 返回值，
     *  用 Boolean 对象（可为 null）而非 boolean 原始类型表达「非法」三态。 */
    static Boolean strictEnable(Object v) {
        return (v instanceof Boolean) ? (Boolean) v : null;
    }

    private static List<String> jsonList(JSONArray a) {
        List<String> out = new ArrayList<String>();
        if (a == null) return out;
        for (int i = 0; i < a.length(); i++) out.add(a.optString(i, ""));
        return out;
    }

    class Handler implements Runnable {
        private final Socket sock;
        /** 异步响应（推送不能占着 4 线程的控制池等对方回包） */
        private volatile boolean async = false;
        /** 本请求是否通过 Host/Origin 校验（不通过直接 403） */
        private boolean localOk = false;

        Handler(Socket s) {
            sock = s;
        }

        /** 被 BUSY_REJECT 在 accept 线程调用：只发一个短响应就关 socket，
         *  绝不读请求体、绝不跑业务，避免 30s 超时把 accept 循环拖死。 */
        void rejectBusy() {
            try {
                respond(503, JSON_CT, "{\"error\":\"busy\"}".getBytes("UTF-8"));
            } catch (Exception e) {
                // ignore：客户端可能已断开
            } finally {
                try { sock.close(); } catch (Exception e) { /* ignore */ }
            }
        }

        public void run() {
            try {
                sock.setSoTimeout(30000);
                BufferedInputStream in = new BufferedInputStream(sock.getInputStream());
                HttpIn.Req req;
                try {
                    req = HttpIn.read(in, HttpIn.MAX_BODY_CTRL);
                } catch (HttpIn.Bad bad) {
                    // 不回显解析异常细节（可能是对方构造的畸形输入）
                    respond(bad.code, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    return;
                }
                if (req == null) return;
                // 与 Windows ctrl_host_ok 同构：只绑回环还不够，网页/DNS rebinding
                // 照样能把请求打进来。校验失败一律 403，且不带任何 token。
                localOk = CtrlHostCheck.ok(req.header("host"), req.header("origin"), port);
                if (!localOk) {
                    respond(403, JSON_CT, "{\"error\":\"forbidden\"}".getBytes("UTF-8"));
                    return;
                }
                String path = req.path;
                int q = path.indexOf('?');
                if (q >= 0) path = path.substring(0, q);
                // GET 写操作：浏览器跨站发起的请求一律拒绝。网页 <img src> 不带
                // Origin（Host 校验放行），但现代浏览器一定带 Sec-Fetch-Site；
                // curl/adb 不带该头，照常可用 —— 不加 token/Content-Type/访问码，
                // 不增加任何使用门槛。与 Windows 端 _browser_get_write_blocked 同构。
                if ("GET".equalsIgnoreCase(req.method) && "/api/stop".equals(path)) {
                    String site = req.header("sec-fetch-site");
                    if (site != null && site.length() > 0
                            && !"none".equalsIgnoreCase(site)) {
                        respond(403, JSON_CT,
                                "{\"error\":\"forbidden\"}".getBytes("UTF-8"));
                        return;
                    }
                }
                route(req.method, path, req.body == null ? "" : req.body);
            } catch (Exception e) {
                // ignore
            } finally {
                if (async) {
                    // 由异步任务负责回包并关连接
                } else {
                    finish();
                }
            }
        }

        private void finish() {
            try {
                sock.close();
            } catch (Exception e) {
                // ignore
            }
        }

        private void route(String method, String path, String body) throws Exception {
            // 控制接口只接受 GET / POST。以前完全不看方法，DELETE /api/status 也会返回 200，
            // 脚本里写错方法时会静默「成功」，很难发现。
            if (!"GET".equals(method) && !"POST".equals(method) && path.startsWith("/api/")) {
                respond(405, JSON_CT, "{\"error\":\"method not allowed\"}".getBytes("UTF-8"));
                return;
            }
            // 网页控制台已下线，界面在 App 原生 MainActivity 里。
            // 这里只保留 HTTP API（脚本/自动化仍可调用），访问根路径给一句说明而不是空白页。
            if ("/".equals(path) || "/index.html".equals(path)) {
                respond(200, "text/plain; charset=utf-8",
                        ("WeakNet\n\n控制台已改为 App 原生界面，网页端不再提供。\n"
                                + "HTTP 控制接口仍可用，见 /api/status。\n").getBytes("UTF-8"));
                return;
            }
            if ("/api/status".equals(path)) {
                respond(200, JSON_CT, statusJson().toString().getBytes("UTF-8"));
                return;
            }
            // 与 Windows 端同构：参数表来自 spec/spec.json（安卓侧是生成的 SpecGen），
            // spec_hash 用来断言两端确实载入了同一份规格。
            if ("/api/params".equals(path)) {
                respond(200, JSON_CT, SpecGen.paramsJson().toString().getBytes("UTF-8"));
                return;
            }
            // ---- 环境共享：只读状态，便于脚本验证「手机也能被 PC 发现 / 收到推送」----
            // 控制口只认 /api/share/status；共享端口 8900 上的 POST /api/share 是
            // 「提交推送」，同名不同义。旧别名 GET /api/share 已下线，避免脚本混淆两个端口。
            if ("/api/share/status".equals(path)) {
                if ("POST".equals(method)) {
                    respond(405, JSON_CT,
                            "{\"error\":\"method not allowed, use POST /api/push\"}"
                                    .getBytes("UTF-8"));
                    return;
                }
                respond(200, JSON_CT, ShareNet.statusJson().toString().getBytes("UTF-8"));
                return;
            }
            if ("/api/share/pin".equals(path)) {
                // 与 Windows 端同名同语义：GET 看状态，POST 改 PIN / 旧版兼容开关
                if ("POST".equals(method)) {
                    try {
                        JSONObject d = new JSONObject(body);
                        JSONObject r;
                        if (d.has("allow_legacy")) {
                            r = ShareNet.setAllowLegacy(d.optBoolean("allow_legacy"));
                        } else {
                            r = ShareNet.setPin(d.optString("pin", ""), d.optBoolean("refresh"));
                        }
                        respond(r.optBoolean("ok") ? 200 : 400, JSON_CT,
                                r.toString().getBytes("UTF-8"));
                    } catch (Exception e) {
                        respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    }
                } else {
                    respond(200, JSON_CT, ShareNet.pinStatusJson().toString().getBytes("UTF-8"));
                }
                return;
            }
            if ("POST".equals(method) && "/api/share/name".equals(path)) {
                try {
                    ShareNet.setUserName(new JSONObject(body).optString("name", ""));
                    respond(200, JSON_CT, ShareNet.statusJson().toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                }
                return;
            }
            if ("POST".equals(method) && "/api/push".equals(path)) {
                // 给脚本用：{peer: "<id>" | {ip, share} | "ip:port", ids: [...], combo_ids: [...]}
                // /api/push 与 Windows 同名同义；旧路径 /api/share/push 已下线
                final ShareNet.Peer fp;
                final List<String> flist;
                final List<String> fclist;
                try {
                    JSONObject d = new JSONObject(body);
                    fp = resolvePeer(d);
                    flist = jsonList(d.optJSONArray("ids"));
                    fclist = jsonList(d.optJSONArray("combo_ids"));
                } catch (Exception e) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    return;
                }
                if (fp == null) {
                    respond(400, JSON_CT, "{\"error\":\"bad peer\"}".getBytes("UTF-8"));
                    return;
                }
                // 推送是同步 HTTP（对方 6s 连/读超时），放到独立池里跑；
                // 本请求先不关 socket，由任务回包后关闭 —— 否则控制池的 4 个线程会被堵死
                async = true;
                pushPool.execute(new Runnable() {
                    public void run() {
                        JSONObject o = new JSONObject();
                        try {
                            ShareNet.PushResult pr = ShareNet.push(fp, flist, fclist);
                            o.put("ok", pr.ok);
                            o.put("msg", pr.msg);
                            JSONArray acc = new JSONArray();
                            for (String s : pr.accepted) acc.put(s);
                            o.put("accepted", acc);
                            JSONArray pen = new JSONArray();
                            for (String s : pr.pending) pen.put(s);
                            o.put("pending", pen);
                            JSONArray drp = new JSONArray();
                            for (String s : pr.dropped) drp.put(s);
                            o.put("dropped", drp);
                        } catch (Exception e) {
                            WeakNet.I.log("error", "推送失败：" + e.getMessage());
                            try {
                                o.put("ok", false);
                                o.put("msg", "推送失败（内部错误）");
                            } catch (Exception ignore) {
                            }
                        }
                        try {
                            respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                        } catch (Exception e) {
                            // 对方已断开：结果已进日志
                        } finally {
                            finish();
                        }
                    }
                });
                return;
            }
            if ("GET".equals(method) && "/api/inbox".equals(path)) {
                // 收件箱列表：kind 区分「环境」和「组合」，与桌面端 /api/inbox 同构
                try {
                    JSONArray arr = new JSONArray();
                    long now = System.currentTimeMillis();
                    for (ShareNet.InboxItem it : ShareNet.inboxList()) {
                        JSONObject o = new JSONObject();
                        o.put("id", it.id);
                        o.put("from", it.from);
                        o.put("name", it.name);
                        o.put("kind", it.kind);
                        o.put("ago", (int) ((now - it.at) / 1000));
                        if ("combo".equals(it.kind)) {
                            o.put("combo", it.combo);
                        } else {
                            o.put("profile", it.profile);
                        }
                        arr.put(o);
                    }
                    JSONObject o = new JSONObject();
                    o.put("items", arr);
                    respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    respond(500, JSON_CT, "{\"error\":\"inbox failed\"}".getBytes("UTF-8"));
                }
                return;
            }
            if ("POST".equals(method) && "/api/inbox/resolve".equals(path)) {
                try {
                    JSONObject d = new JSONObject(body);
                    JSONObject r = ShareNet.resolveInbox(d.optString("id", ""),
                            d.optString("action", "keep"), d.optString("name", ""));
                    respond(200, JSON_CT, r.toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                }
                return;
            }
            if ("/api/peers".equals(path)) {
                // 与 Windows /api/peers 同构：items + self + discover
                JSONObject s = ShareNet.statusJson();
                JSONArray items = new JSONArray();
                JSONArray src = s.optJSONArray("peers");
                if (src != null) {
                    for (int i = 0; i < src.length(); i++) {
                        JSONObject p = src.optJSONObject(i);
                        if (p == null) continue;
                        JSONObject it = new JSONObject();
                        it.put("id", p.optString("id", ""));
                        it.put("name", p.optString("name", ""));
                        it.put("ip", p.optString("ip", ""));
                        it.put("platform", p.optString("platform", ""));
                        it.put("share", p.optInt("share", 0));
                        it.put("ver", p.optInt("ver", 1));
                        it.put("pin_ok", p.optBoolean("pin_ok", false));
                        it.put("ago", p.optInt("ago", 0));
                        items.put(it);
                    }
                }
                JSONObject o = new JSONObject();
                o.put("items", items);
                JSONObject self = new JSONObject();
                self.put("name", s.optString("name", ""));
                self.put("id", s.optString("id", ""));
                self.put("share", s.optInt("share_port", 0));
                self.put("lan_ip", s.optString("lan_ip", ""));
                o.put("self", self);
                o.put("discover", s.optBoolean("discover", false));
                respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                return;
            }
            if ("/api/presets".equals(path)) {
                JSONArray a = new JSONArray();
                for (String k : Profile.KEYS) {
                    JSONObject o = new JSONObject();
                    o.put("key", k);
                    o.put("name", Profile.build(k).name);
                    o.put("cat", Profile.catOf(k));
                    a.put(o);
                }
                respond(200, JSON_CT, a.toString().getBytes("UTF-8"));
                return;
            }
            // ---- 自定义栏：用户命名保存的参数（与桌面版接口一致）----
            if ("/api/upresets".equals(path)) {
                respond(200, JSON_CT, MyPresets.listJson().toString().getBytes("UTF-8"));
                return;
            }
            // ---- 配置模板（schema=1，与 Windows wn_config_tpl.py 互通）----
            if ("/api/config/template".equals(path) && method.equals("GET")) {
                try {
                    String ver = ctx.getPackageManager()
                            .getPackageInfo(ctx.getPackageName(), 0).versionName;
                    String json = ConfigTplIo.exportJson(ver,
                            System.currentTimeMillis() / 1000L, "android");
                    respond(200, JSON_CT, json.getBytes("UTF-8"));
                } catch (Exception e) {
                    respond(500, JSON_CT, "{\"error\":\"export failed\"}".getBytes("UTF-8"));
                }
                return;
            }
            if ("/api/config/template".equals(path) && method.equals("POST")) {
                try {
                    List<Map<String, Object>> plan = ConfigTplIo.plan(
                            ConfigTplIo.parse(body), false);
                    ConfigTpl.ApplyResult res = ConfigTplIo.applyPlan(plan);
                    JSONObject o = new JSONObject();
                    o.put("ok", res.ok());
                    o.put("applied", res.applied);
                    o.put("total", res.total);
                    if (res.error != null) o.put("error", res.error);
                    respond(res.ok() ? 200 : 400, JSON_CT, o.toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    JSONObject o = new JSONObject();
                    try {
                        o.put("error", e.getMessage() == null ? "bad template" : e.getMessage());
                    } catch (Exception ignore) {
                    }
                    respond(400, JSON_CT, o.toString().getBytes("UTF-8"));
                }
                return;
            }
            if (method.equals("POST") && "/api/upreset".equals(path)) {
                try {
                    JSONObject d = new JSONObject(body);
                    MyPresets.Item it = MyPresets.save(d.optString("id", ""),
                            d.optString("name", ""), d.optJSONObject("profile"));
                    WeakNet.I.log("config", "保存自定义场景：" + it.name);
                    JSONObject o = new JSONObject();
                    o.put("ok", true);
                    o.put("id", it.id);
                    o.put("name", it.name);
                    o.put("items", MyPresets.toJsonArray());
                    respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                }
                return;
            }
            if (method.equals("POST") && "/api/upreset/del".equals(path)) {
                String id = null;
                try {
                    id = new JSONObject(body).optString("id", "");
                } catch (Exception e) {
                    id = null;
                }
                if (id == null || id.length() == 0) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    return;
                }
                MyPresets.Item hit = MyPresets.find(id);
                boolean ok = MyPresets.delete(id);
                if (ok) WeakNet.I.log("config", "删除自定义场景：" + (hit != null ? hit.name : id));
                JSONObject o = new JSONObject();
                try {
                    o.put("ok", ok);
                    o.put("items", MyPresets.toJsonArray());
                } catch (Exception e) {
                    // ignore
                }
                respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                return;
            }
            if ("/api/targets".equals(path)) {
                // 可接管的目标 = 已安装的应用（与手机端「指定程序」共用 AppList，结果一致）
                JSONObject o = new JSONObject();
                o.put("type", "package");
                o.put("unit", "应用");
                JSONArray a = new JSONArray();
                java.util.List<AppList.Row> rows = AppList.load(ctx);
                try {
                    for (AppList.Row r : rows) {
                        JSONObject it = new JSONObject();
                        it.put("id", r.id);
                        it.put("name", r.name);
                        it.put("desc", r.id);
                        a.put(it);
                    }
                } catch (Exception e) {
                    WeakNet.I.log("error", "读取应用列表失败：" + e.getMessage());
                }
                WeakNet.I.log("config", "应用列表：" + rows.size() + " 个");
                o.put("items", a);
                respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                return;
            }
            if ("/api/scope".equals(path)) {
                if (method.equals("POST") && body != null && body.length() > 0) {
                    try {
                        JSONObject d = new JSONObject(body);
                        JSONArray arr = d.optJSONArray("list");
                        java.util.List<String> pkgs = new java.util.ArrayList<String>();
                        if (arr != null) {
                            for (int i = 0; i < arr.length(); i++) pkgs.add(arr.optString(i, ""));
                        }
                        String mode = WeakNet.I.setScope(d.optString("mode", "all"), pkgs);
                        if ("only".equals(mode)) {
                            WeakNet.I.log("config", "接管范围：仅 " + (pkgs.isEmpty()
                                    ? "（空名单=不接管任何 App）" : joinPkgs(pkgs)));
                        } else if ("exclude".equals(mode)) {
                            WeakNet.I.log("config", "接管范围：排除 " + (pkgs.isEmpty()
                                    ? "（空名单=全部接管）" : joinPkgs(pkgs)));
                        } else {
                            WeakNet.I.log("config", "接管范围：全部 App");
                        }
                        // 范围变了必须重建 tun：VpnService 的应用过滤只在 establish() 时生效
                        if (VpnNetService.active) rebuildVpn();
                    } catch (Exception e) {
                        respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                        return;
                    }
                }
                JSONObject o = new JSONObject();
                o.put("mode", WeakNet.I.scopeMode);
                o.put("supported", true);
                JSONArray a = new JSONArray();
                for (String p : new java.util.ArrayList<String>(WeakNet.I.scopePkgs)) a.put(p);
                o.put("list", a);
                respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                return;
            }
            // ---- 悬浮窗（限速飘窗）设置：显示哪些行 / 自定义文本 / 字号 / 透明度 ----
            if ("/api/float".equals(path)) {
                if (method.equals("POST") && body != null && body.length() > 0) {
                    try {
                        JSONObject d = new JSONObject(body);
                        java.util.List<String> lines = new java.util.ArrayList<String>();
                        JSONArray arr = d.optJSONArray("lines");
                        if (arr != null) {
                            for (int i = 0; i < arr.length(); i++) lines.add(arr.optString(i, ""));
                        }
                        FloatSettings.S s = FloatSettings.save(lines, d.optString("custom", ""),
                                (float) d.optDouble("alpha", 0.92), d.optInt("text_sp", 10));
                        FloatWindow.reload();      // 正在显示就按新设置重建，立刻看到效果
                        WeakNet.I.log("config", "悬浮窗设置：" + (s.lines.isEmpty()
                                ? "仅标题行" : s.lines.size() + " 行"));
                        JSONObject o = new JSONObject();
                        o.put("ok", true);
                        o.put("settings", FloatSettings.toJson(s));
                        o.put("shown", FloatWindow.isShown());
                        respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                    } catch (Exception e) {
                        respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    }
                    return;
                }
                respond(200, JSON_CT, FloatSettings.describe(ctx).toString().getBytes("UTF-8"));
                return;
            }
            if (method.equals("POST") && "/api/float/show".equals(path)) {
                boolean want = false;
                try {
                    want = new JSONObject(body).optBoolean("show", false);
                } catch (Exception e) {
                    // ignore
                }
                boolean ok = true;
                String msg;
                if (want) {
                    if (!FloatWindow.canOverlay(ctx)) {
                        ok = false;
                        msg = "未授予悬浮窗权限";
                    } else {
                        FloatWindow.get(ctx).show();
                        ok = waitShown(true);      // show() 是 post 到主线程的，等它真的挂上
                        msg = ok ? "飘窗已显示" : "飘窗显示失败";
                    }
                } else {
                    FloatWindow.get(ctx).hide();
                    ok = waitShown(false);
                    msg = "飘窗已收起";
                }
                JSONObject o = new JSONObject();
                o.put("ok", ok);
                o.put("shown", FloatWindow.isShown());
                o.put("can_overlay", FloatWindow.canOverlay(ctx));
                o.put("msg", msg);
                respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                return;
            }
            if (method.equals("POST") && "/api/preset".equals(path)) {
                String key = null;
                try {
                    key = new JSONObject(body).optString("key");
                } catch (Exception e) {
                    // ignore
                }
                // "c:<id>" = 弱网组合：与 App 里点组合按钮走同一条路
                // （已开限速就立刻按序播放，没开只选中，不替用户偷偷开始限速）
                if (key != null && key.startsWith(MyCombos.KEY_PREFIX)) {
                    MyCombos.Item ci = MyCombos.find(key.substring(MyCombos.KEY_PREFIX.length()));
                    if (ci == null) {
                        respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                        return;
                    }
                    boolean applied = WeakNet.I.selectCombo(ci);
                    respond(200, JSON_CT, ("{\"ok\":true,\"applied\":" + applied
                            + ",\"kind\":\"combo\"}").getBytes("UTF-8"));
                    return;
                }
                Profile p = buildKeyProfile(key);       // 内置预设 或 自定义场景（u:<id>）
                if (p == null) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    return;
                }
                // 与 App 界面（MainPanels.java）同一条规矩：没在测试时只是选中，
                // 没生效就不能记成「切换场景」，否则报告会把没测过的场景算进去。
                // 暂停中 limitOn 仍为 true，但参数并未落地（见 WeakNet.selectScene
                // 的 whilePaused 分支），同样只能记「选择场景：」。
                boolean testing = WeakNet.I.limitOn && !WeakNet.I.paused;
                WeakNet.I.selectScene(p, key);
                WeakNet.I.log("config", (testing ? "切换场景：" : "选择场景：") + p.name);
                // C6：与 combo 分支、Windows 端同形——ok 表示「选中这个操作成功」，
                // applied 才表示「真的落到引擎参数上」。没开限速 / 暂停中 applied=false
                // 仍是 200（选中本身成功），不增加任何使用门槛。
                respond(200, JSON_CT, ("{\"ok\":true,\"applied\":" + testing
                        + ",\"kind\":\"preset\"}").getBytes("UTF-8"));
                return;
            }
            // GET /api/combos：弱网组合列表（含每段 steps 与一行摘要）
            if ("/api/combos".equals(path)) {
                respond(200, JSON_CT, MyCombos.listJson().toString().getBytes("UTF-8"));
                return;
            }

            // POST /api/combo：新增或覆盖一支组合 {id?, name, loop, steps:[{key,minutes,seconds}]}
            if (method.equals("POST") && "/api/combo".equals(path)) {
                try {
                    JSONObject o = new JSONObject(body);
                    boolean loop = o.optBoolean("loop", false);
                    List<MyCombos.Step> steps = new ArrayList<MyCombos.Step>();
                    JSONArray ss = o.optJSONArray("steps");
                    if (ss != null) {
                        for (int i = 0; i < ss.length(); i++) {
                            JSONObject so = ss.optJSONObject(i);
                            if (so == null) continue;
                            MyCombos.Step s = new MyCombos.Step();
                            s.key = so.optString("key", "");
                            s.minutes = so.optInt("minutes", 0);
                            s.seconds = so.optInt("seconds", 0);
                            steps.add(s);
                        }
                    }
                    // 与桌面 /api/combo 同语义：保存前校验 u: 自定义场景引用，
                    // 不存下「看着排好了、播起来全是空段」的组合
                    List<String> badRefs = MyCombos.missingRefs(steps);
                    if (!badRefs.isEmpty()) {
                        StringBuilder sb = new StringBuilder("第 ");
                        for (int i = 0; i < badRefs.size(); i++) {
                            if (i > 0) sb.append("、");
                            sb.append(badRefs.get(i));
                        }
                        sb.append(" 段引用的场景不存在，请先在编辑器里改掉");
                        JSONObject err = new JSONObject();
                        err.put("error", sb.toString());
                        respond(400, JSON_CT, err.toString().getBytes("UTF-8"));
                        return;
                    }
                    // 与桌面 /api/combo 同语义：省略或 null 保留已有规则；
                    // 显式给出 trigger（含 {} 或非法值）则以本次为准，非法/空即清空
                    boolean hasTrig = o.has("trigger") && !o.isNull("trigger");
                    MyCombos.Trigger trig = hasTrig
                            ? MyCombos.Trigger.from(o.optJSONObject("trigger")) : null;
                    MyCombos.Item it = MyCombos.save(
                            o.optString("id", null), o.optString("name", ""), loop, steps,
                            trig, hasTrig);
                    if (it == null) {
                        // 一段都留不下：不当成保存成功，否则调用方会以为库里多了一支空组合
                        respond(400, JSON_CT,
                                "{\"error\":\"没有一段能用的场景\"}".getBytes("UTF-8"));
                        return;
                    }
                    JSONObject r = new JSONObject();
                    r.put("ok", true);
                    r.put("id", it.id);
                    r.put("name", it.name);
                    r.put("steps", it.steps.size());
                    respond(200, JSON_CT, r.toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    WeakNet.I.log("error", "保存组合失败：" + e.getMessage());
                    respond(500, JSON_CT, "{\"error\":\"internal error\"}".getBytes("UTF-8"));
                }
                return;
            }

            // POST /api/combo/delete：{id}。删的这支万一正在播，立刻停，别让它继续改参数
            if (method.equals("POST") && "/api/combo/delete".equals(path)) {
                String cid = null;
                try {
                    cid = new JSONObject(body).optString("id");
                } catch (Exception e) {
                    // ignore
                }
                // 删的这支是不是「当前这支」：正在播放（comboId）或被选中（presetKey）
                // 都要复位，否则 presetKey 悬挂指向已删除的组合、弱网参数无限期残留。
                boolean active = (cid != null && cid.equals(WeakNet.I.comboId))
                        || (cid != null && ("c:" + cid).equals(WeakNet.I.presetKey));
                boolean ok = MyCombos.delete(cid);
                if (active) {
                    // 与界面删除（ComboSheet.doDelete）同一条路径：停播放 + 回直连 + 关总开关
                    WeakNet.I.stopCombo();
                    WeakNet.I.setProfile(new Profile(), "direct");
                    WeakNet.I.limitOn = false;
                    WeakNet.I.log("config", "删除组合后切回直连");
                }
                respond(200, JSON_CT, ("{\"ok\":" + ok + "}").getBytes("UTF-8"));
                return;
            }

            if (method.equals("POST") && "/api/profile".equals(path)) {
                try {
                    JSONObject o = new JSONObject(body);
                    Profile p = Profile.custom(o);
                    WeakNet.I.setProfile(p, "custom");
                    // 应用即生效：与 Windows set_profile 的 limit_on = has_limits(prof)
                    // 对齐。setProfile 本身不动开关（selectScene 也走它，「选中不生效」），
                    // 所以这条语义只在 /api/profile 这个入口显式补齐。
                    // 全零参数落地即「不限速」，开关跟着回关，避免 limit_on=true 的假开启。
                    if (WeakNet.limitOnForApply(p)) {
                        if (!WeakNet.I.limitOn) WeakNet.I.setLimitOn(true, p);
                        WeakNet.I.log("config", "应用自定义参数");
                    } else if (WeakNet.I.limitOn) {
                        WeakNet.I.setLimitOn(false, null);
                        WeakNet.I.log("config", "自定义参数不含任何限制，限速开关已复位为关");
                    } else {
                        WeakNet.I.log("config", "应用自定义参数");
                    }
                    respond(200, JSON_CT, ("{\"ok\":true,\"limit_on\":" + WeakNet.I.limitOn + "}")
                            .getBytes("UTF-8"));
                } catch (Exception e) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                }
                return;
            }
            // 限速总开关：App 启动后默认关闭，用户点「开启限速」才生效
            if (method.equals("POST") && "/api/run".equals(path)) {
                Boolean enable;
                try {
                    enable = strictEnable(new JSONObject(body).opt("enable"));
                } catch (Exception e) {
                    enable = null;
                }
                if (enable == null) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    return;
                }
                Profile restore = null;
                if (enable) {
                    // 解析收敛到 WeakNet.resolveEnableRestore（复测 4.1 修复：
                    // custom 在 关→开 后不再取被「关闭」清空的当前 profile，
                    // 改回落 lastProfile —— 真机三步复现过假开启：4000 → 关 → 再开 down=0）
                    restore = WeakNet.I.resolveEnableRestore(
                            buildKeyProfile(WeakNet.I.presetKey));
                }
                WeakNet.I.setLimitOn(enable, restore);
                // 选中的是弱网组合时，上面那支静态 restore 不算数：
                // 让播放序列自己按 steps 把第一段顶上去
                boolean combo = enable && WeakNet.I.resumeIfCombo();
                WeakNet.I.log("config", enable
                        ? (combo ? "开启限速，开始播放组合：" + WeakNet.I.comboProgress()
                                 : "开启限速：" + WeakNet.I.profile.name)
                        : "停止限速（恢复直连，场景保留：" + WeakNet.I.presetKey + "）");
                respond(200, JSON_CT, ("{\"ok\":true,\"limit_on\":" + WeakNet.I.limitOn + "}")
                        .getBytes("UTF-8"));
                return;
            }
            // GET /api/run：查询当前开关状态（与 Windows 端同构，脚本/前端轮询用）
            if ("/api/run".equals(path)) {
                respond(200, JSON_CT, ("{\"ok\":true,\"limit_on\":" + WeakNet.I.limitOn + "}")
                        .getBytes("UTF-8"));
                return;
            }
            // 本机身份（与 Windows /api/me 同构；共享只读状态另见 /api/share/status）
            if ("/api/me".equals(path)) {
                if (method.equals("POST") && body != null && body.length() > 0) {
                    try {
                        ShareNet.setUserName(new JSONObject(body).optString("name", ""));
                    } catch (Exception e) {
                        respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                        return;
                    }
                }
                JSONObject o = meJson();
                respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                return;
            }
            // 不限方法：页面若以 GET 发出也要能停（前端漏带 body 时会走 GET，
            // 只认 POST 就会返回 404，表现为「停止按钮点了没反应」）
            if ("/api/stop".equals(path)) {
                WeakNet.I.setLimitOn(false, null);
                WeakNet.I.log("config", "停止限速，恢复直连");
                respond(200, JSON_CT, "{\"ok\":true}".getBytes("UTF-8"));
                return;
            }
            if (method.equals("POST") && "/api/vpn".equals(path)) {
                boolean enable = false;
                int mtu = 0;
                try {
                    JSONObject o = new JSONObject(body);
                    enable = o.optBoolean("enable");
                    mtu = o.optInt("mtu", 0);
                } catch (Exception e) {
                    respond(400, JSON_CT, "{\"error\":\"bad request\"}".getBytes("UTF-8"));
                    return;
                }
                android.content.Intent i = new android.content.Intent(ctx, VpnNetService.class);
                boolean rebuilt = false;
                if (enable) {
                    // 实验档（MTU/MSS 的 A/B 用）：必须在起服务之前落档 —— tun 一旦建立，
                    // MTU 就定了，事后再改只对下次生效。
                    //
                    // 为什么走这里而不是 `am start-foreground-service -e mtu 16384`：
                    // VpnNetService 在清单里声明了 android:permission="BIND_VPN_SERVICE"，
                    // adb shell(uid 2000) 去 start 会被系统拒掉：
                    //   Error: Requires permission android.permission.BIND_VPN_SERVICE
                    // 所以真机 A/B 只能借控制接口这条「App 自己发起的」路径。
                    if (mtu != 0 && !VpnNetService.applyMtuTier(mtu)) {
                        respond(400, JSON_CT,
                                ("{\"error\":\"bad mtu\",\"tiers\":[1280,1500,9000,16384]}")
                                        .getBytes("UTF-8"));
                        return;
                    }
                    // VPN 已在运行时只改静态档会「假生效」：tun0 实际还是旧 MTU，
                    // 响应却报新档（真机复测 P1 实锤：16384 → tun0 仍 1500）。
                    // 用既有的 rebuild 重建通道（stop + 700ms 后 ACTION_START），
                    // 新 tun 按新档建立；现有会话会被拆掉——切实验档本来就是
                    // A/B 动作，语义等同「先关再带档开」。
                    if (mtu != 0 && VpnNetService.active) {
                        VpnNetService.rebuild(ctx);
                        rebuilt = true;
                    } else {
                        // ACTION_START：显式启动意图，服务会清除 userStopped，保证停止后能再次接管
                        i.setAction(VpnNetService.ACTION_START);
                        if (android.os.Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i);
                        else ctx.startService(i);
                    }
                } else {
                    // 统一走服务内部的停止入口：stopService 停不掉被系统 bind 的 VpnService
                    VpnNetService.stop(ctx);
                }
                respond(200, JSON_CT,
                        ("{\"ok\":true,\"mtu\":" + VpnNetService.tunMtu()
                                + ",\"mss\":" + VpnNetService.defaultMss()
                                + ",\"rebuilt\":" + rebuilt
                                + ",\"effective_mtu\":" + VpnNetService.effectiveMtu()
                                + ",\"ready\":" + VpnNetService.mtuReady() + "}")
                                .getBytes("UTF-8"));
                return;
            }
            if (method.equals("POST") && "/api/listen".equals(path)) {
                String host = null;
                try {
                    host = new JSONObject(body).optString("host");
                } catch (Exception e) {
                    // ignore
                }
                if (!"127.0.0.1".equals(host) && !"0.0.0.0".equals(host)) {
                    respond(400, JSON_CT, "{\"error\":\"bad host\"}".getBytes("UTF-8"));
                    return;
                }
                try {
                    proxy.reopen(host);
                    Thread t = new Thread(proxy, "proxy");
                    t.setDaemon(true);
                    t.start();
                    JSONObject o = new JSONObject();
                    o.put("ok", true);
                    o.put("host", host);
                    o.put("warn", "0.0.0.0".equals(host)
                            ? "局域网代理已开启：同网段设备可直接把代理指向本机" : "");
                    WeakNet.I.log("config", "代理监听切换为 " + host + ":" + proxy.port()
                            + ("0.0.0.0".equals(host) ? "（局域网代理已开启，同网段可访问）" : ""));
                    respond(200, JSON_CT, o.toString().getBytes("UTF-8"));
                } catch (Exception e) {
                    WeakNet.I.log("error", "切换代理监听失败：" + e.getMessage());
                    respond(500, JSON_CT, "{\"error\":\"internal error\"}".getBytes("UTF-8"));
                }
                return;
            }
            // ---- 平台专属能力：系统代理设置只有桌面端有 ----
            if ("/api/sysproxy".equals(path)) {
                respond(501, JSON_CT,
                        "{\"error\":\"not supported on this platform\"}".getBytes("UTF-8"));
                return;
            }
            respond(404, JSON_CT, "{\"error\":\"not found\"}".getBytes("UTF-8"));
        }

        /**
         * 解析推送目标：对端 id（界面路径）/ "ip:port" / {ip, share}（脚本路径，与 Windows 一致）。
         * 端口越界或写法认不出来返回 null，由调用方回 400 bad peer。
         */
        private ShareNet.Peer resolvePeer(JSONObject d) {
            Object raw = d.opt("peer");
            if (raw instanceof JSONObject) {
                JSONObject o = (JSONObject) raw;
                String ip = o.optString("ip", "").trim();
                int share = o.optInt("share", ShareNet.SHARE_PORT);
                if (ip.length() == 0 || share < 1 || share > 65535) return null;
                ShareNet.Peer p = new ShareNet.Peer();
                p.id = o.optString("id", "");
                p.ip = ip;
                p.name = o.optString("name", ip);
                p.share = share;
                p.pin = o.optString("pin", "").trim();
                return p;
            }
            String s = raw == null ? "" : String.valueOf(raw).trim();
            ShareNet.Peer hit = ShareNet.findPeer(s);
            if (hit != null) return hit;
            int colon = s.lastIndexOf(':');
            if (colon <= 0) return null;
            String ip = s.substring(0, colon).trim();
            int share;
            try {
                share = Integer.parseInt(s.substring(colon + 1).trim());
            } catch (NumberFormatException e) {
                return null;
            }
            if (ip.length() == 0 || share < 1 || share > 65535) return null;
            ShareNet.Peer p = new ShareNet.Peer();
            p.ip = ip;
            p.name = ip;
            p.share = share;
            return p;
        }

        /**
         * key → Profile。内置预设走 Profile.build；用户自定义场景是 "u:<id>"，
         * 取出来后必须再拷贝一份 —— 直接复用保存的实例，应用时的原地改动会串到存档上。
         */
        private Profile buildKeyProfile(String key) {
            if (key == null) return null;
            if (key.startsWith("u:")) {
                MyPresets.Item it = MyPresets.find(key.substring(2));
                return it == null ? null : it.profile.copy();
            }
            if (!isValidPreset(key)) return null;
            return Profile.build(key);
        }

        private boolean isValidPreset(String key) {
            if (key == null) return false;
            for (String k : Profile.KEYS) {
                if (k.equals(key)) return true;
            }
            return false;
        }

        /**
         * 重建 VPN 通道。VpnService 的「哪些 App 走 tun」只在 establish() 时生效，
         * 因此改了接管范围后必须停掉再重建，否则新设置对当前连接无效。
         * 用 ACTION_START 重启：它会清除 userStopped，避免被上一轮的「不复活」逻辑挡住。
         */
        private void rebuildVpn() {
            VpnNetService.stop(ctx);
            new android.os.Handler(ctx.getMainLooper()).postDelayed(new Runnable() {
                public void run() {
                    try {
                        android.content.Intent i =
                                new android.content.Intent(ctx, VpnNetService.class);
                        i.setAction(VpnNetService.ACTION_START);
                        if (android.os.Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i);
                        else ctx.startService(i);
                    } catch (Exception e) {
                        WeakNet.I.log("error", "重建 VPN 失败：" + e.getMessage());
                    }
                }
            }, 700);      // 等上一个 tun 完全释放再建，避免端口/路由冲突
        }

        // 注：这是 CtrlServer 的内部类，Java 8 不允许内部类有 static 方法，故用实例方法
        private String joinPkgs(java.util.Collection<String> pkgs) {
            StringBuilder sb = new StringBuilder();
            int n = 0;
            for (String p : pkgs) {
                if (n > 0) sb.append(", ");
                if (n >= 4) { sb.append("…"); break; }
                sb.append(p);
                n++;
            }
            return sb.toString();
        }

        /**
         * 飘窗的 show()/hide() 都是 post 到主线程执行的，调用后不能立刻读到结果。
         * 这里等它真的挂上/摘掉再应答，否则页面会显示一个还没发生的旧状态。
         */
        private boolean waitShown(boolean want) {
            for (int i = 0; i < 20; i++) {
                if (FloatWindow.isShown() == want) return true;
                try {
                    Thread.sleep(50);
                } catch (InterruptedException e) {
                    return FloatWindow.isShown() == want;
                }
            }
            return FloatWindow.isShown() == want;
        }

        private JSONObject statusJson() throws Exception {
            try {
                return statusJsonInner();
            } catch (Throwable t) {
                // 曾经这里抛异常会被 run() 的 catch(Exception) 吞掉，客户端看到的是
                // 「连接被关闭、0 字节」，排查无从下手。现在至少把根因落到日志和响应里。
                try {
                    android.util.Log.e("WeakNet", "statusJson error", t);
                    WeakNet.I.log("error", "statusJson 异常：" + t);
                } catch (Exception ignore) {
                }
                JSONObject o = new JSONObject();
                // 详情已写入上面的日志，响应里不再回显（错误信息可能含内部路径/主机）
                o.put("error", "internal error");
                return o;
            }
        }

        private JSONObject statusJsonInner() throws Exception {
            synchronized (WeakNet.I) { return statusJsonLocked(); }
        }

        private JSONObject statusJsonLocked() throws Exception {
            android.content.pm.PackageInfo pi = ctx.getPackageManager()
                    .getPackageInfo(ctx.getPackageName(), 0);
            Map<String, Object> snapshot = StatusSnapshot.collect(pi.versionName, pi.versionCode, null);
            JSONObject o = new JSONObject(snapshot);
            o.put("me", meJson());
            o.put("spec_hash", SpecGen.SPEC_HASH);
            o.put("profile", WeakNet.I.profile.toJson());
            // 最后一次生效的弱网场景：停止限速后 profile 回直连，
            // 报告据此还原「测过什么」（与 Windows 端 /api/status 同构）
            o.put("last_profile", WeakNet.I.lastProfile == null ? null
                    : WeakNet.I.lastProfile.toJson());
            o.put("preset_key", WeakNet.I.presetKey);
            o.put("limit_on", WeakNet.I.limitOn);
            o.put("gate_open", WeakNet.I.gateOpen);
            JSONArray clArr = new JSONArray();
            for (WeakNet.ClosedLoopRecord r : WeakNet.I.closedLoopEventsSnapshot()) {
                JSONObject ro = new JSONObject();
                ro.put("t", r.t);
                ro.put("session_id", r.sessionId > 0 ? (Object) Long.valueOf(r.sessionId)
                        : (Object) JSONObject.NULL);
                ro.put("metric", r.metric); ro.put("op", r.op);
                ro.put("threshold", r.threshold); ro.put("value", r.value);
                ro.put("action", r.action); ro.put("samples", r.samples);
                clArr.put(ro);
            }
            o.put("closed_loop_events", clArr);
            JSONObject listen = new JSONObject();
            listen.put("host", proxy.host());
            listen.put("port", proxy.port());
            listen.put("lan", !ProxyServer.loopback(proxy.host()));
            o.put("listen", listen);
            o.put("lan_ip", WeakNet.I.lanIp());
            o.put("vpn_active", VpnNetService.active);
            // 通知是否真能在通知栏显示：isForeground 只代表前台服务身份，权限被拒时通知会被系统抑制
            o.put("notify_enabled", NetService.notificationsEnabled(ctx));
            // MTU 三件套（复测 §3.6 就绪语义）：requested=静态档；effective=tun 实际
            // 生效档（establish 时落档，stop 清 0）；两者相等且 tun 存在才 ready——
            // rebuild 是异步的，采集脚本必须轮询到 ready 才能开测，否则产出
            // 「标签正确、前提错误」的脏样本。
            o.put("mtu", VpnNetService.tunMtu());
            o.put("mss", VpnNetService.defaultMss());
            o.put("effective_mtu", VpnNetService.effectiveMtu());
            o.put("mtu_ready", VpnNetService.mtuReady());
            // 接管范围（与 Windows 端同构；网页控制台已下线，两端各自原生界面 + 同一套 HTTP API）
            JSONObject sc = new JSONObject();
            sc.put("mode", WeakNet.I.scopeMode);
            sc.put("supported", true);
            // 实际生效范围：白名单里的 App 可能已被卸载，addAllowedApplication 会失败。
            // 只回显用户选的名单而不回显生效数，界面就无法区分「3 个都在测」和
            // 「3 个里只有 1 个真的进了 tun」。
            sc.put("effective_note", VpnNetService.scopeNote());
            JSONArray sl = new JSONArray();
            for (String p : new java.util.ArrayList<String>(WeakNet.I.scopePkgs)) sl.put(p);
            sc.put("list", sl);
            o.put("scope", sc);
            // 悬浮窗（仅 Android 有）：桌面端没有这个字段，页面据此隐藏设置卡片
            JSONObject fw = new JSONObject();
            fw.put("supported", true);
            fw.put("shown", FloatWindow.isShown());
            fw.put("can_overlay", FloatWindow.canOverlay(ctx));
            o.put("float", fw);
            return o;
        }

        /** 本机身份：/api/me 与 /api/status.me 共用一份，避免两处各写一套字段。 */
        private JSONObject meJson() throws Exception {
            JSONObject o = new JSONObject();
            JSONObject st = ShareNet.statusJson();
            o.put("name", ShareNet.getUserName());
            o.put("id", ShareNet.getSelfId());
            o.put("platform", "android");
            o.put("share", st.optInt("share_port", 0));
            o.put("discover", st.optBoolean("discover", false));
            o.put("lan_ip", st.optString("lan_ip", ""));
            o.put("share_ver", ShareNet.SHARE_VER);
            o.put("pin_len", ShareNet.PIN_LEN);
            o.put("allow_legacy", ShareNet.isAllowLegacy());
            return o;
        }

        private void respond(int code, String ct, byte[] data) throws IOException {
            String reason;
            switch (code) {
                case 200: reason = "OK"; break;
                case 400: reason = "Bad Request"; break;
                case 403: reason = "Forbidden"; break;
                case 404: reason = "Not Found"; break;
                case 405: reason = "Method Not Allowed"; break;
                case 408: reason = "Request Timeout"; break;
                case 409: reason = "Conflict"; break;
                case 413: reason = "Payload Too Large"; break;
                case 431: reason = "Request Header Fields Too Large"; break;
                case 500: reason = "Internal Server Error"; break;
                case 501: reason = "Not Implemented"; break;
                case 503: reason = "Service Unavailable"; break;
                default: reason = "Bad Request"; break;
            }
            StringBuilder h = new StringBuilder();
            h.append("HTTP/1.1 ").append(code).append(" ").append(reason).append("\r\n");
            h.append("Content-Type: ").append(ct).append("\r\n");
            h.append("Content-Length: ").append(data.length).append("\r\n");
            h.append("Connection: close\r\n\r\n");
            OutputStream out = sock.getOutputStream();
            out.write(h.toString().getBytes("ISO-8859-1"));
            out.write(data);
            out.flush();
        }
    }

}
