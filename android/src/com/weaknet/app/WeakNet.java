package com.weaknet.app;

import java.io.Closeable;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Comparator;
import java.util.Date;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/** 全局状态：当前参数、统计、事件、在途连接、周期断网调度 */
public class WeakNet {
    public static final WeakNet I = new WeakNet();

    public volatile Profile profile = new Profile();
    public volatile String presetKey = "direct";
    // 限速总开关：App 启动后默认关闭 —— 只是待命，不施加任何弱网参数，
    // 用户必须显式开启（控制台点「开启限速」或选一个场景）才生效
    public volatile boolean limitOn = false;
    public volatile Profile lastProfile = null;    // 最后一次生效的场景（再次开启时复原）
    // 停止态选中的草稿：没开启限速时选场景只记这里，点「开始」时按它生效。
    // 旧实现只记 presetKey，custom 没有预设可查，开启时会回落到 lastProfile
    // 或全零直连，用户刚选好的参数被静默丢掉。
    public volatile Profile pendingProfile = null;
    public volatile String pendingKey = "";
    public volatile boolean gateOpen = true;

    // ---- 暂停 ----
    //
    // 暂停 ≠ 关闭限速：关闭是把流量放回直连、场景仍留着；
    // 暂停是「这段先按住别动」，恢复后要接着刚才的位置继续 ——
    // 组合播到第 3 段暂停，恢复应该还是第 3 段，而不是从头再播一遍。
    // 所以暂停时要记住当时播到哪、还剩多久。
    /** 界面读取用的镜像；权威状态在 pauseState（纯 JDK 类，测试共用同一份逻辑） */
    public volatile boolean paused = false;
    private final PauseState pauseState = new PauseState();

    private void syncPaused() {
        paused = pauseState.paused();
    }

    public final AtomicInteger connTotal = new AtomicInteger();
    public final AtomicInteger connActive = new AtomicInteger();
    public final AtomicLong bytesUp = new AtomicLong();
    public final AtomicLong bytesDown = new AtomicLong();
    /** UDP 延迟队列满导致丢弃的包数：供事件日志观察，不参与 /api 契约 */
    public final AtomicLong udpDropped = new AtomicLong();
    /** 超出 MTU 收缓冲被整包丢弃的 UDP 报文数（旧实现是静默截断后照常写回） */
    public final AtomicLong udpTruncated = new AtomicLong();
    // 下行字节采样 {单调毫秒, 累计字节}：闭环吞吐指标取窗口内首尾差折算 kbps
    public final java.util.concurrent.ConcurrentLinkedDeque<long[]> bytesSamples =
            new java.util.concurrent.ConcurrentLinkedDeque<long[]>();

    public final List<String[]> events = Collections.synchronizedList(new ArrayList<String[]>());
    /** 闭环触发结构化记录（纯 Java 值对象，不引 org.json，CtrlServer 负责转 JSON）。 */
    public static final class ClosedLoopRecord {
        public final String t;
        public final long sessionId;      // 0 表示未开启测试会话
        public final String metric, op, action;
        public final double threshold, value;
        public final int samples;

        ClosedLoopRecord(String t, long sessionId, String metric, String op,
                         double threshold, double value, String action, int samples) {
            this.t = t; this.sessionId = sessionId; this.metric = metric; this.op = op;
            this.threshold = threshold; this.value = value; this.action = action; this.samples = samples;
        }
    }

    public final List<ClosedLoopRecord> closedLoopEvents =
            Collections.synchronizedList(new ArrayList<ClosedLoopRecord>());

    public List<ClosedLoopRecord> closedLoopEventsSnapshot() {
        synchronized (closedLoopEvents) {
            return new ArrayList<ClosedLoopRecord>(closedLoopEvents);
        }
    }
    public final Set<Object> active = Collections.synchronizedSet(new HashSet<Object>());

    public long startedAt = System.currentTimeMillis();
    public final long startedMono = MonoClock.millis();

    // ---- 本次测试会话（报告口径）----
    //
    // connTotal / bytesUp / bytesDown 是引擎生命周期累计值：报告直接用它们，
    // 会把「开始测试之前的历史流量」算成本次样本 —— 只要跑过一条连接，之后
    // 开着场景一条新流量都没有，报告也会判「有效」。所以每次从「未开启」变为
    // 「开启」时打一份基线，报告只读增量；同一次测试内切场景不重置。
    public volatile int testSeq = 0;          // 会话号，0 = 还没开始过测试
    public volatile long testStartedAt = 0L;   // 会话开始的墙上时间（毫秒）
    private final TransferMetrics transfer = new TransferMetrics(bytesUp, bytesDown, bytesSamples);
    private final SessionTracker session = new SessionTracker();

    public void recordBytes(boolean up, long n, String stage) { transfer.record(up, n, stage); }
    public void recordWritten(boolean up, long n) { transfer.written(up, n); }
    public Map<String, Map<String, Long>> metricsSnapshot() { return transfer.capture().stages; }
    TransferMetrics.Snapshot transferSnapshot() { return transfer.capture(); }

    private void recordScene() { session.scene(profile, presetKey); }
    private void endSession() {
        session.end(connTotal.get(), connActive.get(), transfer.capture(), faultSnapshot());
    }
    private Map<String, Integer> faultSnapshot() {
        synchronized (faultCum) { return new LinkedHashMap<String, Integer>(faultCum); }
    }

    /** 五类故障的累计计数：事件环形缓冲只有 300 条，长测时早期故障会被挤掉 */
    public final Map<String, Integer> faultCum = new HashMap<String, Integer>();
    public static final String[] FAULT_TYPES =
            {"disconnect", "dns", "timeout", "reject", "flap"};

    // 闭环触发的实测样本：{单调毫秒, 耗时毫秒} 与丢包命中时刻。
    // 记在引擎而不是某条连接上：组合播放横跨多条连接，按连接统计会每段都归零。
    public final java.util.concurrent.ConcurrentLinkedDeque<long[]> rttSamples =
            new java.util.concurrent.ConcurrentLinkedDeque<long[]>();
    public final java.util.concurrent.ConcurrentLinkedDeque<Long> lossHits =
            new java.util.concurrent.ConcurrentLinkedDeque<Long>();
    // 下行字节采样 {单调毫秒, 累计字节}：闭环吞吐指标取窗口内首尾差折算 kbps
    volatile long comboTriggerLastMs = 0;   // 上次触发的单调毫秒（包内可见供单测复位）
    volatile boolean comboTriggerArmed = true;
    // 显式区分「从未触发」与「刚触发、冷却中」：不能用 lastMs==0 当哨兵，
    // 因为 System.nanoTime() 起点在刚开机的设备 / CI 临时 VM 上可能 < 冷却秒数，
    // 那样 now - 0 < cooldown 会把首次触发误判成冷却期内而吞掉。
    volatile boolean comboTriggerFired = false;

