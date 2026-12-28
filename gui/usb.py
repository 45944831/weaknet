# -*- coding: utf-8 -*-
"""USB 手机弱网面板（从主界面拆分的独立面板）

从 weaknet_gui.py 整段搬出（方法体与原文件逐字一致，只补了 import）。
App 通过多继承复用：面板之间不互相调用，只依赖引擎状态与主题层。
"""
import os
import queue
import threading

import tkinter as tk
from tkinter import ttk
from tkinter import filedialog
from tkinter import messagebox

import weaknet as W
import usb_phone as UP
import usb_autorestore as AR

from gui.theme import (ACCENT, BTN2, CARD, FONT, FONT_B, MUTED, OK, TEXT, WARN, center_popup)


# 接管生效期间常驻显示的拔线警告。手机端端口守护**不覆盖物理拔线**（真机实测：
# 守护留在 adbd 的 cgroup 里，USB 传输一断就被整组结束，手机会一直把流量发往
# 已无人监听的本机端口），所以必须在用户最容易犯错的地方一直提醒。
UNPLUG_WARN_TEXT = ("⚠ 拔线前请先点「断开」：物理拔线后手机会保留本机代理而断网，"
                    "插回 USB 后会自动尝试还原，也可点「断开」或手动清空手机代理。")


def wifi_manual_help(lan, port, lan_on):
    """Wi-Fi 手动代理说明：错误弹窗与卡片按钮共用同一份文案，避免两处漂移。"""
    ip = lan or "电脑的局域网 IP"
    head = ("手机连上与电脑同一个 Wi-Fi，在 WLAN 的代理里填：\n\n"
            "    %s:%d\n\n"
            "电脑局域网访问：%s\n" % (ip, port, "已开启" if lan_on else "未开启"))
    if lan_on:
        return head + ("\n步骤：\n"
                       "1. 手机「设置 → WLAN」长按当前网络 → 修改网络 → 代理「手动」\n"
                       "2. 主机名填上面的 IP，端口填 %d，保存\n"
                       "3. 测完把代理改回「无」\n\n"
                       "这条路径不做认证（Android 原生代理没有凭据输入口），"
                       "端口对整个网段开放，请只在可信任网络使用。" % port)
    return head + ("\n步骤：\n"
                   "1. 点本卡片右上角「Wi-Fi 手动代理」按钮（或顶栏「开启局域网访问」）\n"
                   "2. 手机「设置 → WLAN」长按当前网络 → 修改网络 → 代理「手动」\n"
                   "3. 主机名填上面的 IP，端口填 %d，保存\n"
                   "4. 测完把代理改回「无」，并关闭局域网访问\n\n"
                   "这条路径不做认证（Android 原生代理没有凭据输入口），"
                   "端口对整个网段开放，请只在可信任网络使用。" % port)


def _usb_res_state(res):
    res = res or {}
    return res.get("state") or ("restored" if res.get("ok") else "failed")


def _usb_collect_targets(devices, on, conn_serial, conn_port, fallback_serial,
                         prev_failed, pid, alive_fn, include_stale):
    """计算本次「断开 / 退出还原」要清理的 `(serial, port_or_None)` 有序去重列表。

    归属铁律：账本 `pid` 属于**另一个还活着的进程**的记录绝不动（可能是另一个
    正在运行的 WeakNet 窗口正在接管的手机）。
    - 主目标：正在接管的 `conn_serial` > 上次换机没清干净的 `prev_failed`
      > 下拉框 `fallback_serial`（保留手动清理残留时的原有用法）。
    - 额外目标（手动「断开」与退出都收）：账本里 `pid == 本进程 pid` 的其它记录
      （覆盖 `prev-cleanup pending` 先连上新机后旧机留下的账本、多设备本进程接管）。
    - 退出（`include_stale=True`）再额外收死进程/无 pid 的残留账本记录；设备当前
      不在线时 `UP.disconnect` 会按 pending/failed 如实保留记录，不会谎报已恢复。
    """
    targets, seen = [], set()

    def add(s, p):
        s = str(s) if s else ""
        if s and s not in seen:
            seen.add(s)
            targets.append((s, p))

    if on and conn_serial:
        add(conn_serial, conn_port)
    elif prev_failed and prev_failed[0]:
        add(prev_failed[0], prev_failed[1])
    elif fallback_serial:
        add(fallback_serial, None)

    devices = devices or {}
    for s in sorted(devices):
        rec = devices.get(s)
        if not isinstance(rec, dict):
            continue
        rpid = rec.get("pid")
        if rpid and rpid != pid:
            try:
                if alive_fn(rpid):
                    continue
            except Exception:
                # 判活异常时宁可不动这条记录，也不冒险误拆别的实例
                continue
        if rpid == pid or include_stale:
            add(s, rec.get("port"))
    return targets


