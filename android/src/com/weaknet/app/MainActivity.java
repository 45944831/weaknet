package com.weaknet.app;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.net.VpnService;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/**
 * 主界面（原生 UI，取代原来的内嵌网页控制台）：
 *   顶栏（标题 + 「⚙ 设置」按钮） + 状态卡 + 一键接管按钮 + 三块内容面板。
 *
 * 顶栏固定不滚，下面的整体滚动：状态卡 + **总开关一行**（**开始 / 停止弱网测试** 与
 * **「指定程序…」并排**）+ 来自 {@link MainPanels} 的「🎯 测试环境」
 * 「⭐ 我的场景与组合」（场景 / 组合用标签切换）「📋 事件日志」——
 * 这些都是日常高频操作，为了选个场景或开关限速还要先开一层浮层纯属多余。
 *
 * 「接管流量」与「施加限速」原来是两个按钮，实际是一件事的两半：不接管，限速根本落不到
 * App 上；不限速，接管了也只是白跑一趟。所以合并成一个总开关——**开 = 接管并限速（开始
 * 弱网测试），关 = 断开接管（停止弱网测试，网络立刻恢复正常）**。
 *
 * 「这次测谁」（接管范围）与这个总开关是同一层的两个决定，所以「指定程序…」
 * 直接和它并排，勾选界面放在 {@link ScopeSheet} 里。
 *
 * 「⚙ 设置」浮层里只剩**限速飘窗**这一项（见 {@link SettingsSheet}）。
 *
 * 网页控制台下线后，HTTP 服务只剩 /api/* 供脚本调用。
 */
public class MainActivity extends Activity {
    static final int REQ_VPN = 1001;
    static final int REQ_OVERLAY = 1002;

    private Button btn;
    private Button btnScope;
    /** 授权 VPN（系统弹窗）回来后才补上「开启限速」这一步 */
    private boolean pendingLimit = false;
    private TextView labScope;
    private TextView status;
    private TextView tip;
    /** 通知权限被拒时的常驻补偿提示条（点击直达系统通知设置；正常授权时 GONE 不占空间） */
    private TextView notifyPermBanner;
    private SettingsSheet sheet;
    private ScopeSheet scope;
    private MainPanels panels;
    private final Handler handler = new Handler();
    /**
     * 状态卡 / 总开关跟着 WeakNet 的即时通知刷新。
     *
     * 悬浮窗上的 ⇄切场景、⏸暂停/恢复都不在 Activity 里，它们走
     * WeakNet.fireUiChange() 推即时刷新。原先只有飘窗自己和 MainPanels 的
     * 标签注册了 watcher，主界面的状态卡与「开始/停止」按钮没注册，结果
     * 「在悬浮窗停了弱网，回到 App 状态却没变」。这里把 updateStatus 挂上去：
     * fireUiChange 已经 post 到主线程，view 访问安全。
     */
    private final Runnable uiWatcher = new Runnable() {
        public void run() {
            updateStatus();
        }
    };

    /** Android 13(API 33)+：前台服务通知需要 POST_NOTIFICATIONS 才能显示。
     *  没授权时服务仍能跑，但通知栏空着，容易被误判成「没开启成功」。 */
    private void requestNotificationPermission() {
        try {
            if (Build.VERSION.SDK_INT < 33) return;
            if (checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                    == android.content.pm.PackageManager.PERMISSION_GRANTED) {
                return;
            }
            requestPermissions(
                    new String[]{"android.permission.POST_NOTIFICATIONS"}, 11);
        } catch (Exception e) {
            WeakNet.I.log("notify", "请求通知权限失败：" + e);
        }
    }

    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // 方向策略（见 applyOrientationPolicy）：手机锁竖版（旧行为不变），
        // 平板 / 折叠屏内屏放开。Manifest 仍声明 portrait，这里运行时覆盖。
        applyOrientationPolicy(null);

        // 自定义场景与弱网组合都落在同一个 SharedPreferences：先把上下文备好，
        // 免得服务还没起来时读到的列表是空的
        MyPresets.bind(this);
        MyCombos.bind(this);
        DraftStore.bind(this);
        DraftStore.restore();