    /** RTT 样本：含注入延迟的实测往返耗时（上行数据进入弱网 → 下行响应写给客户端） */
    public void recordRtt(long ms) {
        if (ms < 0) ms = 0;
        rttSamples.addLast(new long[]{MonoClock.millis(), ms});
        while (rttSamples.size() > 300) rttSamples.pollFirst();
    }

    /** 注入丢包命中一次（每条连接每个方向都调这里） */
    public void recordLossHit() {
        lossHits.addLast(Long.valueOf(MonoClock.millis()));
        while (lossHits.size() > 300) lossHits.pollFirst();
    }

    /** 整机共享的上/下行令牌桶（手机只有一条无线链路，所有连接共享带宽） */
    public volatile Pipe.Bucket upBucket = new Pipe.Bucket(0);
    public volatile Pipe.Bucket downBucket = new Pipe.Bucket(0);

    /** 切换场景时回调（VPN 模式用它让已有连接立即按新参数重建） */
    public static volatile Runnable onProfileChange = null;

    /**
     * 界面即时刷新回调（飘窗、场景面板等），回调统一在主线程执行。
     *
     * 与 {@link #onProfileChange} 的区别：那是单槽、给引擎用的（切换后重建已有连接）；
     * 这里可以多注册、只负责重画界面，且允许界面自己判断要不要重画。
     */
    private final java.util.List<Runnable> uiWatchers = new java.util.ArrayList<Runnable>();
    /**
     * 主线程 Handler：界面刷新必须回到主线程做。
     *
     * 惰性创建，别写成字段初始化 —— android.os.Looper.getMainLooper() 在
     * 单元测试（JVM、无 Android 运行时）里会抛 RuntimeException: Stub!，
     * 而 WeakNet.I 是静态单例，静态初始化就崩会把整个类判死，
     * 连不碰 Android 的纯逻辑单测也一起跑不了。
     */
    private volatile android.os.Handler uiHandler;

    private android.os.Handler uiHandler() {
        android.os.Handler h = uiHandler;
        if (h == null) {
            synchronized (this) {
                h = uiHandler;
                if (h == null) {
                    h = new android.os.Handler(android.os.Looper.getMainLooper());
                    uiHandler = h;
                }
            }
        }
        return h;
    }

    /** 注册界面刷新回调；重复注册同一个对象不会生效两次 */
    public void addUiWatcher(Runnable r) {
        if (r == null) return;
        synchronized (uiWatchers) {
            if (!uiWatchers.contains(r)) uiWatchers.add(r);
        }
    }

    public void removeUiWatcher(Runnable r) {
        if (r == null) return;
        synchronized (uiWatchers) {
            uiWatchers.remove(r);
        }
    }

    /**
     * 参数 / 开关 / 断网状态一变，立刻让界面重画一次。
     *
     * 界面本来每 500ms 轮询，可「点一下场景」这种操作用户眼睛就盯着飘窗，
     * 慢半拍会让人以为没切成功，所以这里再推一次即时刷新。
     */
    public void fireUiChange() {
        android.os.Handler h;
        try {
            h = uiHandler();
        } catch (Throwable t) {
            // 没有 Android 运行时（单元测试 / 早期启动）：没人等界面刷新，直接跳过
            return;
        }
        h.post(new Runnable() {
            public void run() {
                synchronized (uiWatchers) {
                    for (int i = 0; i < uiWatchers.size(); i++) {
                        try {
                            uiWatchers.get(i).run();
                        } catch (Exception e) {
                            // 一个界面重画出错，不能拖垮其他回调
                        }
                    }
                }
            }
        });
    }

    /** 参数代数：每次切换场景 +1，用于打断黑洞等长时间挂起 */
    public volatile int profileGen = 0;

    /** 接管范围：all=全部 App / only=仅下列 / exclude=排除下列（存包名） */
    public volatile String scopeMode = "all";
    public final java.util.List<String> scopePkgs =
            java.util.Collections.synchronizedList(new java.util.ArrayList<String>());

    /** 更新接管范围。返回规范化后的 mode。非法值回落为 all。 */
    public synchronized String setScope(String mode, java.util.Collection<String> pkgs) {
        if (!"only".equals(mode) && !"exclude".equals(mode)) mode = "all";
        scopeMode = mode;
        scopePkgs.clear();
        if (pkgs != null) {
            for (String p : pkgs) {
                if (p == null) continue;
                p = p.trim();
                if (p.length() > 0 && !scopePkgs.contains(p)) scopePkgs.add(p);
            }
        }
        return scopeMode;
    }

    private Thread flapThread;

    public void log(String type, String msg) {
        String t = new SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(new Date());
        synchronized (events) {
            events.add(new String[]{t, type, msg, session.open ? String.valueOf(testSeq) : "0"});
            while (events.size() > 300) events.remove(0);
        }
        // 故障类在落事件时就累计：报告阶段不能再从 300 条环形缓冲重算，
        // 长测时早期故障会被后来的连接/错误事件挤出，导致漏报。
        for (String f : FAULT_TYPES) {
            if (f.equals(type)) {
                synchronized (faultCum) {
                    Integer v = faultCum.get(type);
                    faultCum.put(type, v == null ? 1 : v.intValue() + 1);
                }
                break;
            }
        }
        // 同时输出到 logcat：事件日志在 App 里能看，但排查「连接建上了数据却没过去」
        // 这类问题时，adb logcat 是唯一能实时观察的窗口
        try {
            android.util.Log.d("WeakNet", type + " | " + msg);
        } catch (Exception e) {
            // ignore
        }
    }

    /** 开始一次测试会话：给累计计数打基线。调用方保证只在「关 → 开」时调。 */
    public synchronized void beginSession() {
        testSeq++;
        testStartedAt = System.currentTimeMillis();
        session.begin(testSeq, testStartedAt, connTotal.get(), transfer.capture(), faultSnapshot());
        log("config", "测试会话 #" + testSeq + " 开始（报告只统计本次增量）");
        recordScene();
    }

