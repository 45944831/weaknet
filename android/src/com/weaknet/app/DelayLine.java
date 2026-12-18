package com.weaknet.app;

import java.util.Comparator;
import java.util.PriorityQueue;

/**
 * 延迟投递队列：给数据包加上「链路延迟」，同时不阻塞发送方。
 *
 * 为什么不能直接 sleep 再发：那样同一时刻只有一个包在途，吞吐会退化成
 * 「1 个包 / RTT」—— 700ms 延迟下只有 2KB/s。而真实弱网是靠拥塞窗口让多个包
 * 同时在途的，延迟和带宽本来就是两回事，必须解耦。
 *
 * 投递顺序与入队顺序保持一致：提交方保证同一方向的到期时间单调不减，
 * 这样即使带抖动也不会把包打乱（乱序对 TCP 是灾难，会被当成重传丢掉）。
 *
 * 背压：待投递字节超过 maxPending 时，post() 会阻塞提交方，压力沿链路往回传
 * —— 上行表现为不再回 ACK、下行表现为不再读 socket，让对端自己降速。
 * 没有这个保护的话，服务器全速发 + 大延迟 = 队列无限堆积直到 OOM。
 */
public class DelayLine {
    interface DiscardListener { void discarded(int dir, int bytes); }
    private final DiscardListener discardListener;
    /** 上行（App → 上游） */
    static final int DIR_UP = 0;
    /** 下行（上游 → App） */
    static final int DIR_DOWN = 1;

    static class Item {
        final long due;
        final long seq;        // 入队序号：到期时间相同时按它排，保证先进先出
        final Runnable job;
        final int bytes;
        final int dir;

        Item(long due, long seq, Runnable job, int bytes, int dir) {
            this.due = due;
            this.seq = seq;
            this.job = job;
            this.bytes = bytes;
            this.dir = dir;
        }
    }

    private final Object lock = new Object();
    private final PriorityQueue<Item> q = new PriorityQueue<Item>(16, new Comparator<Item>() {
        public int compare(Item a, Item b) {
            if (a.due != b.due) return a.due < b.due ? -1 : 1;
            return a.seq < b.seq ? -1 : (a.seq > b.seq ? 1 : 0);
        }
    });
    private long seqGen = 0;
    private final String name;
    private final int maxPending;
    private Thread worker;          // 空闲久了会退出，下次 post 再拉起来
    private long lastBusy = MonoClock.millis();
    private volatile boolean closed = false;
    /** 已出队、job 还在锁外执行的数量。>0 时禁止内联快路径——
     *  否则后发的包可能插到前面那个包的 job 之前写完（tun 写入顺序即乱序）。
     *  按方向分开计数：上行与下行是两条独立的数据流，互不构成顺序约束，
     *  合并计数会让「上行有一个 job 在跑」无谓地挡掉下行的内联快路径。 */
    private int inFlightUp = 0;
    private int inFlightDown = 0;
    /** 已入队项的最大到期时间：新项的到期时间不得早于它，保证抖动不把包打乱。
     *  （队列空且无在途 job 时重置——那时的到期时间都已过去，不该再压制新包）
     *
     *  按方向各一份。共用一份时，上行配置 2s 延迟、下行配 0，上行的到期水位会把
     *  下行的包一起往后推 —— 表现为「只开了上行延迟，下行也跟着变慢」，
     *  双向不对称的弱网场景根本配不出来。 */
    private long lastDueUp = 0;
    private long lastDueDown = 0;
    /** 各方向待投递字节：容量判断与回压也按方向算，
     *  免得下行的大流量把上行的 ACK/小包一起卡住。 */
    private int pendingUp = 0;
    private int pendingDown = 0;
    /** 各方向在队项数：判断「这个方向的基准是否已过期」用，
     *  不能用全局 q.isEmpty()—— 下行有积压时上行水位就永远得不到重置。 */
    private int queuedUp = 0;
    private int queuedDown = 0;
    /** 被「乱序」押住的一块（每个方向一个槽位）：等下一块入队后再放到它后面 */
    private Item heldUp = null;
    private Item heldDown = null;
    /** 押住的时刻：超过 HOLD_MS 还没等到下一块就自己放行 */
    private long heldAtUp = 0;
    private long heldAtDown = 0;