        // targetSdk 33 起，前台服务通知也要 POST_NOTIFICATIONS 授权。
        // 不请求不会崩，但通知栏没有「正在模拟弱网」，用户会以为没生效。
        requestNotificationPermission();

        // 控制台（同时提供可选的 HTTP 代理通道）
        Intent console = new Intent(this, NetService.class);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(console);
        else startService(console);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);

        // ---- 顶栏：标题 + 设置按钮（设置界面放在程序顶部，点它弹出悬浮二级界面）----
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(0xFFF4F6FA);
        bar.setPadding(dp(14), dp(10), dp(14), dp(10));

        TextView title = new TextView(this);
        title.setText("⚡ WeakNet");
        title.setTextSize(16);
        title.setTextColor(0xFF1F2430);
        title.setTypeface(null, Typeface.BOLD);
        bar.addView(title, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        Button btnSet = new Button(this);
        btnSet.setText("⚙ 设置");
        btnSet.setContentDescription("打开设置");
        btnSet.setAllCaps(false);
        btnSet.setTextSize(13);
        btnSet.setTextColor(0xFF2F6FED);
        btnSet.setBackground(box(Color.WHITE, 0xFFD7DEEA, 8));
        btnSet.setPadding(dp(14), dp(6), dp(14), dp(6));
        btnSet.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                openSettings();
            }
        });
        bar.addView(btnSet);
        root.addView(bar);

        // ---- 顶栏之下整体滚动（顶栏固定，不在滚动区内）----
        ScrollView sv = new ScrollView(this);
        sv.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        sv.addView(content);
        root.addView(sv);

        // ---- 状态卡（只读概览；改设置请走「⚙ 设置」）----
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(box(0xFFF7F9FC, 0xFFE3E8EF, 12));
        status = new TextView(this);
        status.setTextColor(0xFF4A5260);
        status.setTextSize(13);
        status.setPadding(dp(12), dp(10), dp(12), dp(10));
        card.addView(status);
        LinearLayout.LayoutParams lpCard = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lpCard.setMargins(dp(14), dp(14), dp(14), dp(10));
        content.addView(card, lpCard);

        // ---- 通知权限被拒补偿提示（常驻可点，不弹窗轰炸；授权正常时 GONE）----
        // 前台服务 isForeground=true 不代表通知栏看得见：权限被拒时系统直接 Suppressing，
        // 用户看不到「正在接管流量」，容易误判没生效或以为没在测。给一条看得见的入口。
        notifyPermBanner = new TextView(this);
        notifyPermBanner.setTextSize(12);
        notifyPermBanner.setTextColor(0xFF8A4B00);
        notifyPermBanner.setPadding(dp(12), dp(10), dp(12), dp(10));
        notifyPermBanner.setBackground(box(0xFFFFF4E5, 0xFFF2C48D, 8));
        notifyPermBanner.setContentDescription("通知权限未开启补偿提示，点击去开启通知");
        notifyPermBanner.setVisibility(View.GONE);
        notifyPermBanner.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                openNotificationSettings();
            }
        });
        LinearLayout.LayoutParams lpNotify = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lpNotify.setMargins(dp(14), 0, dp(14), dp(8));
        content.addView(notifyPermBanner, lpNotify);

        // ---- 总开关一行：[开始 / 停止弱网测试] + [指定程序…] ----
        // 接管与限速合成一个动作：开=接管并按当前场景限速；关=断开接管，网络立刻恢复。
        // 「这次测谁」和「测不测」是同一层的两个决定，并排放，别让后者藏在浮层里。
        LinearLayout takeRow = new LinearLayout(this);
        takeRow.setOrientation(LinearLayout.HORIZONTAL);
        takeRow.setGravity(Gravity.CENTER_VERTICAL);

        btn = new Button(this);
        btn.setAllCaps(false);
        btn.setContentDescription("开始或停止弱网测试");
        btn.setTextSize(15);
        btn.setTextColor(Color.WHITE);
        btn.setPadding(dp(12), dp(13), dp(12), dp(13));
        btn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                toggleTest();
            }
        });
        takeRow.addView(btn, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        btnScope = new Button(this);
        btnScope.setAllCaps(false);
        btnScope.setContentDescription("指定接管哪些程序");
        btnScope.setTextSize(13);
        btnScope.setText("指定程序…");
        btnScope.setPadding(dp(12), dp(13), dp(12), dp(13));
        btnScope.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                openScope();
            }
        });
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sp.setMargins(dp(8), 0, 0, 0);
        takeRow.addView(btnScope, sp);

        LinearLayout.LayoutParams lpBtn = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lpBtn.setMargins(dp(14), 0, dp(14), dp(4));
        content.addView(takeRow, lpBtn);

        labScope = new TextView(this);
        labScope.setTextSize(11);
        labScope.setTextColor(0xFF8A94A6);
        labScope.setPadding(dp(14), 0, dp(14), dp(8));
        content.addView(labScope);

        tip = new TextView(this);
        tip.setTextColor(Color.GRAY);
        tip.setTextSize(11);
        tip.setPadding(dp(14), dp(2), dp(14), dp(10));
        tip.setText("选好场景按总开关就开始测；停止会断开接管、网络立刻恢复正常。"
                + "右上角「⚙ 设置」只管限速飘窗。");
        content.addView(tip);

        // ---- 三块内容面板：测试环境 / 我的自定义 / 事件日志 ----
        panels = new MainPanels(this);
        panels.build(content);
        // 悬浮窗/控制台/共享面板的操作会 fireUiChange，主界面状态卡与总开关要跟着刷
        WeakNet.I.addUiWatcher(uiWatcher);

        setContentView(root);

        updateStatus();
        // 启动时不自动接管：接管与限速是一体的，只能由用户点总开关触发。
        // 早期版本会在这里 requestVpn(false) 自动接管，结果是刚打开 App 就已经把
        // 流量拽进通道（状态栏挂着 VPN 图标，却什么都没限），与「手动启动才生效」相悖。
        // 真机测试用：adb 安装的 debuggable 包可用 --es update_api <url> 临时替换
        // 检查接口；正式包必须忽略这个 extra，否则任意外部 App 都能用显式 Intent
        // 把更新检查指向假服务器（MainActivity 是 exported 的）。
        String apiOverride = getIntent() == null ? null : getIntent().getStringExtra("update_api");
        boolean debuggable = (getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        if (apiOverride != null) {
            if (debuggable) {
                UpdateCheck.setApiOverride(apiOverride);
            } else {
                WeakNet.I.log("config", "忽略 update_api：仅 debuggable 构建允许替换检查接口");
            }
        }

        // 本次启动唯一的一次版本检查：设置界面只读结果，运行中不再联网复查。
        // 后台线程 + 失败静默，不阻塞启动、不弹错；结果晚到时由设置界面的
        // sync()（主界面 3 秒状态循环）自动补渲染，无需额外回调。
        UpdateCheck.check(this, null);

        startStatusLoop();
    }

    private void openSettings() {
        suspendFloat();
        if (sheet == null) sheet = new SettingsSheet(this);
        sheet.show();
    }

    /** 「指定程序…」：接管范围（哪些 App 进弱网），二级界面里勾选 */
    private void openScope() {
        suspendFloat();
        if (scope == null) scope = new ScopeSheet(this);
        scope.show();
    }

    // ---- 限速飘窗是 SYSTEM_ALERT_WINDOW，会盖在二级界面上方把点击吃掉 ----
    // 表现：弱网测试中打开「指定程序」，模式按钮（接管一切 / 仅选中的）点不动，
    // 因为飘窗的矩形正好压在弹窗上半部分。所以弹窗期间先收起来，关掉再放回去。
    private boolean floatWasShown = false;

    /** 打开二级界面前调用：记下飘窗状态并收起 */
    void suspendFloat() {
        if (FloatWindow.isShown()) {
            floatWasShown = true;
            FloatWindow.get(this).hide();
        }
    }

    /** 二级界面关掉后调用：原来显示着就放回去 */
    void restoreFloat() {
        if (!floatWasShown) return;
        floatWasShown = false;
        if (FloatWindow.canOverlay(this)) FloatWindow.get(this).show();
    }

    /** 二级界面里改完范围后要延迟再看一次状态（重建 tun 需要一点时间） */
    Handler getHandler() {
        return handler;
    }

    /**
     * 申请 VPN 授权并接管（免手动配置代理）。
     * @param userInitiated true=用户点了接管按钮；false=App 启动时的自动接管。
     *   只有「自动接管」才需要尊重上次的停止意图；用户主动点按钮时必须放行，
     *   否则停止一次后就再也启不来了。
     */
    private void requestVpn(boolean userInitiated) {
        requestVpn(userInitiated, false);
    }

    /**
     * @param silent true = 尚未授权时不弹系统授权框（悄悄放弃）。
     *   切场景后的自动接管用它：用户只是换个场景，不该被系统弹窗打断；
     *   真要接管时他会自己点总开关，那时再弹。
     */
    private void requestVpn(boolean userInitiated, boolean silent) {
        if (VpnNetService.active) {
            updateStatus();
            return;
        }
        if (!userInitiated && VpnNetService.userStopped) {   // 自动接管：用户刚点过停止，不要自作主张
            updateStatus();
            return;
        }
        Intent prepare = null;
        try {
            prepare = VpnService.prepare(this);
        } catch (Exception e) {
            prepare = null;
        }
        if (prepare != null) {
            if (silent) {
                updateStatus();
                return;
            }
            startActivityForResult(prepare, REQ_VPN);
        } else {
            startVpn();
        }
    }

    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_OVERLAY) {
            if (FloatWindow.canOverlay(this)) {
                FloatWindow.get(this).show();
                Toast.makeText(this, "已获得悬浮窗权限，飘窗已显示", Toast.LENGTH_SHORT).show();
            }
            updateStatus();
            return;
        }
        if (requestCode == REQ_VPN) {
            if (resultCode == RESULT_OK) {
                startVpn();          // pendingLimit 由 startVpn 接着处理
            } else {
                pendingLimit = false;
                Toast.makeText(this, "未授权 VPN，弱网不会作用于本机 App", Toast.LENGTH_SHORT).show();
            }
        }
    }

    private void startVpn() {
        Intent i = new Intent(this, VpnNetService.class);
        i.setAction(VpnNetService.ACTION_START);   // 显式启动意图：服务据此清除 userStopped
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(i);
        else startService(i);
        handler.postDelayed(new Runnable() {
            public void run() {
                updateStatus();
            }
        }, 800);
        // 已经授权过时不会走 onActivityResult，pendingLimit 必须在这里消费掉，
        // 否则表现就是「点了开始，流量接管了却一点没变慢」
        if (pendingLimit) {
            pendingLimit = false;
            handler.postDelayed(new Runnable() {
                public void run() {
                    applyLimitOn();
                }
            }, 900);
        }
    }

    /** 是否正在弱网测试：既接管了流量、又施加了限速，缺一个都不算在测 */
    private boolean testing() {
        return VpnNetService.active && WeakNet.I.limitOn;
    }

    /** 打开环境共享浮层（组合卡片上的「🔗 共享」按钮走这里） */
    void openShareSheet() {
        if (panels != null) panels.openShare();
    }

    /** 状态刷新：主界面 + 设置弹窗（若打开着）一起更新 */
    void updateStatus() {
        boolean on = VpnNetService.active;
        boolean lim = WeakNet.I.limitOn;
        Profile p = WeakNet.I.profile;
        String scope = scopeText();
        // 未启动时 profile 还是直连（选场景不会灌进引擎），所以「已选哪一支」要按
        // presetKey 找，直接显示 p.name 会永远显示「直连（不限制）」
        String scene = sceneName();
        if (on && lim && WeakNet.I.paused) {
            // 暂停时 limitOn 仍为真，但参数已撤到直连、连接按住不动。
            // 不说清楚，用户从悬浮窗点暂停回来看见「进行中」会以为没生效。
            status.setText("弱网测试已暂停 · " + scene + "\n点悬浮窗「▶」恢复，接着刚才的进度继续\n已接管流量（" + scope + "）");
        } else if (on && lim) {
            status.setText("弱网测试进行中 · " + p.name + "\n" + p.summary() + "\n已接管流量（" + scope + "）");
        } else if (on) {
            status.setText("已接管流量，但未开始弱网测试\n按上面的按钮开始（已选：" + scene + "）");
        } else {
            status.setText("未接管 · 按「▶ 开始弱网测试」开始\n已选场景：" + scene);
        }
        syncTestBtn();
        syncScope();
        syncNotifyPermBanner();
        if (sheet != null) sheet.sync();
        if (panels != null) panels.sync();
    }

    /** 通知权限补偿提示条显隐与文案同步（由 updateStatus 驱动：onCreate/3s 轮询/watcher/onResume 全覆盖） */
    private void syncNotifyPermBanner() {
        if (notifyPermBanner == null) return;
        boolean enabled = NetService.notificationsEnabled(this);
        if (!TakeoverGuard.shouldShowNotifPermBanner(Build.VERSION.SDK_INT, enabled)) {
            if (notifyPermBanner.getVisibility() != View.GONE) notifyPermBanner.setVisibility(View.GONE);
            return;
        }
        notifyPermBanner.setText(TakeoverGuard.notifPermBannerText(VpnNetService.active && WeakNet.I.limitOn));
        if (notifyPermBanner.getVisibility() != View.VISIBLE) notifyPermBanner.setVisibility(View.VISIBLE);
    }

    /** 点击补偿提示条：跳到本 App 的系统通知设置页（API 26+ 专用页，24~25 走应用详情页） */
    private void openNotificationSettings() {
        try {
            Intent it;
            if (Build.VERSION.SDK_INT >= 26) {
                it = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
                it.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
            } else {
                it = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName()));
            }
            startActivity(it);
        } catch (Exception e) {
            try {
                startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName())));
            } catch (Exception e2) {
                Toast.makeText(this, "请手动到「系统设置 → 应用 → WeakNet → 通知」开启通知权限",
                        Toast.LENGTH_LONG).show();
            }
        }
    }

    protected void onResume() {
        super.onResume();
        // 从系统通知设置返回时立即刷新：用户刚把通知打开，补偿提示条应当场收起
        updateStatus();
    }

    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        // 首次启动的 POST_NOTIFICATIONS 弹窗结果回来后立即决定是否显示补偿提示
        updateStatus();
    }

    /** 当前「选中」的场景名（没开始时 profile 仍是直连，得按 presetKey 反查） */
    private String sceneName() {
        String key = WeakNet.I.presetKey;
        if (key == null) return "直连";
        if (key.startsWith("u:")) {
            MyPresets.Item it = MyPresets.find(key.substring(2));
            return it != null ? it.name : "自定义";
        }
        String s = Profile.shortOf(key);
        return s.length() > 0 ? s : key;
    }

    /** 当前接管范围的一句话简述，供状态卡复用 */
    private String scopeText() {
        String m = WeakNet.I.scopeMode;
        int n = WeakNet.I.scopePkgs.size();
        if ("only".equals(m)) return "仅 " + n + " 个 App";
        if ("exclude".equals(m)) return "排除 " + n + " 个 App";
        return "全部 App";
    }

    /** 「指定程序…」按钮与其下方一行说明：显示当前生效的接管范围 */
    private void syncScope() {
        if (btnScope == null || labScope == null) return;
        String m = WeakNet.I.scopeMode;
        int n = WeakNet.I.scopePkgs.size();
        boolean all = !"only".equals(m) && !"exclude".equals(m);
        if (all) {
            btnScope.setText("指定程序…");
            labScope.setText("范围：全部 App（点「指定程序…」改成只测某几个 / 排除某几个）");
        } else if ("only".equals(m)) {
            btnScope.setText("指定程序（仅 " + n + " 个）");
            labScope.setText("范围：仅名单内的 " + n + " 个 App 进弱网，其余完全不受影响");
        } else {
            btnScope.setText("指定程序（排除 " + n + " 个）");
            labScope.setText("范围：名单内的 " + n + " 个 App 不受影响，其余都进弱网");
        }
        btnScope.setTextColor(all ? 0xFF2F3F52 : 0xFF7A4FF3);
        btnScope.setBackground(box(all ? 0xFFF1F4FA : 0xFFF3EFFF,
                all ? 0xFFD7DEEA : 0xFFD9CBFB, 10));
    }

    /** 总开关按钮的文字与配色跟着实时状态走 */
    private void syncTestBtn() {
        if (btn == null) return;
        boolean on = testing();
        boolean paused = on && WeakNet.I.paused;
        // 暂停时 limitOn 仍为真，若照常显示「⏹ 停止弱网测试」，用户从悬浮窗点了
        // ⏸ 回来会以为没暂停。按钮改成橙色「已暂停」一眼可辨；点这里始终是「停止」
        // （stopTest），恢复要回悬浮窗点 ▶ —— 文案把「停止」写在动作位、把「恢复」
        // 写在括号提示里，用户不会再把橙色按钮误当成「继续」。
        btn.setText(paused ? "⏹ 已暂停 · 停止测试（恢复用悬浮窗 ▶）"
                : (on ? "⏹ 停止弱网测试" : "▶ 开始弱网测试"));
        btn.setTextColor(Color.WHITE);
        int color = paused ? 0xFFF5A623 : (on ? 0xFFE5484D : 0xFF2F6FED);
        btn.setBackground(box(color, color, 10));
    }

    /** 总开关：开 = 接管并按当前场景限速；关 = 断开接管，网络恢复 */
    private void toggleTest() {
        if (testing()) stopTest();
        else startTest();
    }

    private void startTest() {
        pendingLimit = true;
        if (!VpnNetService.active) {
            requestVpn(true);      // 授权回来（onActivityResult）再补 applyLimitOn
        } else {
            pendingLimit = false;
            applyLimitOn();
        }
    }

    /** 施加限速：按当前 presetKey 复原场景；没有就用最后一次生效的场景 */
    private void applyLimitOn() {
        // 与控制接口 /api/run 共用同一套解析（resolveEnableRestore）：明确选择
        // 「直连」时尊重本次选择，不再被 lastProfile 覆盖（复审 08）。
        Profile restore = WeakNet.I.resolveEnableRestore(profileOf(WeakNet.I.presetKey));
        if (restore == null) {
            try {
                restore = Profile.build("direct");
            } catch (Exception e) {
                restore = new Profile();
            }
        }
        WeakNet.I.setLimitOn(true, restore);
        // 选中的是弱网组合时，它不是一支静态场景：交给播放序列按 steps 逐段推进
        boolean combo = WeakNet.I.resumeIfCombo();
        WeakNet.I.log("config", combo ? "开始播放组合：" + WeakNet.I.comboProgress()
                : "开始弱网测试：" + restore.name);
        Toast.makeText(this, combo
                        ? ("已开始播放组合：" + WeakNet.I.comboProgress())
                        : ("已开始弱网测试：" + restore.name),
                Toast.LENGTH_SHORT).show();
        updateStatus();
        // 开了限速但没接管（例：授权被拒）时说清楚，免得以为在测其实没生效
        handler.postDelayed(new Runnable() {
            public void run() {
                if (WeakNet.I.limitOn && !VpnNetService.active) {
                    Toast.makeText(MainActivity.this,
                            "流量未被接管，弱网不会生效——请重新点「▶ 开始弱网测试」并允许 VPN",
                            Toast.LENGTH_LONG).show();
                }
            }
        }, 1500);
    }

    /** 停止：先撤掉限速再断开接管，网络立刻恢复；场景保留，再开直接复原 */
    private void stopTest() {
        WeakNet.I.setLimitOn(false, null);
        WeakNet.I.log("config", "停止弱网测试（场景保留：" + WeakNet.I.presetKey + "）");
        VpnNetService.stop(this);
        Toast.makeText(this, "已停止弱网测试，网络恢复正常", Toast.LENGTH_SHORT).show();
        updateStatus();
        handler.postDelayed(new Runnable() {
            public void run() {
                updateStatus();
            }
        }, 900);
    }

    /**
     * key → Profile：内置预设名或 u:<id> 形式的自定义场景。
     *
     * 组合（c:<id>）这里故意返回 null：它不是一支静态场景，没有「一个」Profile 可以代表，
     * 真正的生效由 {@link WeakNet#resumeIfCombo} 按 steps 逐段推进（见 applyLimitOn）。
     */
    private static Profile profileOf(String key) {
        if (key == null) return null;
        if (key.startsWith("u:")) {
            MyPresets.Item it = MyPresets.find(key.substring(2));
            return it == null ? null : it.profile;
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

    private void startStatusLoop() {
        handler.postDelayed(new Runnable() {
            public void run() {
                if (!isFinishing()) {
                    updateStatus();
                    handler.postDelayed(this, 3000);
                }
            }
        }, 3000);
    }

    protected void onDestroy() {
        WeakNet.I.removeUiWatcher(uiWatcher);   // 别让回调打到已销毁的 Activity
        if (panels != null) panels.close();
        if (scope != null) scope.close();
        if (sheet != null) sheet.close();
        super.onDestroy();
    }

    /**
     * 方向策略：紧凑屏（sw<600dp）锁定竖版 —— 全部手机都在这一档，旧行为不变，
     * 同时覆盖部分厂商 ROM 忽略 manifest 声明 / 横屏状态下冷启动的情况。
     *
     * ≥600dp（平板、折叠屏内屏 750~900dp）不再锁定：Android 12L 起系统对
     * 大屏上的方向锁定本来就会 letterbox（Adaptive App Quality 红线），
     * Android 16/17 更是直接忽略锁定参数 —— 与其被动吃兼容模式，不如显式
     * 放开。界面是纵向滚动布局，横屏 / 近方形下照常可用；弹层宽度已由
     * Ui.sheetWindowWidth 封顶居中，网格列数由 Ui.columns 自适应。
     */
    private void applyOrientationPolicy(Configuration cfg) {
        if (cfg == null) cfg = getResources().getConfiguration();
        boolean largeScreen = cfg.smallestScreenWidthDp >= Ui.WSC_MEDIUM_DP;
        setRequestedOrientation(largeScreen
                ? ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
                : ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
    }

    /** 折叠屏开合 / 平板旋转都会走到这里：按当前 sw 档位重套方向策略 */
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        applyOrientationPolicy(newConfig);
    }

    public void onBackPressed() {
        // 说明浮层是 Dialog，正常会自己吃掉返回键；这里兜一道底，
        // 免得将来改成不可取消时，返回键直接把整个界面退到后台
        if (panels != null && panels.notesShowing()) {
            panels.closeNotes();
            return;
        }
        // 参数说明浮层叠在参数编辑浮层上面，先收最上面那一层
        if (panels != null && panels.paramShowing()) {
            panels.closeParam();
            return;
        }
        if (panels != null && panels.shareShowing()) {
            panels.closeShare();            // 共享浮层开着时，返回先收起它
            return;
        }
        if (scope != null && scope.isShowing()) {
            scope.close();                  // 「指定程序」浮层同理
            return;
        }
        if (sheet != null && sheet.isShowing()) {
            sheet.close();                  // 设置浮层开着时同理
            return;
        }
        moveTaskToBack(true);
    }

    private GradientDrawable box(int fill, int stroke, int radiusDp) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setStroke(1, stroke);
        g.setCornerRadius(dp(radiusDp));
        return g;
    }

    private int dp(int v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v,
                getResources().getDisplayMetrics());
    }
}