    public synchronized Map<String, Object> sessionMap() {
        return sessionMap(transfer.capture());
    }
    synchronized Map<String, Object> sessionMap(TransferMetrics.Snapshot writes) {
        return session.snapshot(connTotal.get(), connActive.get(), writes, faultSnapshot());
    }
    static Map<String, Object> deepCopyMap(Map<String, Object> source) {
        return SessionTracker.deepCopyMap(source);
    }

    public synchronized void setProfile(Profile p, String key) {
        // 暂停的前提是「参数已撤到直连」。一旦有新参数要落地（切场景 / 选组合 /
        // /api/profile 改参数），这个前提就破了：若还留着 paused=true，界面会继续
        // 显示「已暂停」而流量其实已被限速 —— 状态与事实相反。这里统一结束暂停态。
        // 注意 pause() 是先 setProfile 再置 paused=true，resume() 是先置 false 再
        // setProfile，两条路径都不会被这行误伤。
        if (pauseState.paused()) {
            pauseState.clear();
            syncPaused();
        }
        profile = p;
        presetKey = key;
        gateOpen = true;
        // 这里刻意不动 limitOn：限速与否只由总开关（setLimitOn）决定。
        // 早期版本在这里按「场景有没有限制」推断开关，结果是点一下场景按钮就等于
        // 静默开始了弱网测试——用户要的是「选好场景，点开始才生效」。
        if (p.hasLimits()) lastProfile = p.copy();   // 记住最后一次生效的场景，供「再次开启」复原
        recordScene();
        profileGen++;                       // 唤醒/打断黑洞等长时间挂起
        // 原地更新速率：已在途连接持有的正是这两个桶，切换/停止后立刻生效
        upBucket.setKbps(p.upKbps);
        downBucket.setKbps(p.downKbps);
        Runnable hook = onProfileChange;
        if (hook != null) {
            try {
                hook.run();
            } catch (Exception e) {
                // ignore
            }
        }
        fireUiChange();                 // 参数已落地，界面立刻跟上（不等 500ms 轮询）
        if (flapThread != null) {
            flapThread.interrupt();
            flapThread = null;
        }
        if (p.flapSec > 0) {
            flapThread = new Thread(new Runnable() {
                public void run() {
                    try {
                        while (true) {
                            Thread.sleep(WeakNet.I.profile.flapSec * 1000L);
                            if (WeakNet.I.profile.flapSec <= 0) return;
                            gateOpen = false;
                            log("flap", "网络切换：全部连接中断 " + profile.flapBlackoutSec + "s");
                            fireUiChange();        // 飘窗上的「· 断网中」立刻出现
                            abortAll();
                            Thread.sleep(profile.flapBlackoutSec * 1000L);
                            gateOpen = true;
                            fireUiChange();        // 恢复也立刻刷掉「· 断网中」
                            log("flap", "网络恢复");
                        }
                    } catch (InterruptedException e) {
                        gateOpen = true;
                    }
                }
            }, "flap");
            flapThread.setDaemon(true);
            flapThread.start();
        }
    }

    /**
     * 只「选中」一支场景，不启动弱网。
     *
     * 没在点总开关之前，引擎参数保持原样（否则选一下场景流量就被限住了，等于偷偷
     * 开始了测试）：这里只记下 presetKey，等用户点「▶ 开始弱网测试」时由
     * applyLimitOn() 按这个 key 复原出场景再施加。已经在测试中时，切场景照旧立即生效。
     *
     * 这里会掐掉正在播放的组合：点内置/自定义场景＝「我不要按序列走了，就用这支」，
     * 留着组合线程继续跑会反过来把刚点的场景又覆盖掉。
     */
    public synchronized void selectScene(Profile p, String key) {
        stopComboLocked();
        presetKey = key;
        // 这里刻意不写 lastProfile：本方法在「仅选中、未开启」时也走，参数并未
        // 落地。lastProfile 只由 setProfile() 在 hasLimits 时更新（真正生效过的
        // 那份），否则报告会把只点过、没测过的场景谎报成「测过」。
        if (pauseState.paused()) {
            // 暂停中换场景：仍保持暂停，参数不落地（暂停期间流量就该是直连），
            // 只把「恢复时该施加哪一支」换掉。若在这里 setProfile，等于用户以为
            // 还暂停着、流量却被悄悄限速 —— 比标签过期更糟。
            pauseState.whilePaused(p != null ? p.copy() : new Profile());
            syncPaused();
            fireUiChange();
            return;
        }
        if (!limitOn) {
            // 没开启时参数不会落地，但要把「选中了哪一支」的完整参数留成草稿：
            // 只记 key 的话，custom 在开启时会回落到 lastProfile / 全零。
            pendingProfile = p;
            pendingKey = key;
            DraftStore.save(key, p);
            fireUiChange();
            return;
        }
        if (limitOn && (p == null || !p.hasLimits())) {
            // 手动切到「直连」= 退出弱网测试：先冻结原会话，后续直连流量
            // 不再计入已结束的测试（复审 07）。
            endSession();
        }
        setProfile(p, key);             // 里面也会 fire 一次
        // 开关只跟「参数是否真的会动流量」走：运行中点「直连」这一档时
        // setProfile 已把参数清成全零，再置 true 就是「界面/API 显示弱网已开启、
        // 实际一个限制都没施加」，导出报告还会把直连流量当成弱网结果。
        // 显式「开启」按钮的意图由 setLimitOn 负责，这里不越权。
        limitOn = p != null && p.hasLimits();
    }