    /**
     * 押住多久还没等到下一块，就自己放出去。
     *
     * 没有这条兜底，一段数据的最后一块如果正好命中乱序，就再也等不到
     * 「下一块」来把它放出去 —— 表现为响应尾部永远不返回（连接挂着、
     * 界面转圈），比乱序本身严重得多。
     */
    private static final long HOLD_MS = 40;

    private int queued(int dir) {
        return dir == DIR_DOWN ? queuedDown : queuedUp;
    }

    private void addQueued(int dir, int delta) {
        if (dir == DIR_DOWN) queuedDown += delta;
        else queuedUp += delta;
    }

    private int inFlight(int dir) {
        return dir == DIR_DOWN ? inFlightDown : inFlightUp;
    }

    private void addInFlight(int dir, int delta) {
        if (dir == DIR_DOWN) inFlightDown += delta;
        else inFlightUp += delta;
    }

    private long lastDue(int dir) {
        return dir == DIR_DOWN ? lastDueDown : lastDueUp;
    }

    private void setLastDue(int dir, long v) {
        if (dir == DIR_DOWN) lastDueDown = v;
        else lastDueUp = v;
    }

    private int pending(int dir) {
        return dir == DIR_DOWN ? pendingDown : pendingUp;
    }

    private void addPending(int dir, int delta) {
        if (dir == DIR_DOWN) pendingDown += delta;
        else pendingUp += delta;
    }

    private Item held(int dir) {
        return dir == DIR_DOWN ? heldDown : heldUp;
    }

    private long heldAt(int dir) {
        return dir == DIR_DOWN ? heldAtDown : heldAtUp;
    }

    /** 取出并清空该方向押住的块（没有则返回 null） */
    private Item takeHeld(int dir) {
        Item it = held(dir);
        if (dir == DIR_DOWN) {
            heldDown = null;
            heldAtDown = 0;
        } else {
            heldUp = null;
            heldAtUp = 0;
        }
        return it;
    }

    private void hold(int dir, Runnable job, int bytes) {
        if (dir == DIR_DOWN) {
            heldDown = new Item(0, 0, job, bytes, dir);
            heldAtDown = MonoClock.millis();
        } else {
            heldUp = new Item(0, 0, job, bytes, dir);
            heldAtUp = MonoClock.millis();
        }
    }

    /** 空闲这么久就撤掉线程：手机上同时挂着的连接可能有上百条，
     *  每条都常驻一个投递线程太浪费 —— 反正闲着也是闲着，真有包进来再拉起来。 */
    private static final long IDLE_EXIT_MS = 30000;

    DelayLine(String name, int maxPending) {
        this(name, maxPending, null);
    }

    DelayLine(String name, int maxPending, DiscardListener listener) {
        this.name = name;
        this.maxPending = maxPending;
        this.discardListener = listener;
    }

    private void discarded(int dir, int bytes) {
        if (discardListener != null && bytes > 0) discardListener.discarded(dir, bytes);
    }

    /** 延迟 delayMs 后执行 job。delayMs<=0 且无在途数据时直接同步执行，省掉一次线程切换。 */
    void post(long delayMs, Runnable job, int bytes) {
        post(DIR_UP, delayMs, job, bytes);
    }

    void post(int dir, long delayMs, Runnable job, int bytes) {
        post(dir, delayMs, job, bytes, false);
    }

    /** 单方向实例（Pipe 每条隧道一个）用的简写 */
    void post(long delayMs, Runnable job, int bytes, boolean reorder) {
        post(DIR_UP, delayMs, job, bytes, reorder);
    }

