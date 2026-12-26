package com.weaknet.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;


/** 常驻前台服务：承载代理 + 控制台 */
public class NetService extends Service {
    public static final int PROXY_PORT = 8888;
    public static final int CTRL_PORT = 8899;
    private static final String CHANNEL = "weaknet";

    private ProxyServer proxy;
    private CtrlServer ctrl;

    public IBinder onBind(Intent i) {
        return null;
    }

    public void onCreate() {
        super.onCreate();
        WeakNet.I.startedAt = System.currentTimeMillis();
        try {
            // 默认只绑回环。需要时由 /api/listen 显式打开到 0.0.0.0；
            proxy = new ProxyServer("127.0.0.1", PROXY_PORT);
            Thread t = new Thread(proxy, "proxy");
            t.setDaemon(true);
            t.start();
            WeakNet.I.log("config", "代理启动 127.0.0.1:" + PROXY_PORT);
        } catch (Exception e) {
            WeakNet.I.log("error", "代理启动失败：" + e.getMessage());
        }
        // 网页控制台已下线：控制服务只提供 /api/*，界面在 App 原生 MainActivity
        ctrl = new CtrlServer(CTRL_PORT, proxy, this);
        Thread ct = new Thread(ctrl, "ctrl");
        ct.setDaemon(true);
        ct.start();
        // 环境共享：UDP 发现 + 共享端口都挂在这条常驻服务上，App 退到后台也能收推送
        ShareNet.bind(this);
        ShareNet.start();
        startForegroundCompat();
    }

    public int onStartCommand(Intent i, int flags, int startId) {
        // 不用 START_STICKY：进程被异常杀死（am crash）后内存 limitOn 已归零、代理若复活
        // 只会直通转发，通知却写「弱网模拟运行中」，属于假接管；下次由用户打开 App 显式启动。
        return TakeoverGuard.stickyRestartEnabled() ? START_STICKY : START_NOT_STICKY;
    }

    /** 本 App 的通知是否会在系统通知栏显示（minSdk 24 起 NotificationManager 即可查）。
     *  读异常时按 true 处理：宁可不弹补偿提示，也不误报权限被拒骚扰正常用户。 */
    public static boolean notificationsEnabled(Context ctx) {
        if (ctx == null || Build.VERSION.SDK_INT < 24) return true;
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            return nm != null && nm.areNotificationsEnabled();
        } catch (Exception e) {
            return true;
        }
    }

    public void onDestroy() {
        if (ctrl != null) ctrl.stop();
        ShareNet.stop();
        if (proxy != null) proxy.stop();
        WeakNet.I.abortAll();
        super.onDestroy();
    }

    private void startForegroundCompat() {
        Notification.Builder nb;
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "弱网模拟服务",
                    NotificationManager.IMPORTANCE_LOW);
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
            nb = new Notification.Builder(this, CHANNEL);
        } else {
            nb = new Notification.Builder(this);
        }
        Intent i = new Intent(this, MainActivity.class);
        // minSdk 24：FLAG_IMMUTABLE（API 23 引入）恒可用，不必再判版本
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent pi = PendingIntent.getActivity(this, 0, i, flags);
        nb.setContentTitle("WeakNet 弱网模拟运行中")
                .setContentText("代理 " + PROXY_PORT + " · 控制台 " + CTRL_PORT)
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentIntent(pi)
                .setOngoing(true);
        startForeground(1, nb.build());
    }
}