    /**
     * 限速总开关。关闭不是丢掉用户选的场景：presetKey 保留，下次开启直接复原，
     * 免得每次开关都要重选一遍。
     *
     * @param restore 开启时要应用的场景（由调用方按 presetKey 解析好；为 null 则用直连）
     */
    public synchronized void setLimitOn(boolean on, Profile restore) {
        boolean wasOn = limitOn;
        if (!on) endSession();
        // 总开关一动，暂停就失去意义：暂停快照必须清掉。
        // 否则「暂停 → 停止 → 再开始」会带着 paused=true 起来，界面显示「已暂停」、
        // 按钮显示暂停态，而实际参数已经施加、流量正在被限速 —— 状态与事实相反。
        pauseState.clear();
        syncPaused();
        if (on) {
            setProfile(restore != null ? restore : new Profile(), presetKey);
        } else {
            // 关闭前把「运行中调过的参数」记成草稿：否则再开启会按预设重建，
            // 用户刚调好的值被静默覆盖（选 4G → 把延迟调到 800 → 停一下再开，
            // 回到预设的 60ms，前后两次测的不是同一套参数）。停止态调参已由
            // selectScene 存草稿，这里补上「运行中调参」那一半。组合 key 不存：
            // 下一段由播放器重新给参数，草稿反而会盖掉它。
            if (presetKey != null && !presetKey.startsWith(MyCombos.KEY_PREFIX)
                    && profile.hasLimits()) {
                pendingProfile = profile;
                pendingKey = presetKey;
                DraftStore.save(presetKey, profile);
            }
            stopComboLocked();        // 停止测试当然也不该留着组合继续按序列改参数
            setProfile(new Profile(), presetKey);
        }
        limitOn = on;      // 开关只认这里：自定义场景哪怕全零，用户点开了就算「已开启」
        if (on) {
            // 草稿已落地：清掉，避免「测试中改参数 → 停止 → 再开启」拿旧草稿
            // 覆盖刚调好的值。
            pendingProfile = null;
            pendingKey = "";
            DraftStore.clear();
        }
        if (on && !wasOn) {
            // 只有真正的「关 → 开」才开新会话；测试中切场景 / 重复下发 enable
            // 都不能重置基线，否则报告只统计最后一次切换之后的流量。
            beginSession();
        }
        fireUiChange();    // setProfile 那次 fire 时开关还是旧值，这里按最终状态再推一次
    }

    /**
     * 「开启限速」时按 presetKey 解析要落地的参数（复测报告 4.1 修复）。
     *
     * 旧逻辑对 custom 恒取当前 profile：而「关闭」会把当前 profile 清成直连，
     * 于是 关→开 后 limitOn=true 但参数全零 —— 界面显示已开启、实际不限速
     * （真机 /api/run 三步复现：4000 → 关 → 再开 down=0）。现在的语义：
     *
     *   - presetKey 是内置 / u: 场景：由调用方解析传入（custom 恒传 null）；
     *   - custom 且当前 profile 还带参数（用户刚设的）→ 原样保留；
     *   - custom 但当前 profile 已被「关闭」清空（或本来就是全零）→ 回落
     *     lastProfile：它是「关闭前最后一份**生效过**的参数」——setProfile
     *     只在 hasLimits 时更新它，所以不会被关闭时的直连覆盖；
     *   - 都没有 → 直连。
     *
     * 与 Windows 端 set_limit 对 custom 的「last_profile 回落」同构。
     * 代价（有意为之）：custom 全零 + 存在 lastProfile 时会被上次场景覆盖 ——
     * 「全零自定义」想要的效果用「直连」场景就能达成，而假开启是更危险的错。
     */
    public synchronized Profile resolveEnableRestore(Profile presetResolved) {
        // 停止态选过的草稿优先：那是用户「开启前最后一次选择」，比上一次测试
        // 留下的 lastProfile 更贴近意图。key 相同才认，避免错配到别的场景。
        Profile draft = pendingProfile;
        if (draft != null && pendingKey != null && pendingKey.equals(presetKey)) {
            return draft;
        }
        return resolveEnable(presetResolved, presetKey, profile, lastProfile);
    }

    /** 纯解析逻辑：{@link #resolveEnableRestore} 的本体，_jw 纯 JVM 单测直接构造四元组 */
    static Profile resolveEnable(Profile presetResolved, String presetKey,
                                 Profile live, Profile lastProfile) {
        Profile restore = presetResolved;
        if (restore == null && "custom".equals(presetKey) && live != null && live.hasLimits()) {
            restore = live;            // 用户刚设/仍在生效的自定义参数
        }
        if (restore == null && lastProfile != null) restore = lastProfile;
        return restore != null ? restore : new Profile();
    }

    /**
     * 「应用一份参数」（POST /api/profile）之后的限速开关值，纯函数。
     *
     * Windows 端 set_profile 里就是 {@code limit_on = has_limits(prof)}：应用即生效。
     * Android 的 {@link #setProfile} 刻意不动开关（它同时被 selectScene 调用，
     * 选场景必须保持「选中不生效」），所以这条语义只能由 API handler 显式补齐 ——
     * 收敛到这一个函数，避免 handler 里各写一份判断、再和 Windows 漂移。
     */
    public static boolean limitOnForApply(Profile p) {
        return p != null && p.hasLimits();
    }

    // ------------------------------------------------------------------ 暂停 / 恢复
    //
    // 暂停与「关闭限速」的区别：关闭是结束这次测试、场景只留着备查；
    // 暂停是「先按住」，恢复后要接着刚才的位置继续 —— 组合播到第 3 段暂停，
    // 恢复时应该还是第 3 段且那段的剩余时长接着走，而不是从头再播一遍。
    //
    // 暂停期间流量要真的放回直连（这是「暂停」的意义：让它缓一会儿），
    // 所以参数会被撤掉；恢复时再按记住的位置施加回去。

    /**
     * 暂停当前测试。返回 true = 确实暂停了。
     *
     * 没在测试（limitOn=false）时按暂停没有意义：这时本来就没在限速，
     * 直接返回 false，让界面把按钮显示成「未生效」而不是「已暂停」。
     */
    public synchronized boolean pause() {
        if (pauseState.paused()) return false;
        if (!limitOn) return false;
        // 先把现场算出来，但推迟到 setProfile 之后再交给 pauseState：
        // setProfile 见到暂停态会清现场，提前 enter 会被它误清（原有顺序语义）。
        String cid = comboId;
        int step = comboStep;
        long remain = (cid != null && comboDeadline > 0)
                ? Math.max(0L, comboDeadline - MonoClock.millis()) : 0L;
        Profile snap = profile.copy();
        stopComboLocked();               // 组合线程先停，别让它在暂停期间继续改参数
        setProfile(new Profile(), presetKey);   // 参数撤掉 → 流量回到直连
        pauseState.enter(cid, step, remain, snap);
        syncPaused();
        log("config", "已暂停当前测试（恢复后接着刚才的位置继续）");
        fireUiChange();
        return true;
    }