    void post(int dir, long delayMs, Runnable job, int bytes, boolean reorder) {
        if (delayMs <= 0 && !reorder) {
            // 不限延迟时直接同步跑：队列为空说明没有更早的包在等，不会打乱顺序。
            // 少了「入队 + 唤醒投递线程」这一来一回，直连档的吞吐能差出 30%。
            boolean inline = false;
            synchronized (lock) {
                // inFlight>0 = 已出队的包 job 还在锁外跑，此时内联会让顺序颠倒，必须入队。
                // 有押住的块时也不能内联：那条路不经过 enqueueLocked，押住的块就没人放行了。
                inline = !closed && queued(dir) == 0 && inFlight(dir) == 0 && held(dir) == null;
                if (inline) {
                    setLastDue(dir, 0);
                    // 内联的 job 也在锁外执行，必须计入在途：
                    // 否则并发的第二个 post 看到 inFlight==0 会再次内联，
                    // 两个 job 各跑各的，后发的可能先写完 —— 顺序就颠倒了。
                    addInFlight(dir, 1);
                }
            }
            if (inline) {
                // 必须出了锁再跑：job 里会去拿 TcpSession 的锁，而提交方是拿着
                // TcpSession 的锁来 post 的 —— 在锁里跑就是 AB-BA 死锁，整条连接卡死。
                try {
                    runQuietly(job);
                } finally {
                    synchronized (lock) {
                        addInFlight(dir, -1);
                        lock.notifyAll();   // 唤醒正在等在途清空的投递线程
                    }
                }
                return;
            }
        }
        boolean admitted = false;
        synchronized (lock) {
            while (maxPending > 0 && pending(dir) > maxPending) {
                if (closed) break;
                try {
                    lock.wait(50);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
            if (!closed && !Thread.currentThread().isInterrupted()) {
                enqueueLocked(dir, delayMs, job, bytes, reorder);
                admitted = true;
            }
        }
        if (!admitted) discarded(dir, bytes);
    }

    /**
     * 只入队、绝不内联、绝不阻塞：满了直接返回 false。
     *
     * 给「持有会话锁」的调用方用（TCP 上行数据与 FIN）。它们既不能内联 ——
     * job 里会 awaitGate（断网窗口最长等 120s）和写 socket，跑在会话锁里等于
     * 把整条连接连同 TUN 分发线程一起冻住；也不能阻塞等容量 ——
     * 同样是在持锁等待。返回 false 表示「这个包发不出去」，由调用方决定
     * 不回 ACK、让客户端按真实丢包重传，这与真实网络的拥塞行为一致。
     */
    boolean offer(int dir, long delayMs, Runnable job, int bytes) {
        return offer(dir, delayMs, job, bytes, false);
    }

    boolean offer(int dir, long delayMs, Runnable job, int bytes, boolean reorder) {
        synchronized (lock) {
            if (closed) return false;
            if (maxPending > 0 && pending(dir) + bytes > maxPending) return false;
            enqueueLocked(dir, delayMs, job, bytes, reorder);
        }
        return true;
    }

    /**
     * UDP 用：积压满了就丢弃而不是阻塞。UDP 没有拥塞控制，对端不会因为你不收就降速，
     * 死等只会把队列撑爆；真实网络里路由器队列满了同样是丢包，行为一致。
     *
     * 容量判断与入队必须在同一个 synchronized 内完成。旧实现先在锁内查、出锁后再调
     * post()，两个发送线程可以同时通过检查，后到的那个会掉进 post() 的 wait 循环被
     * 卡住 —— 与「满了就丢、绝不阻塞」的约定正好相反。
     */
    boolean tryPost(long delayMs, Runnable job, int bytes) {
        return tryPost(DIR_UP, delayMs, job, bytes);
    }

    boolean tryPost(int dir, long delayMs, Runnable job, int bytes) {
        return tryPost(dir, delayMs, job, bytes, false);
    }

    /** UDP 用：积压满了就丢弃而不是阻塞，同时支持乱序注入 */
    boolean tryPost(int dir, long delayMs, Runnable job, int bytes, boolean reorder) {
        boolean inline;
        synchronized (lock) {
            if (closed) return false;
            if (maxPending > 0 && pending(dir) + bytes > maxPending) return false;
            // 带乱序时绝不内联：内联绕过 enqueueLocked，押住的块就没人放行了。
            inline = delayMs <= 0 && !reorder && queued(dir) == 0
                    && inFlight(dir) == 0 && held(dir) == null;
            if (inline) {
                setLastDue(dir, 0);
                addInFlight(dir, 1);   // 与 post() 同：内联 job 也要计入在途
            } else {
                enqueueLocked(dir, delayMs, job, bytes, reorder);
            }
        }
        if (inline) {
            // 与 post() 同理：job 必须在锁外跑，否则会和会话锁形成 AB-BA 死锁
            try {
                runQuietly(job);
            } finally {
                synchronized (lock) {
                    addInFlight(dir, -1);
                    lock.notifyAll();
                }
            }
        }
        return true;
    }

    private static void runQuietly(Runnable job) {
        try {
            job.run();
        } catch (Exception e) {
            // ignore
        }
    }

    /** 乱序深度 > 1 时押住块释放后的额外延迟（毫秒），深度 1 恒为 0（旧行为） */
    private static long reorderExtraMs() {
        if (WeakNet.I == null || WeakNet.I.profile == null) return 0;
        Profile p = WeakNet.I.profile;
        if (p.reorderDepth <= 1) return 0;
        long scale = Math.max(20L, p.jitterMs);
        return (long) (Math.random() * (p.reorderDepth - 1) * scale);
    }

    /** 调用方必须持有 lock */
    private void enqueueLocked(int dir, long delayMs, Runnable job, int bytes, boolean reorder) {
        // 先把上一块押住的放出来：它要排在「当前这一块」之后，也就是相邻交换。
        // 队列是按到期时间排序的，所以给它一个比当前块晚 1ms 的到期时间即可；
        // 乱序深度 > 1 时再追加一段随机延迟，让它有机会越过更多块。
        Item held = takeHeld(dir);

        long due = MonoClock.millis() + Math.max(0, delayMs);
        // 单调保序：新包不得早于已在队/在途的包到期（抖动是 ±jitter 的，
        // 放任的话后发的包可能先到期，投递顺序乱了 TCP 会当成重传全丢掉）
        if (queued(dir) == 0 && inFlight(dir) == 0) setLastDue(dir, 0);   // 基准已过去，重置
        long last = lastDue(dir);
        if (due < last) due = last;
        long heldDue = due + 1 + (held != null ? reorderExtraMs() : 0);
        // 水位必须覆盖「本轮入队的最晚到期时间」。有 held 块时它排在 heldDue，
        // 若水位只设 due，下一块会被钳制到 due —— 深度 1 时 heldDue=due+1，
        // 两项按 seq 排仍会颠倒；深度 > 1 时钳制反而保证 held 能越过更多块。
        setLastDue(dir, held != null ? heldDue : due);

        if (held != null) {
            // pending 在押住时已经计过，这里只补「在队数」
            q.add(new Item(heldDue, seqGen++, held.job, held.bytes, dir));
            addQueued(dir, 1);
        }

        if (reorder && held == null) {
            // 押住这一块，等下一块入队后再放到它后面。已经在押着的时候不再押
            // 第二块：一个槽位就够表达「相邻交换」，两个槽位会让顺序难以推理。
            hold(dir, job, bytes);
            addPending(dir, bytes);
            ensureWorker();
            return;
        }

        q.add(new Item(due, seqGen++, job, bytes, dir));
        addQueued(dir, 1);
        addPending(dir, bytes);
        ensureWorker();
    }

    /** 拉起投递线程（已活着就什么都不做） */
    private void ensureWorker() {
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(new Runnable() {
                public void run() {
                    loop();
                }
            }, name);
            worker.setDaemon(true);
            worker.start();
        }
        lock.notifyAll();
    }

    int pendingBytes() {
        synchronized (lock) { return pendingUp + pendingDown; }
    }

    boolean awaitDrained(long timeoutMs) {
        long deadline = MonoClock.millis() + Math.max(0L, timeoutMs);
        synchronized (lock) {
            while (!closed && (pendingUp + pendingDown > 0
                    || inFlightUp + inFlightDown > 0
                    || heldUp != null || heldDown != null || !q.isEmpty())) {
                long left = deadline - MonoClock.millis();
                if (left <= 0) return false;
                try { lock.wait(Math.min(left, 50L)); }
                catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return false;
                }
            }
            return !closed;
        }
    }

