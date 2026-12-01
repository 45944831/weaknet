package com.weaknet.app;

/**
 * 丢包判定：方向取率 + 突发相关性（每条连接每个方向一份）。
 *
 * <p>为什么突发不用「命中后连续 N 块都丢」的计数器：那样会把长期丢包率一起
 * 放大 N 倍（5% × 突发 10 块 = 实际 50%），「丢包率」就不再是丢包率了。
 * 这里用两状态马尔可夫链：好→坏概率 p_gb、坏→好概率 p_bg = 1/突发块数，
 * 平稳分布下坏状态占比恰好等于设定丢包率 —— 突发只改分布，不改总量。
 * 平均突发长度 = 1/p_bg = 设定的块数。
 *
 * <p>线程模型：不是线程安全的。每个实例只在一个方向的一条连接上使用
 * （Pipe / TcpSession 的上行、下行 / UdpSession 各一份），与调用它的循环同线程。
 */
final class LossState {

    /** 当前是否处于「坏」状态（正在丢包） */
    private boolean bad;

    /** 上次看到的场景代数：变了就清状态（实例分散在每条连接里，没法集中遍历） */
    private int gen = -1;

    /** 清状态：切场景、重连时调用，别把上一段的坏状态带进来 */
    void reset() {
        bad = false;
    }

    /** 供单测观察状态：生产代码不依赖它 */
    boolean hitBad() {
        return bad;
    }

    /** 供单测观察代数：生产代码不依赖它 */
    int sceneGen() {
        return gen;
    }

    /** 保留无代数的重载，供纯逻辑单测直接掷骰 */
    boolean hit(double ratePct, int burstLen) {
        return hit(ratePct, burstLen, 0);
    }

    /**
     * 这一块是否算丢包。
     *
     * @param ratePct  该方向实际生效的丢包率（0~100）
     * @param burstLen 平均每次连续影响几块，1 = 每块独立掷骰
     * @param sceneGen 当前场景代数，变化即视为切场景并清掉上一段的坏状态
     */
    boolean hit(double ratePct, int burstLen, int sceneGen) {
        if (sceneGen != gen) {
            gen = sceneGen;
            bad = false;
        }
        if (ratePct <= 0) {
            bad = false;
            return false;
        }
        double l = ratePct / 100.0;
        if (l > 1.0) l = 1.0;
        int b = burstLen < 1 ? 1 : burstLen;
        if (b <= 1 || l >= 1.0) {
            // 不聚合（或 100% 丢包）：回到独立掷骰，语义与旧版本完全一致
            bad = false;
            return l >= 1.0 || Math.random() < l;
        }
        double pBg = 1.0 / b;
        double pGb = l * pBg / (1.0 - l);
        if (pGb > 1.0) pGb = 1.0;
        if (bad) {
            if (Math.random() < pBg) bad = false;
        } else if (Math.random() < pGb) {
            bad = true;
        }
        return bad;
    }
}