    /**
     * 恢复被暂停的测试。返回 true = 确实恢复了。
     *
     * 恢复时按暂停前记住的位置接着走：组合回到当时那一段，剩余时长接着倒；
     * 单支场景则把暂停前的参数原样施加回去。
     */
    public synchronized boolean resume() {
        PauseState.Stored saved = pauseState.take();
        syncPaused();
        if (saved == null) return false;
        String cid = saved.comboId;
        Profile snap = saved.snapshot instanceof Profile ? (Profile) saved.snapshot : null;
        limitOn = true;
        if (cid != null) {
            MyCombos.Item c = MyCombos.find(cid);
            if (c != null) {
                // remain 语义是「本段还剩多久」：恰好停在段尾（remain=0）时该段
                // 已经走完，直接跳到下一段；否则会重等一整段（remainWait(0,full)
                // 按「没有暂停现场」处理，返回 full）。步进越界时 for 循环自然结束。
                int step = saved.remain <= 0 ? saved.step + 1 : saved.step;
                long remain = saved.remain <= 0 ? 0L : saved.remain;
                startComboLocked(c, step, remain);   // 接着当时那一段继续
                fireUiChange();
                return true;
            }
            // 组合已被删掉：退回单支场景恢复，至少别让用户卡在「暂停中」
            log("config", "暂停的组合已被删除，按单支场景恢复");
        }
        setProfile(snap != null ? snap : new Profile(), presetKey);
        limitOn = true;
        fireUiChange();
        return true;
    }

    /** 暂停 / 恢复的切换入口：飘窗上的按钮走这里 */
    public synchronized boolean togglePause() {
        return pauseState.paused() ? resume() : pause();
    }

    /** 暂停时正在生效的那支场景名（暂停期间参数已撤掉，profile 里只剩直连） */
    public String pausedSceneName() {
        PauseState.Stored s = pauseState.peek();
        if (s == null || !(s.snapshot instanceof Profile)) return null;
        Profile p = (Profile) s.snapshot;
        return (p != null && p.name != null) ? p.name : null;
    }

    /**
     * 暂停期间的播放进度文案（如「组合名 2/5」）。
     *
     * 暂停时组合线程已经停了，comboProgress() 会返回空 —— 但用户恰恰需要在这时
     * 知道自己按住的是哪一支的第几段，所以这里用暂停时记下的信息还原。
     */
    public String pausedProgress() {
        PauseState.Stored s = pauseState.peek();
        String cid = s == null ? null : s.comboId;
        if (cid == null) return null;
        MyCombos.Item c = MyCombos.find(cid);
        String nm = c != null ? c.name : "组合";
        int step = s.step;
        int total = 0;
        try {
            if (c != null && c.steps != null) total = c.steps.size();
        } catch (Exception e) {
            total = 0;
        }
        if (total <= 0) return nm;
        int cur = step + 1;
        if (cur < 1) cur = 1;
        if (cur > total) cur = total;
        return nm + " " + cur + "/" + total;
    }

    // ------------------------------------------------------------- 弱网组合播放
    //
    // 一支组合 = 几支场景 + 每段时长，选中后按顺序自动推进（第一段 → 到点切第二段 → …）。
    // 用一个独立线程走 --steps-- 线性推进，而不是挂在计费式定时器上：
    // 段与段之间就是单纯的等待，开线程读起来最直观，也方便随时被掐掉。

    private Thread comboThread;
    /** 正在播放的组合 id；只是「选中」并不算，真正开始了才非空 */
    public volatile String comboId = null;
    /** 播放中的组合名：飘窗标题每 500ms 都要显示它，缓存下来免得成了定时读存储 */
    public volatile String comboName = null;
    public volatile int comboStep = -1;        // 当前第几段（0 起），-1 = 还没进入第一段
    public volatile int comboTotal = 0;        // 这一支总共几段（供界面显示 2/5）
    public volatile long comboDeadline = 0;    // 本段到点的时刻（界面倒计时用），0 = 无

    public static String comboKey(String cid) {
        return MyCombos.KEY_PREFIX + cid;
    }

    /**
     * 选中一支组合：弱网已在测试中就从第一段开始播；没开启只记下来。
     *
     * 与 {@link #selectScene} 同一条规矩 —— 没点过「开始」之前绝不替用户把流量限住，
     * 否则点一下组合就等于偷偷开始了测试。
     *
     * @return true = 已开始播放
     */
    public synchronized boolean selectCombo(MyCombos.Item c) {
        if (c == null || c.steps == null || c.steps.isEmpty()) return false;
        stopComboLocked();
        presetKey = comboKey(c.id);
        if (pauseState.paused()) {
            // 暂停中换组合：仍保持暂停，参数不落地；只记住「恢复时从第 1 段开始播」。
            // 与 selectScene 的暂停分支同构，避免用户以为还暂停着、实际已经开始限速。
            pauseState.whilePaused(c.id, 0, 0L);
            syncPaused();
            fireUiChange();
            return false;
        }
        if (!limitOn) {
            fireUiChange();          // 「当前选中的是这支」要立刻反映到飘窗标题
            return false;
        }
        startComboLocked(c.copy());  // 播放必须用快照：存档随时可能被删改
        return true;
    }

    /** 停止播放：换场景、关限速、删组合都会走到这里 */
    public synchronized void stopCombo() {
        stopComboLocked();
    }

    /**
     * presetKey 指向一支组合时用它启动播放。
     *
     * 给「点开始弱网测试」「API /api/run enable」这类恢复链路用：它们按 presetKey
     * 复原场景，而组合不是一支静态场景，得专门把序列拉起来。
     *
     * @return true = 已按组合处理（调用方不必再挑静态 profile）
     */
    public synchronized boolean resumeIfCombo() {
        String k = presetKey;
        if (k == null || !k.startsWith(MyCombos.KEY_PREFIX)) return false;
        MyCombos.Item c = MyCombos.find(k.substring(MyCombos.KEY_PREFIX.length()));
        if (c == null) {
            presetKey = "direct";    // 组合已被删除：别留一个解析不出来的 key
            // 调用方（/api/run enable 会先 setLimitOn(true, restore)）可能刚把
            // 开关置开，但组合没了、restore 又可能是全零：不按实际参数回落就是
            // 「显示已开启、实际直连」。与桌面端 set_limit 的兜底分支同口径。
            if (profile == null || !profile.hasLimits()) {
                limitOn = false;
                fireUiChange();
            }
            return false;
        }
        return selectCombo(c);
    }