    private void loop() {
        while (!closed) {
            Item it = null;
            synchronized (lock) {
                // 押住的块超时了就先放出去，否则它要一直等到「下一块」才动
                flushHeldLocked();
                if (q.isEmpty()) {
                    if (MonoClock.millis() - lastBusy > IDLE_EXIT_MS) {
                        worker = null;      // 交还线程，下次 post 会重新拉起
                        return;
                    }
                    try {
                        lock.wait(idleWaitMs());
                    } catch (InterruptedException e) {
                        return;
                    }
                    continue;
                }
                it = q.peek();
                // 同方向还有在途 job（含内联的那个）没写完：先等它完成。
                // 不等的话，后入队的包可能在内联 job 之前被写出去 —— 顺序颠倒。
                // 只看队首方向：另一条流的在途 job 与本流无关，不该互相阻塞。
                if (inFlight(it.dir) > 0) {
                    try {
                        lock.wait(50);
                    } catch (InterruptedException e) {
                        return;
                    }
                    continue;
                }
                long w = it.due - MonoClock.millis();
                if (w > 0) {
                    // 精确等到期：post/close 都会 notifyAll，不需要 200ms 轮询兜底
                    // （原来每 200ms 醒一次，100 条延迟连接就是 500 次/秒空转，纯耗电）
                    try {
                        lock.wait(w);
                    } catch (InterruptedException e) {
                        return;
                    }
                    continue;
                }
                q.poll();
                addQueued(it.dir, -1);
                addPending(it.dir, -it.bytes);
                addInFlight(it.dir, 1);
                lastBusy = MonoClock.millis();
                lock.notifyAll();
            }
            if (it != null) {
                try {
                    it.job.run();
                } catch (Exception e) {
                    // ignore
                } finally {
                    synchronized (lock) {
                        addInFlight(it.dir, -1);
                        lock.notifyAll();
                    }
                }
            }
        }
    }

