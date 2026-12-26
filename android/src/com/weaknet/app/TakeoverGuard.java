package com.weaknet.app;

/**
 * 接管生命周期与通知权限补偿的纯决策函数（不 import 任何 android.* 类型，纯 JDK 可直测）。
 *
 * 背景（2026-12-26 双机全覆盖补测 D5 / D14）：
 * - 进程 `am crash` 后内存态 `WeakNet.I.limitOn`（初值 false）与静态 `userStopped`（初值 false）
 *   都已重置。若服务用 `START_STICKY` 自动复活，或 `intent==null` 时继续建前台空壳，就会出现
 *   「前台服务在、通知写接管中/运行中，实际无 tun、vpn_active=false、limit_on=false」的假接管。
 * - 通知权限被用户拒绝时，`isForeground=true` 的前台服务通知会被系统 Suppressing（通知栏 0 条），
 *   但代理/TUN 数据面正常；必须在主界面给出可见补偿提示并支持一键去系统开启，不能只靠通知栏。
 */
public final class TakeoverGuard {
    private TakeoverGuard() {}

    /** 服务异常被杀后是否允许系统按 START_STICKY 自动复活（一律不允许）。 */
    public static boolean stickyRestartEnabled() {
        return false;
    }

    /**
     * 非显式启动命令（intent==null 或无 action 重投）且当前没有 tun 在跑时，
     * 是否应立即收掉前台空壳（stopForeground + stopVpn + stopSelf），绝不 startForeground。
     */
    public static boolean shouldStopIdleShellOnCommand(String action, String startAction,
                                                       boolean runningNow) {
        if (startAction != null && startAction.equals(action)) return false;
        return !runningNow;
    }

    /** 是否显示通知权限被拒的界面补偿提示条（API 24 起可可靠查询 areNotificationsEnabled）。 */
    public static boolean shouldShowNotifPermBanner(int sdkInt, boolean notificationsEnabled) {
        return sdkInt >= 24 && !notificationsEnabled;
    }

    /** 通知权限被拒提示条文案：说清通知栏收不到提醒、在测时弱网本身不受影响，并给出点击动作。 */
    public static String notifPermBannerText(boolean testingNow) {
        if (testingNow) {
            return "⚠ 通知权限未开启：通知栏收不到前台服务提醒（弱网测试仍在正常生效）。"
                    + "点此去开启通知";
        }
        return "⚠ 通知权限未开启：开启弱网后通知栏收不到前台服务提醒，容易误判没生效。"
                + "点此去开启通知";
    }
}