def _usb_disconnect_sync(adb, targets, timeout=None):
    """对清单里的每台手机依次尽力清理：单台抛错不能中断后面几台。"""
    items = []
    for s, p in targets:
        try:
            if timeout is None:
                res = UP.disconnect(adb, s, p)
            else:
                res = UP.disconnect(adb, s, p, timeout=timeout)
        except Exception as e:
            res = {"ok": False, "state": "failed", "stage": "cleanup",
                   "msg": "%s: %s" % (type(e).__name__, e)}
        if not isinstance(res, dict):
            res = {"ok": False, "state": "failed",
                   "msg": "adb 返回了意外的结果：%r" % (res,)}
        items.append((s, p, res))
    return items


def _usb_cleanup_targets_for(obj, include_stale=False):
    try:
        devices = (UP.load_state() or {}).get("devices") or {}
    except Exception:
        devices = {}
    return _usb_collect_targets(
        devices, getattr(obj, "usb_on", False),
        getattr(obj, "usb_conn_serial", None),
        getattr(obj, "usb_conn_port", None),
        getattr(obj, "usb_serial", None),
        getattr(obj, "_usb_prev_failed", None),
        os.getpid(), UP._pid_alive, include_stale)


class UsbMixin:
    """Usb。仅供 App 多继承使用，不单独实例化。"""

    def _build_usb(self):
        # 内容可滚：小屏 + 系统字体放大时，这张卡会比右栏分配的还高
        # （字体行高变大、adb 长路径还会多换几行），不滚就只能把日志挤掉。
        # 右上角放「Wi-Fi 手动代理」入口：错误弹窗里提到这条退路，界面就得有
        # 看得见的按钮。放标题行不占卡片高度，滚动区被裁时依然在视野里。
        box, _ = self._card_x(self.col_right, "📱 USB 手机弱网",
                              scroll=True, grid_row=0,
                              action=("Wi-Fi 手动代理", self._usb_wifi_help))
        # 右栏按「日志优先」分高度时，要知道这张卡的内容到底需要多高。
        self._usb_body = box
        box.bind("<Configure>", self._right_reflow, add="+")
        self.usb_adb = None          # adb.exe 路径
        self.usb_devices = []        # 最近一次刷新拿到的可用设备
        self.usb_serial = None       # 下拉框当前选中的设备
        self.usb_on = False          # 手机代理是否已生效
        # 已接管的那台 + 用的端口。下拉框随时能改选中项，断开必须按这本账走，
        # 否则连上 A 之后选一下 B 再点「断开」，清的是 B，A 一直挂着代理。
        self.usb_conn_serial = None
        self.usb_conn_port = None
        # 换机时上一台没还原成功的 (serial, port)。失败路径会清 usb_on/槽位（不装作
        # 新机已接管），但必须单独记住这台没清干净的手机，否则随后点「断开」会去断
        # 下拉框里另一台，还报「已恢复直连」。
        self._usb_prev_failed = None
        self.usb_busy = False        # 有 adb 命令在跑，按钮先锁住

        row1 = tk.Frame(box, bg=CARD)
        row1.pack(fill="x")
        self.usb_dev = tk.StringVar()
        self.usb_combo = ttk.Combobox(row1, textvariable=self.usb_dev, font=FONT,
                                      width=20, state="readonly")
        self.usb_combo.pack(side="left", fill="x", expand=True)
        self.usb_combo.bind("<<ComboboxSelected>>", self._usb_pick)
        self.btn_usb_scan = tk.Button(row1, text="🔄 刷新设备", font=FONT, bg=BTN2,
                                      fg=TEXT, relief="flat", padx=8, pady=3,
                                      cursor="hand2", command=lambda: self.usb_refresh())
        self.btn_usb_scan.pack(side="left", padx=(6, 0))

        row2 = tk.Frame(box, bg=CARD)
        row2.pack(fill="x", pady=(8, 0))
        self.btn_usb_conn = tk.Button(row2, text="连接手机", font=FONT_B, bg=ACCENT,
                                      fg="white", relief="flat", padx=12, pady=4,
                                      cursor="hand2", command=self.usb_connect)
        self.btn_usb_conn.pack(side="left")
        self.btn_usb_cut = tk.Button(row2, text="断开", font=FONT, bg=BTN2, fg=TEXT,
                                     relief="flat", padx=12, pady=4, cursor="hand2",
                                     command=lambda: self.usb_disconnect("手动断开"))
        self.btn_usb_cut.pack(side="left", padx=(6, 0))
        self.btn_usb_adb = tk.Button(row2, text="选择 adb", font=FONT, bg=BTN2,
                                     fg=TEXT, relief="flat", padx=8, pady=4,
                                     cursor="hand2", command=self.usb_pick_adb)
        self.btn_usb_adb.pack(side="right")

        self.usb_state = tk.Label(box, text="未连接", font=FONT, bg=CARD, fg=MUTED,
                                  anchor="w", justify="left", wraplength=276)
        self.usb_state.pack(fill="x", pady=(8, 0))
        # 状态行会被刷新/报错等消息覆盖，拔线警告必须另起一行常驻显示，
        # 否则接管期间点一次「刷新设备」提醒就消失了。
        self.usb_unplug_warn = tk.Label(box, text="", font=FONT, bg=CARD, fg=WARN,
                                        anchor="w", justify="left", wraplength=276)
        self.usb_unplug_warn.pack(fill="x", pady=(3, 0))
        self.usb_adb_lab = tk.Label(box, text="", font=FONT, bg=CARD, fg=MUTED,
                                    anchor="w", justify="left", wraplength=276)
        self.usb_adb_lab.pack(fill="x", pady=(3, 0))
        self._usb_load_adb()
        # T10 方案 2：PC 侧后台轮询设备状态，接管记录在、设备重连就自动还原。
        # 回调只入队，由主线程 refresh() 取出去碰控件（tkinter 禁跨线程）。
        self.usb_auto_q = queue.Queue()
        self._usb_auto = AR.AutoRestorer(
            adb_fn=self._usb_adb_for_thread,
            on_done=lambda s, r: self.usb_auto_q.put((s, r)),
            log_fn=lambda m: W.log_event("usb", m),
            enabled_fn=lambda: not getattr(self, "_closing", False)
            and not getattr(self, "usb_busy", False))
        self._usb_auto.start()

    def _usb_adb_for_thread(self):
        """后台线程用的 adb 路径：不碰任何 Tk 控件。"""
        if self.usb_adb:
            return self.usb_adb
        try:
            saved = (W.load_settings() or {}).get("adb_path") or ""
        except Exception:
            saved = ""
        return UP.find_adb(saved)

    def _usb_load_adb(self):
        """按「用户选过的 → 环境变量 → PATH → 常见安装目录」找 adb.exe"""
        try:
            saved = (W.load_settings() or {}).get("adb_path") or ""
        except Exception:
            saved = ""
        adb = UP.find_adb(saved)
        self.usb_adb = adb
        if hasattr(self, "usb_adb_lab"):
            if adb:
                self.usb_adb_lab.config(text="adb：" + adb, fg=MUTED)
            else:
                self.usb_adb_lab.config(text="未找到 adb.exe —— 点「选择 adb」手动指定", fg=WARN)
        return adb

    def usb_pick_adb(self):
        p = filedialog.askopenfilename(
            title="选择 adb.exe（Android SDK 的 platform-tools 目录里）",
            filetypes=[("adb", "adb.exe"), ("可执行文件", "*.exe"), ("所有文件", "*.*")])
        if not p:
            return
        if not os.path.isfile(p):
            messagebox.showerror("选择 adb", "文件不存在：\n" + p)
            return
        try:
            d = W.load_settings() or {}
            d["adb_path"] = p
            saved = W.save_settings(d)
        except Exception as e:
            messagebox.showerror("选择 adb", "保存失败：%r" % e)
            return
        if not saved:
            messagebox.showerror("选择 adb", "保存失败：写不了 weaknet_settings.json")
            return
        self.usb_adb = p
        self.usb_adb_lab.config(text="adb：" + p, fg=MUTED)
        W.log_event("usb", "已指定 adb：" + p)
        self.usb_refresh(quiet=True)

    def usb_refresh(self, quiet=False):
        adb = self.usb_adb or self._usb_load_adb()
        if not adb:
            self._usb_state("未找到 adb.exe —— 点「选择 adb」指定它的位置。", WARN)
            if not quiet:
                messagebox.showerror(
                    "USB 手机弱网",
                    "找不到 adb.exe。\n\n请点「选择 adb」指定它的位置 —— 它通常在 "
                    "Android SDK 的 platform-tools 目录下。")
            return
        self._usb_state("正在读取设备列表…", MUTED)
        self._usb_run(lambda: UP.list_devices(adb),
                      lambda res: self._usb_on_devices(res, quiet))

    def _usb_on_devices(self, res, quiet=False):
        if "devices" not in res:
            err = res.get("msg") or res.get("error") or "未知错误"
            # 最常见的：adb server 起不来 / 被安全软件拦了
            self._usb_state("读取设备失败：" + err[:70], WARN)
            W.log_event("usb", "刷新设备失败：" + err[:150])
            if not quiet:
                messagebox.showerror("刷新设备", "adb devices 执行失败：\n\n" + err)
            return

        devs = res.get("devices") or []
        blocked = res.get("blocked") or []
        self.usb_devices = devs
        labels = [("%s  " % d["model"] if d["model"] else "") + d["serial"] for d in devs]
        self.usb_combo.configure(values=labels)

        serials = [d["serial"] for d in devs]
        if labels:
            if self.usb_serial in serials:
                self.usb_combo.current(serials.index(self.usb_serial))
            else:
                self.usb_serial = serials[0]
                self.usb_combo.current(0)
        else:
            self.usb_serial = None
            self.usb_combo.set("")

        stale, hot = self._usb_stale_hint(devs)
        if stale:
            W.log_event("usb", stale)
            # 只有一台在线残留时自动选中它：否则用户点「断开」清的是下拉框里
            # 那台正常的设备，残留那台还在断网。
            if len(hot) == 1 and hot[0] in serials:
                self.usb_serial = hot[0]
                self.usb_combo.current(serials.index(hot[0]))
        if blocked:
            b = blocked[0]
            self._usb_state("有 %d 台设备不可用：%s（%s）" % (len(blocked), b["serial"],
                                                            b["state"]), WARN)
            if not quiet:
                messagebox.showwarning(
                    "设备未授权",
                    "检测到设备 %s 的状态是 %s。\n\n请在手机上确认「允许 USB 调试」"
                    "（必要时先在开发者选项里撤销授权、重新插线），再点「🔄 刷新设备」。"
                    % (b["serial"], b["state"]))
        elif not devs:
            if stale:
                self._usb_state(stale, WARN)
            else:
                self._usb_state("没有检测到手机 —— 插好 USB 线（要能传数据）、打开"
                                "「开发者选项 → USB 调试」并允许本机调试后刷新。", MUTED)
            if not quiet:
                messagebox.showinfo(
                    "没有可用设备",
                    "adb 没列出可用设备。\n\n检查三件事：\n"
                    "1. USB 线能传数据（不是纯充电线）\n"
                    "2. 手机上「开发者选项 → USB 调试」已打开\n"
                    "3. 手机上已点过「允许 USB 调试」（本机）")
        elif stale:
            self._usb_state(stale, WARN)
        else:
            self._usb_state("已发现 %d 台设备，选一台点「连接手机」。" % len(devs), MUTED)
            W.log_event("usb", "刷新设备：发现 %d 台" % len(devs))

    def _usb_stale_hint(self, devs):
        """上次进程被强杀时留下的接管记录 —— 手机可能还指着已经死掉的端口。

        系统代理有 release_stale_sysproxy 在启动时还原，手机侧一直没有对应物：
        记录留在磁盘上、代理字段留在手机里，而 WeakNet 已经不在了。用户看到的
        只是「手机突然上不了网」，而且重启电脑也不一定好（adb server 活着时反向
        映射还在，手机侧监听看着是通的）。

        T10 方案 2 落地后，后台 `usb_autorestore.AutoRestorer` 会在设备在线 /
        重连时自动还原这些残留（绝不碰其它存活实例的记录）；这里仍给出提示，
        方便用户了解现场或手动点「断开」处理。

        返回 (提示文案, 在线残留的 serial 列表)。
        """
        try:
            stale = UP.stale_serials()
        except Exception:
            return "", []
        if not stale:
            return "", []
        online = set(d["serial"] for d in (devs or []))
        hot = [s for s, _r in stale if s in online]
        cold = [s for s, _r in stale if s not in online]
        parts = []
        if hot:
            parts.append("检测到上次未清理的接管：%s（手机可能仍指向已关闭的端口），"
                         "正在自动还原；也可选中它点「断开」清理。" % "、".join(hot))
        if cold:
            parts.append("上次接管过 %s，但那台设备现在没连上；插回后会自动还原，"
                         "也可点「断开」清理。" % "、".join(cold))
        return " ".join(parts), hot

    def _usb_pick(self, _event=None):
        i = self.usb_combo.current()
        if 0 <= i < len(self.usb_devices):
            self.usb_serial = self.usb_devices[i]["serial"]

    def usb_connect(self):
        adb = self.usb_adb or self._usb_load_adb()
        if not adb:
            messagebox.showerror("连接手机", "找不到 adb.exe，请先点「选择 adb」指定它。")
            return
        if not self.usb_serial:
            self._usb_state("还没选设备 —— 先点「🔄 刷新设备」。", WARN)
            messagebox.showinfo("连接手机", "还没选设备。\n\n先点「🔄 刷新设备」，"
                                            "再从下拉框里选一台。")
            return
        serial, port = self.usb_serial, W.G.proxy_port
        if self.usb_on and self.usb_conn_serial:
            prev = (self.usb_conn_serial, self.usb_conn_port)
        else:
            prev = getattr(self, "_usb_prev_failed", None) or (None, None)
        self._usb_state("正在连接 %s …" % serial, MUTED)

        def job():
            # 换机 / 换端口前先把上一台还原：账本记的是「已接管的那台」，不是下拉框
            # 当前选项。不这么做的话，旧机、旧端口的映射都会留到拔线为止。
            # 上一台没还原成功就不能往下走 —— 否则用户会同时有两台手机指着本机代理，
            # 而界面只记得后一台，先那台再也清不掉。
            # 上次 prev-cleanup failed 留下的 _usb_prev_failed 同样先重试还原。
            warn = ""
            prev_cleared = False
            if prev[0]:
                try:
                    r = UP.disconnect(adb, prev[0], prev[1] or port)
                except Exception as e:
                    r = {"state": "failed", "msg": "%s: %s" % (type(e).__name__, e)}
                if r.get("state") == "failed":
                    return {"ok": False, "stage": "prev-cleanup",
                            "prev_serial": prev[0], "prev_port": prev[1] or port,
                            "msg": ("上一台手机（%s）没能还原：%s\n\n"
                                    "请点「断开」重试清理这台手机（若已拔线请先插回），"
                                    "确认它已恢复直连后再连接新设备。"
                                    % (prev[0], r.get("msg") or "未知错误"))}
                prev_cleared = True
                if r.get("state") == "pending":
                    warn = ("上一台（%s）无法回读确认，插回后请再点一次「断开」。"
                            % prev[0])
            res = UP.connect(adb, serial, port)
            if prev_cleared and isinstance(res, dict):
                res["prev_cleared"] = True
            if warn and res.get("ok"):
                res["warn"] = warn
            return res

        self._usb_run(job, lambda res: self._usb_on_connect(res, serial, port))

    def _usb_on_connect(self, res, serial=None, port=None):
        serial = serial or self.usb_serial or "（未知设备）"
        port = port or W.G.proxy_port
        self.usb_on = False                  # 连接前可能刚把上一台断开了
        self.usb_conn_serial = None
        self.usb_conn_port = None
        if not res.get("ok"):
            stage = res.get("stage", "")
            msg = res.get("msg", "未知错误")
            if stage == "prev-cleanup":
                ps = res.get("prev_serial")
                self._usb_prev_failed = (ps, res.get("prev_port") or port) if ps else None
            elif res.get("prev_cleared"):
                # 上一台已经还原成功、只是新机后续阶段失败：A 的待清标记可以销掉
                self._usb_prev_failed = None
            if stage in ("settings", "verify"):
                # connect() 内部已经回滚过了（映射 + 代理字段），这里不再重复清理，
                # 否则会把「刚还原好的原代理」又清一遍
                title = "手机拒绝了代理设置"
                body = ("写入失败：\n\n" + msg + "\n\n" + self._usb_alt_help(port))
            elif stage == "prev-cleanup":
                title = "上一台手机未还原"
                body = msg
            elif stage == "preflight":
                title = "读不到手机状态"
                body = msg + "\n\n请确认 USB 线仍然连着、手机没有锁屏断开，然后重试。"
            elif stage == "reverse":
                title = "端口映射失败"
                body = (msg + "\n\n请确认：手机已允许 USB 调试、USB 线能传数据"
                              "（不是纯充电线）、且没被其它程序占用 adb。")
            else:
                title = "连接手机失败"
                body = msg
            self._usb_state("连接失败（%s）" % (stage or "adb"), WARN)
            W.log_event("usb", "USB 手机连接失败（%s）：%s" % (stage, msg[:150]))
            # 失败路径也要同步按钮与拔线警告：接管位已经清掉了，警告不能留在界面上
            self._usb_sync_btns()
            # 关窗过程中不能再弹模态框：窗口马上销毁，没人点它，进程会一直挂着
            if not self._closing:
                messagebox.showerror(title, body)
            return

        self.usb_on = True
        self.usb_conn_serial = res.get("serial") or serial
        self.usb_conn_port = port
        self._usb_prev_failed = None
        W.log_event("usb", "USB 手机已接管：%s → %s" % (serial, res.get("proxy")))
        if res.get("warn"):
            W.log_event("usb", res["warn"])
        if res.get("watch"):
            W.log_event("usb", "已装端口守护：USB 仍连接但反向端口消失时（如映射被单独移除）"
                               "手机会在几秒内自行还原代理")
            W.log_event("usb", "注意：物理拔线不在守护范围内 —— 守护随 adb 会话被系统结束，"
                               "拔线后手机仍保留本机代理，会上不了网；请先点「断开」再拔线。"
                               "若已拔线，PC 侧会在插回 USB 后自动尝试还原，也可点「断开」"
                               "或手动清空手机代理")
        else:
            W.log_event("usb", "端口守护未装上（%s）：反向端口消失或拔线后手机仍指向本地代理，需插回清理"
                        % (res.get("watch_msg") or "未知原因"))
        if not res.get("persisted", True):
            W.log_event("usb", "接管记录未能落盘：本次进程内仍可还原，重启后将退回「清空代理」")
        restore_to = (res.get("restore_to") or "").strip()
        if W.G.limit_on:
            self._usb_state("已接管 %s → %s" % (serial, res.get("proxy")), OK)
        else:
            self._usb_state("已接管 %s → %s，但限速未开启（当前等同直连）"
                            % (serial, res.get("proxy")), WARN)
            W.log_event("usb", "提示：限速未开启，手机流量只是经过代理，还没施加弱网")
        if restore_to:
            W.log_event("usb", "断开时将还原手机原代理：%s" % restore_to)
        self._usb_sync_btns()

    def _usb_alt_help(self, port):
        """写不进全局设置时的替代途径。这条限制很常见，说明白比只报个错有用得多。"""
        lan = W.G.lan_ip or "电脑的局域网 IP"
        return ("这是 Android 的 ROM 限制：adb 不能改写全局设置"
                "（需要 WRITE_SECURE_SETTINGS 权限），国产 ROM 上尤其常见。\n\n"
                "可以试试这几条：\n"
                "1. 手机「开发者选项」里打开「USB 调试（安全设置）」或"
                "「禁止权限监控」，拔插 USB 后重试\n"
                "2. 手机已 root：先执行 adb root 再连\n"
                "3. 改用 Wi-Fi 手动代理：点本卡片右上角「Wi-Fi 手动代理」按钮，"
                "按说明在 WLAN 的代理里填 %s:%d（电脑这边要先开「开启局域网访问」）\n"
                "4. 或在手机上安装 WeakNet.apk —— VpnService 直接接管整机流量，"
                "不需要这些权限" % (lan, port))

    def _usb_wifi_help(self):
        """打开 Wi-Fi 手动代理说明窗，并可直接开启/关闭局域网访问。"""
        lan = W.G.lan_ip or "电脑的局域网 IP"
        port = W.G.proxy_port
        lan_on = W.G.proxy_host != "127.0.0.1"
        win = tk.Toplevel(self.root)
        win.title("Wi-Fi 手动代理")
        win.transient(self.root)
        win.resizable(False, False)
        tk.Label(win, text=wifi_manual_help(lan, port, lan_on), justify="left",
                 anchor="w", wraplength=420).pack(padx=16, pady=(14, 8))
        bar = tk.Frame(win)
        bar.pack(fill="x", padx=16, pady=(0, 14))

        def toggle_and_close():
            win.destroy()
            self.toggle_lan()

        tk.Button(bar, text="关闭局域网访问" if lan_on else "开启局域网访问",
                  font=FONT, bg=BTN2, fg=TEXT, relief="flat", padx=10, pady=4,
                  cursor="hand2", command=toggle_and_close).pack(side="left")
        tk.Button(bar, text="关闭", font=FONT, bg=BTN2, fg=TEXT, relief="flat",
                  padx=10, pady=4, cursor="hand2",
                  command=win.destroy).pack(side="right")
        center_popup(win, self.root)

    def _usb_cleanup_targets(self, include_stale=False):
        return _usb_cleanup_targets_for(self, include_stale=include_stale)

    def usb_disconnect(self, reason="", wait=False):
        """还原手机直连（含本进程其它未清干净的账本设备）。wait=True 时同步跑。"""
        targets = _usb_cleanup_targets_for(self, include_stale=False)
        if not targets:
            return
        adb = self.usb_adb or self._usb_load_adb()
        if not adb:
            # adb 都没了就清不掉，只能让用户自己动手 —— 这时候必须说清楚，
            # 否则用户会以为已经还原了
            self._usb_state("adb 不见了，无法自动还原！请手动检查手机代理。", WARN)
            W.log_event("usb", "找不到 adb.exe，无法自动还原手机代理")
            # 关窗时没机会让人点确认框，弹出来就是永远关不掉
            if not getattr(self, "_closing", False):
                messagebox.showwarning(
                    "无法还原手机", "找不到 adb.exe，没法自动清除手机上的代理。\n\n"
                    "请手动在手机上执行：\n"
                    "  设置 → 开发者选项 → 撤销 USB 调试授权\n"
                    "或在 WLAN 里把代理改回「无」，否则手机会一直上不了网。")
            return

        def done(box):
            items = (box or {}).get("items")
            if items is None:
                msg = (box or {}).get("msg") or "没有返回结果"
                items = [(s, p, {"ok": False, "state": "failed", "msg": msg})
                         for s, p in targets]
            self._usb_apply_results(items, reason, modal=True)

        if wait:
            done({"items": _usb_disconnect_sync(adb, targets, timeout=8)})
        else:
            # _usb_run 约定后台返回 dict，批量结果放在 "items" 键里传回主线程
            self._usb_run(lambda: {"items": _usb_disconnect_sync(adb, targets)},
                          done)

    def _usb_apply_results(self, items, reason="", modal=True):
        """汇总 1~N 台手机的还原结果：只有全部确认恢复才报「恢复直连」。"""
        items = list(items or [])
        if not items:
            return
        if len(items) == 1:
            s, _p, res = items[0]
            self._usb_on_disconnect(res, reason, modal=modal, serial=s)
            return

        prefix = (reason + "：") if reason else ""
        restored, pending, failed = [], [], []
        for s, p, res in items:
            st = _usb_res_state(res)
            if st == "restored":
                restored.append(s)
            elif st == "pending":
                pending.append(s)
            else:
                failed.append((s, p, res.get("msg") or "未知错误"))
            W.log_event("usb", "%s[%s] %s" % (prefix, s, res.get("msg") or st))

        # 当前槽位对应的那台若没还原失败，清掉槽位标志；否则保留「已接管」不骗人
        old_conn = getattr(self, "usb_conn_serial", None)
        if not any(s == old_conn for s, _p, _m in failed):
            self.usb_on = False
            self.usb_conn_serial = None
            self.usb_conn_port = None

        prev_failed = getattr(self, "_usb_prev_failed", None)
        if failed:
            fs, fp, _fm = failed[0]
            if prev_failed and prev_failed[0] not in restored and prev_failed[0] not in pending:
                self._usb_prev_failed = prev_failed
            else:
                self._usb_prev_failed = (fs, fp)
        else:
            self._usb_prev_failed = None

        if not failed and not pending:
            self._usb_state("已断开，手机恢复直连", MUTED)
            W.log_event("usb", prefix + "已断开全部手机代理（%s）" % "、".join(restored))
        elif not failed:
            self._usb_state(
                "部分手机已下发还原，但无法回读确认（%s）——插回后请再点一次「断开」"
                % "、".join(pending), WARN)
            W.log_event("usb", prefix + "部分手机还原待确认：" + "、".join(pending))
        else:
            bad_txt = "、".join("%s（%s）" % (s, m[:30]) for s, _p, m in failed)
            ok_txt = "、".join(restored + pending)
            text = "还原手机失败（%s）——请手动检查手机代理！" % bad_txt
            if ok_txt:
                text += "（已处理：%s）" % ok_txt
            self._usb_state(text, WARN)
            W.log_event("usb", prefix + text)
            if modal and not getattr(self, "_closing", False):
                detail = "\n".join("  · %s：%s" % (s, m) for s, _p, m in failed)
                messagebox.showwarning(
                    "还原手机失败",
                    "以下手机没能自动清除代理（可能仍断网）：\n" + detail +
                    ("\n\n已恢复直连/原代理：%s" % ok_txt if ok_txt else "") +
                    "\n\n请手动处理，否则手机可能上不了网：\n"
                    "  手机「设置 → WLAN」把代理改回「无」，或\n"
                    "  adb shell settings put global http_proxy :0")
        self._usb_sync_btns()

    def _usb_on_disconnect(self, res, reason="", modal=True, serial=""):
        prefix = (reason + "：") if reason else ""
        state = res.get("state") or ("restored" if res.get("ok") else "failed")
        if state in ("restored", "pending"):
            self._usb_prev_failed = None
        if state == "restored":
            self.usb_on = False
            self.usb_conn_serial = None
            self.usb_conn_port = None
            self._usb_state("已断开，手机恢复直连", MUTED)
            W.log_event("usb", prefix + "已断开手机代理，恢复直连")
        elif state == "pending":
            # 命令下发了但读不回来（手机多半已经拔掉）：不能报「已恢复」，
            # 也不能报「失败」—— 如实说「待重连确认」，并把记录留着
            self.usb_on = False
            self.usb_conn_serial = None
            self.usb_conn_port = None
            self._usb_state("已下发还原，但无法回读确认（手机可能已断开）——插回后请再点一次「断开」",
                            WARN)
            W.log_event("usb", prefix + "手机还原结果待重连确认：" + (res.get("msg") or ""))
        else:
            msg = res.get("msg") or "未知错误"
            head = "还原手机失败（%s）：" % serial if serial else "还原手机失败："
            self._usb_state(head + msg[:70] + "（请手动检查手机代理！）", WARN)
            W.log_event("usb", prefix + head + msg[:150])
            if modal and not getattr(self, "_closing", False):
                messagebox.showwarning(
                    "还原手机失败",
                    "没能自动清除手机上的代理：\n\n" + msg +
                    "\n\n请手动处理，否则手机可能上不了网：\n"
                    "  手机「设置 → WLAN」把代理改回「无」，或\n"
                    # 只 delete 在 MIUI 上不够：系统会把代理镜像进当前 Wi-Fi 的网络
                    # 配置，删全局行清不掉那一份 —— 必须写 :0 让它同步一次
                    "  adb shell settings put global http_proxy :0")
        self._usb_sync_btns()

    def _usb_run(self, fn, done):
        """把 adb 命令丢到后台线程。结果进队列，由主线程的 refresh() 取。"""
        if self.usb_busy:
            return
        self.usb_busy = True
        self._usb_sync_btns()

        def worker():
            try:
                res = fn()
                if not isinstance(res, dict):
                    res = {"ok": False, "msg": "adb 返回了意外的结果：%r" % (res,)}
            except Exception as e:
                res = {"ok": False, "stage": "adb",
                       "msg": "%s: %s" % (type(e).__name__, e)}
            try:
                self.usb_q.put((res, done))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _usb_pump(self):
        """主线程里取出后台 adb 的结果（tkinter 只能在主线程碰控件）"""
        try:
            while True:
                res, done = self.usb_q.get_nowait()
                self.usb_busy = False
                self._usb_sync_btns()
                if done is not None:
                    done(res)
        except queue.Empty:
            pass
        except Exception as e:
            W.log("USB 回调异常：%r" % e)

    def _usb_pump_auto(self):
        """主线程取出后台自动还原的结果，刷新状态行与事件环（不弹模态框）。"""
        try:
            while True:
                serial, res = self.usb_auto_q.get_nowait()
                self._usb_on_auto_restore(serial, res)
        except queue.Empty:
            return          # 队列取空是正常收尾，不是异常
        except Exception as e:
            W.log("USB 自动还原回调异常：%r" % e)

    def _usb_on_auto_restore(self, serial, res):
        state = _usb_res_state(res)
        if state == "restored":
            if getattr(self, "usb_conn_serial", None) == serial:
                self.usb_on = False
                self.usb_conn_serial = None
                self.usb_conn_port = None
            if (getattr(self, "_usb_prev_failed", None) or (None,))[0] == serial:
                self._usb_prev_failed = None
            self._usb_state("设备 %s 已重连，已自动还原手机代理" % serial, MUTED)
            self._usb_sync_btns()
        elif state == "pending":
            self._usb_state("设备 %s 已重连，还原已下发但无法回读确认；"
                            "请点「断开」重试" % serial, WARN)
            self._usb_sync_btns()
        else:
            self._usb_state("设备 %s 已重连，自动还原失败：%s"
                            % (serial, (res.get("msg") or "未知错误")[:40]), WARN)
            self._usb_sync_btns()

    def _usb_state(self, text, color=MUTED):
        try:
            self.usb_state.config(text=text, fg=color)
        except Exception:
            pass

    def _usb_sync_btns(self):
        try:
            busy = self.usb_busy
        except Exception:
            return
        for name in ("btn_usb_scan", "btn_usb_conn", "btn_usb_cut", "btn_usb_adb"):
            btn = getattr(self, name, None)
            if btn is not None:
                self._set(btn, state="disabled" if busy else "normal")
        conn = getattr(self, "btn_usb_conn", None)
        if conn is not None:
            self._set(conn, text="连接中…" if busy else
                      ("重新连接" if self.usb_on else "连接手机"))
        self._usb_sync_warn()

    def _usb_sync_warn(self):
        """拔线警告跟「接管中或仍有未还原干净的上一台」走，都清干净了才清空。"""
        lab = getattr(self, "usb_unplug_warn", None)
        if lab is None:
            return
        try:
            active = getattr(self, "usb_on", False) or bool(getattr(self, "_usb_prev_failed", None))
            lab.config(text=UNPLUG_WARN_TEXT if active else "")
        except Exception as e:
            W.log("拔线警告刷新失败：%r" % e)

    def _usb_restore_on_close(self, reason="退出程序", budget=10.0):
        """退出时还原手机：后台跑、最多等 budget 秒，绝不弹模态框。

        adb 服务重启/拔线后，一串 adb 命令可能各卡到超时；同步跑完再销毁
        窗口，用户看到的就是「点了关闭进程也不消失」。
        多设备账本里属于本进程（或已死进程残留、非其它存活实例）的设备一并尽力
        清理；某台清不掉只写状态与日志，不弹窗也不谎称全部恢复。
        """
        targets = _usb_cleanup_targets_for(self, include_stale=True)
        if not targets:
            return
        adb = self.usb_adb or self._usb_load_adb()
        if not adb:
            self._usb_state("adb 不见了，无法自动还原！请手动检查手机代理。", WARN)
            W.log_event("usb", "退出：找不到 adb.exe，未能自动还原手机代理")
            return
        try:
            bval = max(0.2, float(budget))
        except (TypeError, ValueError):
            bval = 10.0
        per_timeout = 4.0 if len(targets) == 1 else max(0.5, min(4.0, (bval - 0.5) / len(targets)))
        box = {}

        def job():
            box["items"] = _usb_disconnect_sync(adb, targets, timeout=per_timeout)

        th = threading.Thread(target=job, daemon=True)
        th.start()
        th.join(bval)
        if th.is_alive():
            W.log_event("usb", "退出：还原手机超过 %.0f 秒未完成，先退出；"
                        "若手机仍上不了网，请插回后点「断开」" % bval)
            return
        items = box.get("items") or [
            (targets[0][0], targets[0][1], {"ok": False, "state": "failed", "msg": "没有返回结果"})]
        self._usb_apply_results(items, reason, modal=False)

