package com.weaknet.app;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;

/**
 * D5（am crash 后假接管）与 D14（通知权限被拒界面补偿）纯 JDK 回归测试。
 *
 * 真值来源（补测报告《双机全覆盖补测报告_2026-12-26》#4 / #7）：
 * - D5：双机开 `limit_on=true` + TUN 下执行 `am crash`，1.2~1.7s 后系统拉起新 pid，
 *   `NetService` + `VpnNetService` 两个前台服务（svc=2, fg=true），通知 id=2 显示接管中，
 *   但 `tun=false, vpn_active=false, limit_on=false`。根因是 `START_STICKY` 在进程重建后
 *   复活服务（静态 `userStopped` 与实例 `limitOn` 均已归零），且 `intent==null` 分支
 *   无条件 `startVpnGuarded()`，失败后仍返回 `START_STICKY` 造成反复拉起空壳。
 * - D14：通知权限 `POST_NOTIFICATION: ignore` 时服务 `isForeground=true` 但系统
 *   `Suppressing notification by user request`、通知栏 0 条；主界面无任何补偿提示。
 */
public class _TakeoverGuardTest {
    static int pass = 0, fail = 0;

    static void ck(String name, boolean ok) {
        ck(name, ok, "");
    }

    static void ck(String name, boolean ok, String extra) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name + (extra != null && extra.length() > 0 ? "  <- " + extra : ""));
        } else {
            fail++;
            System.out.println("  FAIL  " + name + "  <- " + extra);
        }
    }

    static String src(String path) {
        File f = new File(path);
        if (!f.exists()) f = new File("../" + path);
        BufferedReader br = null;
        StringBuilder sb = new StringBuilder();
        try {
            br = new BufferedReader(new InputStreamReader(new FileInputStream(f), "UTF-8"));
            String ln;
            while ((ln = br.readLine()) != null) sb.append(ln).append('\n');
        } catch (Exception e) {
            return "";
        } finally {
            try {
                if (br != null) br.close();
            } catch (Exception ignored) {
                // ignore
            }
        }
        return sb.toString();
    }

    public static void main(String[] args) {
        // ---- 1. 行为决策（纯 JDK）----
        ck("服务异常死亡后不启用 START_STICKY 自动复活",
                !TakeoverGuard.stickyRestartEnabled(), "stickyRestartEnabled=" + TakeoverGuard.stickyRestartEnabled());

        String START = "com.weaknet.app.START";
        ck("am crash 粘性重投 intent=null 且无 tun：必须按空壳收掉",
                TakeoverGuard.shouldStopIdleShellOnCommand(null, START, false), "");
        ck("无 action 字符串命令且无 tun：必须按空壳收掉",
                TakeoverGuard.shouldStopIdleShellOnCommand("some.unknown.ACTION", START, false), "");
        ck("显式 ACTION_START 启动不是空壳",
                !TakeoverGuard.shouldStopIdleShellOnCommand(START, START, false), "");
        ck("显式 ACTION_START 即使同名但 null 动作不误伤",
                !TakeoverGuard.shouldStopIdleShellOnCommand(START, START, true), "");
        ck("进程仍活着且 tun 仍在跑时收到 null 重投：不当作空壳杀掉",
                !TakeoverGuard.shouldStopIdleShellOnCommand(null, START, true), "");

        ck("API 24+ 通知被关闭（含被用户 ignore）→ 显示补偿提示",
                TakeoverGuard.shouldShowNotifPermBanner(24, false)
                        && TakeoverGuard.shouldShowNotifPermBanner(33, false)
                        && TakeoverGuard.shouldShowNotifPermBanner(34, false), "");
        ck("通知已开启 → 不显示补偿提示（不骚扰正常用户）",
                !TakeoverGuard.shouldShowNotifPermBanner(33, true)
                        && !TakeoverGuard.shouldShowNotifPermBanner(26, true), "");
        ck("API < 24 无可靠查询接口 → 不误报补偿提示",
                !TakeoverGuard.shouldShowNotifPermBanner(23, false), "");

        String tOn = TakeoverGuard.notifPermBannerText(true);
        String tOff = TakeoverGuard.notifPermBannerText(false);
        ck("提示文案写明通知权限与收不到前台提醒并引导开启",
                tOn.contains("通知权限") && tOn.contains("前台服务") && tOn.contains("开启通知")
                        && tOff.contains("通知权限") && tOff.contains("前台服务") && tOff.contains("开启通知"),
                tOn + " | " + tOff);
        ck("正在测试时额外说明弱网本身不受影响，避免误判",
                tOn.contains("仍在") && !tOff.contains("仍在正常生效"), tOn);

        // ---- 2. 接线契约（源码结构防退化，参照 _MainStatusSyncTest 模式）----
        String ns = src("src/com/weaknet/app/NetService.java");
        String vs = src("src/com/weaknet/app/VpnNetService.java");
        String act = src("src/com/weaknet/app/MainActivity.java");
        String cs = src("src/com/weaknet/app/CtrlServer.java");
        ck("NetService/VpnNetService 源码可读", ns.length() > 0 && vs.length() > 0);

        ck("NetService 与 VpnNetService 均不再直接 return START_STICKY",
                !ns.contains("return START_STICKY;") && !vs.contains("return START_STICKY;"), "");
        ck("两个服务都经 TakeoverGuard.stickyRestartEnabled 决定返回值并落到 START_NOT_STICKY",
                ns.contains("TakeoverGuard.stickyRestartEnabled()") && ns.contains("START_NOT_STICKY")
                        && vs.contains("TakeoverGuard.stickyRestartEnabled()") && vs.contains("START_NOT_STICKY"),
                "");
        // VpnNetService 非 ACTION_START 尾段不允许再调 startVpnGuarded()
        int iLastGuard = vs.lastIndexOf("startVpnGuarded();");
        int iStopIdle = vs.indexOf("shouldStopIdleShellOnCommand(");
        ck("VpnNetService 尾部分支调用 shouldStopIdleShellOnCommand 且空壳收掉逻辑在其之后",
                iStopIdle > 0 && iLastGuard > 0 && iLastGuard < iStopIdle
                        && vs.indexOf("stopForeground(true)", iStopIdle) > iStopIdle
                        && vs.indexOf("stopSelf()", iStopIdle) > iStopIdle,
                "lastGuard=" + iLastGuard + " stopIdle=" + iStopIdle);

        ck("NetService 暴露系统通知开关查询 notificationsEnabled（含 areNotificationsEnabled）",
                ns.contains("notificationsEnabled(") && ns.contains("areNotificationsEnabled()"), "");

        ck("MainActivity 有常驻提示控件 notifyPermBanner 且在 updateStatus 中同步",
                act.contains("notifyPermBanner") && act.contains("syncNotifyPermBanner()"),
                "");
        int iUpd = act.indexOf("void updateStatus() {");
        ck("updateStatus() 内调用 syncNotifyPermBanner（3s 轮询与即时刷新都会走到）",
                iUpd > 0 && act.indexOf("syncNotifyPermBanner();", iUpd) > iUpd, "");
        ck("提示条点击跳转系统通知设置（APP_NOTIFICATION_SETTINGS + 低版本详情页兜底）",
                act.contains("ACTION_APP_NOTIFICATION_SETTINGS")
                        && act.contains("EXTRA_APP_PACKAGE")
                        && act.contains("ACTION_APPLICATION_DETAILS_SETTINGS"), "");
        ck("提示条显隐与文案走 TakeoverGuard 决策与 NetService.notificationsEnabled",
                act.contains("TakeoverGuard.shouldShowNotifPermBanner")
                        && act.contains("TakeoverGuard.notifPermBannerText")
                        && act.contains("NetService.notificationsEnabled"), "");
        ck("有 onResume 刷新（从系统设置返回界面立即恢复提示状态）",
                act.contains("protected void onResume()"), "");
        ck("/api/status 暴露 notify_enabled 供测试脚本如实判断通知是否可见",
                cs.contains("\"notify_enabled\""), "");

        System.out.println("\n结果: " + pass + " 通过 / " + fail + " 失败");
        if (fail > 0) System.exit(1);
    }
}