    /** 界面上的一行：「组合名 2/5」。没在播放返回 null */
    public String comboProgress() {
        String id = comboId;
        if (id == null || comboTotal <= 0) return null;
        String nm = comboName != null && comboName.length() > 0 ? comboName : "组合";
        int cur = comboStep + 1;
        if (cur < 1) cur = 1;
        if (cur > comboTotal) cur = comboTotal;
        return nm + " " + cur + "/" + comboTotal;
    }

    private void startComboLocked(final MyCombos.Item c) {
        startComboLocked(c, -1, 0L);
    }

    /**
     * 从指定段开始播。
     *
     * @param startStep 起步段（0 起）；-1 = 从头播
     * @param firstRemain 起步段**还剩多久**（毫秒）；0 = 没有暂停现场，这段完整地开始
     *   注意是「剩余」不是「已走过」：pause() 存的是 comboDeadline - now，
     *   恢复时原样传进来，换算统一走 {@link PauseState#remainWait}。
     */
    private void startComboLocked(final MyCombos.Item c, int startStep, long firstRemain) {
        // 开始播放前先确认这支组合还有段可播：场景被删光后仍然起线程，
        // 只会得到一个「每轮空转、什么都不做」的播放器（详见 runCombo 里的 played 计数）。
        int playable = 0;
        for (MyCombos.Step st : c.steps) {
            if (profileOfStep(st.key) != null) playable++;
        }
        if (playable == 0) {
            log("error", "组合「" + c.name + "」里的场景都已不可用（可能已被删除），未播放");
            comboId = null;
            comboName = null;
            comboTotal = 0;
            comboStep = -1;
            comboDeadline = 0;
            fireUiChange();
            return;
        }
        final String key = comboKey(c.id);
        comboId = c.id;
        comboName = c.name;
        comboTotal = c.steps.size();
        comboStep = startStep - 1;
        comboDeadline = 0;
        if (startStep <= 0) {
            // 新一轮从头播放：清掉上一轮遗留的冷却计时；暂停续播（startStep>0）不清
            comboTriggerArmed = true;
            comboTriggerFired = false;
            comboTriggerLastMs = 0L;
        }
        comboThread = new Thread(new Runnable() {
            public void run() {
                runCombo(c, key, startStep, firstRemain);
            }
        }, "combo");
        comboThread.setDaemon(true);
        comboThread.start();
        log("config", (startStep > 0 ? "继续播放组合「" : "开始播放组合「")
                + c.name + "」：" + summaryOf(c));
    }

    private void stopComboLocked() {
        Thread t = comboThread;
        comboThread = null;
        comboId = null;
        comboName = null;
        comboStep = -1;
        comboTotal = 0;
        comboDeadline = 0;
        if (t != null) t.interrupt();   // 只 interrupt 不 join：持有锁时等线程收尾容易卡死界面
    }

    private void runCombo(MyCombos.Item c, String key, int startStep, long firstRemain) {
        try {
            int i = startStep > 0 ? startStep : 0;
            long remain = firstRemain;           // 起步段还剩多久；往后的段都是整段
            while (true) {
                int played = 0;                  // 这一轮真正播出去的段数
                for (; i < c.steps.size(); i++) {
                    MyCombos.Step st = c.steps.get(i);
                    long waitMs = 0;              // 这一段实际要等多久（下面在锁里算）
                    // 「还是我在播吗」和「把这一段的参数落下去」必须在同一把锁里完成。
                    // 分两步做的话有个窗口：用户点别的场景时 selectScene 已改完 presetKey，
                    // 这里却还按旧步骤把参数覆盖回去，用户点的那支被静默顶掉。
                    // selectScene / setLimitOn 都上这把锁，所以进来再校验一次是可靠的。
                    synchronized (this) {
                        // paused 也要校验：pause() 不改 presetKey/limitOn，若组合线程
                        // 恰好在暂停后挤进这把锁，会调 setProfile 把暂停态又清掉
                        // （setProfile 见到 paused 就结束暂停），表现为「点了暂停又自己跑起来」。
                        if (!pauseState.comboAllowed(key, presetKey, limitOn)) return;
                        Profile p = profileOfStep(st.key);
                        if (p == null) {
                            // 这段的场景被删了（自定义场景常见）：跳过它，别把整支带崩
                            log("config", "组合「" + c.name + "」第 " + (i + 1)
                                    + " 段的场景已不存在，跳过");
                            continue;
                        }
                        comboStep = i;
                        long full = ComboPlan.stepMs(st);
                        // 统一「剩余」语义：暂停现场存的就是剩余时长，这里只做夹取。
                        // 以前把剩余当「已走过」去扣，暂停越早恢复等得越短，
                        // 30s 段第 12s 暂停、恢复只等 12s 就跳段 —— 与 Windows 相反。
                        waitMs = PauseState.remainWait(remain, full);
                        remain = 0;              // 只有起步段带剩余，往后各段整段走
                        comboDeadline = MonoClock.millis() + waitMs;
                        // 直接 setProfile，不走 selectScene：那是「手动切场景」的入口，
                        // 会把正在跑的自己给停掉
                        setProfile(p, key);
                        limitOn = true;
                        played++;
                    }
                    // 闭环只看当前段：上一段的 RTT / 丢包样本留在窗口里会让新段
                    // 第 1 秒就误判越阈（与桌面 _combo_runner 同口径）
                    rttSamples.clear();
                    lossHits.clear();
                    transfer.resetByteSamples();
                    Map<String, Integer> faultBase = faultSnapshot();
                    // 段内回落重新武装；comboTriggerFired/LastMs 不重置，冷却跨段继续有效
                    comboTriggerArmed = true;
                    int stepResult = sleepOwning(waitMs, key, c.trigger, faultBase);
                    if (stepResult == 0) return;
                    if (stepResult == 2) {
                        comboDeadline = 0;
                        log("config", "闭环触发停止组合「" + c.name + "」，已停止弱网回直连（原第 "
                                + (i + 1) + " 段）");
                        // 与手动点「停止」同口径：关总开关、撤参数回直连、封账会话。
                        // setLimitOn 内部 stopComboLocked 只 interrupt 本线程并清句柄，随后 return 收尾。
                        setLimitOn(false, null);
                        return;
                    }
                    if (stepResult == 1) continue;   // 闭环触发：不睡满，直接切下一段
                    if (MyCombos.find(c.id) == null) {
                        log("config", "组合「" + c.name + "」已被删除，停止播放");
                        return;
                    }
                }
                if (played == 0) {
                    // 整轮没有一个可用段。循环组合会在这里无限空转：每轮都在锁内
                    // 重复取锁 + 写日志，唯一的等待点（sleepOwning）永远走不到，
                    // 结果是 CPU 被吃满、界面卡顿，而且「组合还在播」的状态一直挂着。
                    log("error", "组合「" + c.name + "」的所有段都已失效，停止播放");
                    comboDeadline = 0;
                    return;
                }
                int n = ComboPlan.nextIndex(c.steps.size() - 1, c.steps.size(), c.loop);
                if (n < 0) {
                    comboDeadline = 0;     // 播完了：界面上的倒计时收掉
                    log("config", "组合「" + c.name + "」播放完毕，停在最后一段");
                    return;
                }
                i = n;
            }
        } catch (Exception e) {
            log("error", "组合播放异常：" + e);
        } finally {
            // 播完 / 被打断都要把「正在播放」收起来。若是被新的播放取代了，
            // comboThread 已经指到别人身上，这里就不能再动那些字段
            if (comboThread == Thread.currentThread()) {
                comboThread = null;
                comboId = null;
                comboName = null;
                comboStep = -1;
                comboTotal = 0;
                comboDeadline = 0;
            }
            fireUiChange();
        }
    }