    /** 空队列时的等待时长：有押住的块就按它的剩余时间醒，否则 200ms 轮询 */
    private long idleWaitMs() {
        long now = MonoClock.millis();
        long remain = Long.MAX_VALUE;
        if (heldUp != null) remain = Math.min(remain, HOLD_MS - (now - heldAtUp));
        if (heldDown != null) remain = Math.min(remain, HOLD_MS - (now - heldAtDown));
        if (remain == Long.MAX_VALUE) return 200;
        return Math.max(1, Math.min(200, remain));
    }

    /** 调用方必须持有 lock：把押超时的块放进队列 */
    private void flushHeldLocked() {
        long now = MonoClock.millis();
        flushHeldOneLocked(DIR_UP, now);
        flushHeldOneLocked(DIR_DOWN, now);
    }

    private void flushHeldOneLocked(int dir, long now) {
        Item it = held(dir);
        if (it == null) return;
        if (now - heldAt(dir) < HOLD_MS) return;
        takeHeld(dir);
        long due = Math.max(now, lastDue(dir));
        setLastDue(dir, due);
        q.add(new Item(due, seqGen++, it.job, it.bytes, dir));
        addQueued(dir, 1);
        lock.notifyAll();
    }

    void close() {
        int droppedUp, droppedDown;
        Thread active;
        synchronized (lock) {
            closed = true;
            droppedUp = pendingUp; droppedDown = pendingDown;
            active = worker;
            q.clear();
            heldUp = null;
            heldDown = null;
            heldAtUp = 0;
            heldAtDown = 0;
            pendingUp = 0;
            pendingDown = 0;
            queuedUp = 0;
            queuedDown = 0;
            lock.notifyAll();
        }
        // 外部回调不持有队列锁；已出队的任务由实际写入方记成功或失败。
        discarded(DIR_UP, droppedUp);
        discarded(DIR_DOWN, droppedDown);
        if (active != null && active != Thread.currentThread()) active.interrupt();
    }

    /** 按当前场景算单向延迟：基准 + 抖动（可正可负）
     *
     * 抖动幅度不能超过基准：base + (-jit) 会算出负延迟，物理上不存在「比 0 还快」。
     * 旧实现直接夹到 0，于是 jitter > base 时会出现一批零延迟包（比直连还快），
     * 均值也被抬高。把幅度夹到 base 后分布落在 [0, 2·base]，均值仍等于 base。
     */
    static long delayMs(boolean up) {
        Profile p = WeakNet.I.profile;
        int base = up ? p.latencyUpMs : p.latencyDownMs;
        int jit = p.jitterMs;
        // 长尾抖动：0% 走原均匀模型；>0 时按概率追加一段指数随机量，
        // 做出均匀抖动产生不了的偶发超大延迟尖峰（只往后推，不会提前）。
        if (p.jitterTailPct > 0 && Math.random() * 100.0 < p.jitterTailPct) {
            double scale = jit > 0 ? jit : 1.0;
            double extra = -Math.log(1.0 - Math.random()) * scale;
            return (long) (base + extra);
        }
        if (base <= 0) {
            // 没有基础延迟时，抖动只能表现为 0~jit 的正向离散
            return jit > 0 ? (long) (Math.random() * jit) : 0;
        }
        if (jit > base) jit = base;
        long d = base + (jit > 0 ? (long) ((Math.random() * 2 - 1) * jit) : 0);
        return d < 0 ? 0 : d;
    }
}