    /**
     * 组合自己的等待：睡着期间被手动切场景 / 关限速就立刻退出。
     *
     * 不用 {@link #sleepInterruptible}：那个按 profileGen 判断，而每段开始都会
     * setProfile 把 gen +1，用它的话头一段就会被自己唤醒，段与段直接跳成一团。
     *
     * @return true = 睡满了；false = 被抢占，调用方应直接收工
     */
    /** 0 = 不再拥有播放权；1 = 闭环要求切下一段；2 = 闭环要求停止；3 = 正常睡满 */
    private int sleepOwning(long ms, String key, MyCombos.Trigger trig,
                            Map<String, Integer> faultBase) {
        long end = MonoClock.millis() + Math.max(0, ms);
        while (true) {
            // 三项准入条件同一把锁里判断，避免校验后被切场景/暂停抢占（历史竞态 bug）
            if (!pauseState.comboAllowed(key, presetKey, limitOn)) return 0;
            long left = end - MonoClock.millis();
            if (left <= 0) return 3;
            try {
                Thread.sleep(Math.min(200, left));
            } catch (InterruptedException e) {
                return 0;
            }
            int fired = evalTrigger(trig, faultBase);
            if (fired != 0) return fired;
        }
    }

    /**
     * 闭环规则判定：指标 / 比较符 / 动作都按 spec 白名单校验，未知值直接忽略。
     * 冷却 + 回落才重新武装：条件一直满足时只在第一次触发，不会把一段 30 秒
     * 的组合瞬间跳完。返回 0 未触发 / 1 下一段 / 2 停止。
     */
    int evalTrigger(MyCombos.Trigger t, Map<String, Integer> faultBase) {
        if (t == null) return 0;
        if (!MyCombos.Trigger.valid(t.metric, t.op, t.action)) return 0;
        if (!MyCombos.Trigger.validThreshold(t.threshold)) return 0;
        long now = MonoClock.millis();
        long since = now - (long) t.windowSec * 1000L;
        double value;
        int samples;
        if ("rtt_ms".equals(t.metric)) {
            List<long[]> vals = new ArrayList<long[]>();
            for (long[] s : rttSamples) if (s[0] >= since) vals.add(s);
            if (vals.isEmpty()) { comboTriggerArmed = true; return 0; }
            Collections.sort(vals, new Comparator<long[]>() {
                public int compare(long[] a, long[] b) {
                    return a[1] < b[1] ? -1 : (a[1] > b[1] ? 1 : 0);
                }
            });
            value = vals.get(vals.size() / 2)[1];
            samples = vals.size();
        } else if ("loss_hits".equals(t.metric)) {
            samples = 0;
            for (Long at : lossHits) if (at.longValue() >= since) samples++;
            value = samples;
        } else if ("jitter_ms".equals(t.metric)) {
            // 窗口内相邻 RTT 样本差的绝对值均值（与桌面 _trigger_value 同口径）
            List<Long> vals = new ArrayList<Long>();
            for (long[] s : rttSamples) if (s[0] >= since) vals.add(Long.valueOf(s[1]));
            if (vals.size() < 2) { comboTriggerArmed = true; return 0; }
            double sum = 0;
            for (int i = 1; i < vals.size(); i++)
                sum += Math.abs(vals.get(i).longValue() - vals.get(i - 1).longValue());
            value = sum / (vals.size() - 1);
            samples = vals.size();
        } else if ("throughput_kbps".equals(t.metric)) {
            // 窗口内下行字节差 / 时间差 × 8 / 1024，只在经过引擎的流量上算
            long[] first = null, last = null;
            int n = 0;
            for (long[] s : bytesSamples) if (s[0] >= since) {
                if (first == null) first = s;
                last = s;
                n++;
            }
            // 首尾跨度不足 1s 时首突发会折算出虚高吞吐（与桌面 _trigger_value 同口径）
            if (first == null || last == null || n < 2
                    || last[0] - first[0] < 1000L || last[1] < first[1]) {
                comboTriggerArmed = true; return 0;
            }
            value = (last[1] - first[1]) * 8.0 / 1024.0 / ((last[0] - first[0]) / 1000.0);
            samples = n;
        } else {
            Map<String, Integer> nowCum = faultSnapshot();
            samples = 0;
            for (String k : FAULT_TYPES) {
                int cur = nowCum.containsKey(k) ? nowCum.get(k).intValue() : 0;
                int old = faultBase.containsKey(k) ? faultBase.get(k).intValue() : 0;
                samples += Math.max(0, cur - old);
            }
            value = samples;
        }
        if (samples < t.minSamples) { comboTriggerArmed = true; return 0; }
        boolean hit = ">=".equals(t.op) ? value >= t.threshold : value <= t.threshold;
        if (!hit) { comboTriggerArmed = true; return 0; }
        if (!comboTriggerArmed
                || (comboTriggerFired && now - comboTriggerLastMs < (long) t.cooldownSec * 1000L)) return 0;
        comboTriggerArmed = false;
        comboTriggerFired = true;
        comboTriggerLastMs = now;
        double rounded = Math.round(value * 10000.0) / 10000.0;
        synchronized (closedLoopEvents) {
            closedLoopEvents.add(new ClosedLoopRecord(
                    new SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(new Date()),
                    session.open ? testSeq : 0L,
                    t.metric, t.op, t.threshold, rounded, t.action, samples));
            while (closedLoopEvents.size() > 50) closedLoopEvents.remove(0);
        }
        log("config", "闭环触发：" + t.metric + " " + t.op + " " + t.threshold
                + "（实测 " + value + "）→ " + t.action);
        return "stop".equals(t.action) ? 2 : 1;
    }

    /** 组合的一行摘要：5G 0:30 → 4G 弱网 1:00（循环） */
    public static String summaryOf(MyCombos.Item c) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < c.steps.size(); i++) {
            if (i > 0) sb.append(" → ");
            MyCombos.Step s = c.steps.get(i);
            sb.append(nameOfStepKey(s.key)).append(" ").append(ComboPlan.stepText(s));
        }
        if (c.loop) sb.append("（循环）");
        if (c.trigger != null) sb.append("｜闭环：").append(c.trigger.text());
        return sb.toString();
    }

    /** 段里的 key → 显示名：内置预设取短名，自定义场景取存档名字 */
    public static String nameOfStepKey(String key) {
        if (key == null || key.length() == 0) return "?";
        if (key.startsWith("u:")) {
            MyPresets.Item it = MyPresets.find(key.substring(2));
            return it != null ? it.name : "已删除的自定义场景";
        }
        String s = Profile.shortOf(key);
        if (s != null && s.length() > 0) return s;
        try {
            Profile p = Profile.build(key);
            if (p != null && p.name != null && p.name.length() > 0) return p.name;
        } catch (Exception e) {
            // 落到 key 本身
        }
        return key;
    }

    /**
     * 段里的 key → 实际施加的 Profile；场景已被删除返回 null。
     *
     * 自定义场景必须拷一份：{@link Profile} 应用时会被原地改动（name 之类），
     * 直接拿存档里的实例会把存档改坏。
     */
    public static Profile profileOfStep(String key) {
        if (key == null || key.length() == 0) return null;
        if (key.startsWith("u:")) {
            MyPresets.Item it = MyPresets.find(key.substring(2));
            return it == null ? null : it.profile.copy();
        }
        for (String k : Profile.KEYS) {
            if (k.equals(key)) {
                try {
                    return Profile.build(k);
                } catch (Exception e) {
                    return null;
                }
            }
        }
        return null;
    }

    /**
     * 可被「切换场景 / 停止模拟」打断的 sleep。
     * @return true = 参数已变化，被提前唤醒（调用方应按新参数继续，而不是继续挂死）
     */
    public boolean sleepInterruptible(long ms) {
        int gen = profileGen;
        long end = MonoClock.millis() + Math.max(0, ms);
        while (true) {
            if (profileGen != gen) return true;
            long left = end - MonoClock.millis();
            if (left <= 0) return false;
            try {
                Thread.sleep(Math.min(200, left));
            } catch (InterruptedException e) {
                return profileGen != gen;
            }
        }
    }

    public void register(Object o) {
        if (o != null) active.add(o);
    }

    /**
     * 断网窗口最长等待。超过这个时长还关着，说明会话已经没必要等了
     * （场景被换掉 / 服务在收尾），调用方应当放弃这条会话。
     */
    public static final long GATE_WAIT_MAX_MS = 120000L;

    /**
     * 断网窗口（周期场景的「断网中」）：在**实际投递处**等门闸重新打开。
     *
     * 旧实现只在建连时看一眼 gateOpen，已建立的连接在断网窗口里照常收发 ——
     * 「网络切换」对长连接等于没发生，测出来的曲线自然与真实换网对不上。
     *
     * TCP 在这里选择「停住」而不是「丢弃」：本实现没有重传队列，丢掉的字节
     * 永远不会再来，客户端会收到一个缺口的流（校验必然失败）；停住则等价于
     * 链路拥塞，窗口恢复后接着送，长连接的恢复过程才能被真实观测到。
     * UDP 的语义不同，见 UdpSession：那边直接丢，与真实断网一致。
     *
     * 计时用单调时钟（elapsedRealtime）：用户改系统时间不该让等待提前结束，
     * 也不该让它永不结束。
     *
     * @return true = 门闸已开，可以投递；false = 等太久，调用方应放弃这条会话
     */
    public boolean awaitGate(long maxMs) {
        if (gateOpen) return true;
        long end = android.os.SystemClock.elapsedRealtime() + maxMs;
        while (!gateOpen) {
            if (android.os.SystemClock.elapsedRealtime() > end) return false;
            try {
                Thread.sleep(20);
            } catch (InterruptedException e) {
                return false;
            }
        }
        return true;
    }

    public void unregister(Object o) {
        if (o != null) active.remove(o);
    }

    /** 周期断网：立即掐断所有在途连接 */
    public void abortAll() {
        List<Object> copy;
        synchronized (active) {
            copy = new ArrayList<Object>(active);
            active.clear();
        }
        for (Object o : copy) {
            if (o instanceof Closeable) {
                try {
                    ((Closeable) o).close();
                } catch (Exception e) {
                    // ignore
                }
            }
        }
    }

    public String lanIp() {
        try {
            Enumeration<NetworkInterface> en = NetworkInterface.getNetworkInterfaces();
            while (en.hasMoreElements()) {
                NetworkInterface ni = en.nextElement();
                if (ni.isLoopback() || !ni.isUp()) continue;
                Enumeration<InetAddress> addrs = ni.getInetAddresses();
                while (addrs.hasMoreElements()) {
                    InetAddress a = addrs.nextElement();
                    if (a instanceof java.net.Inet4Address && !a.isLoopbackAddress()) {
                        return a.getHostAddress();
                    }
                }
            }
        } catch (Exception e) {
            // ignore
        }
        return "127.0.0.1";
    }
}
