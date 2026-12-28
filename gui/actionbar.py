# -*- coding: utf-8 -*-
"""日志 / 报告 / 运行开关（从 weaknet_gui.py 拆分的独立面板）

从 `weaknet_gui.py` 的 App 类整段搬出（方法体与原文件逐字一致，只补了 import）。
App 通过多继承复用：面板之间通过 self.X() 互调，MRO 负责解析，不依赖模块级状态。
"""
import tkinter as tk
from tkinter import messagebox
import sys
import time
import weaknet as W
from gui.theme import CARD, LINE, TEXT, FIELD, _scrollbar

class ActionBarMixin:
    """日志 / 报告 / 运行开关。仅供 App 多继承使用，不单独实例化。"""

    def _build_log(self):
        # 标题右侧挂「导出报告」：日志只是流水账，开发要的是能读的结论。
        # 点一下把当前状态快照渲染成 Markdown 落成文件（见 export_report）。
        box = self._card_x(self.col_right, "事件日志", expand=True,
                           action=("导出报告", self.export_report), grid_row=1)[0]
        wrap = tk.Frame(box, bg=CARD)
        wrap.pack(fill="both", expand=True)
        # 右栏一整列都给它，所以不写死行数，跟着窗口高度长。
        # 用 Text 而不是 Listbox：Listbox 不能换行，长日志只能被截掉右半截，
        # 也没有横向滚动可拖，等于永远看不全。
        self.logbox = tk.Text(wrap, font=("Consolas", 9), bg=FIELD,
                              # height 只作**请求高度**：默认 1 行时，空间一紧
                              # pack 会把它压到 1px；给 5 行才有底气跟右栏抢空间。
                              # 实际高度仍由 expand 跟着卡片长（大屏上不设上限）。
                              height=5,
                              fg=TEXT, relief="flat", highlightthickness=1,
                              highlightbackground=LINE, bd=0,
                              wrap="char",          # 中文没有空格，按字符换行才不会溢出
                              spacing1=1, spacing3=2, padx=6, pady=4,
                              takefocus=0, cursor="arrow")
        sb = _scrollbar(wrap, command=self.logbox.yview)
        self.logbox.configure(yscrollcommand=sb.set)
        self.logbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # 只读：不许编辑，但允许选中复制
        self.logbox.configure(state="disabled")

    def toggle_sysproxy(self):
        if sys.platform != "win32":
            messagebox.showinfo("提示", "一键接管仅支持 Windows（其它系统请在系统设置里填代理）。")
            return
        # 判断依据是「本实例有没有接管」，不是「系统代理开没开」：
        # 用户本来就开着公司代理时，用后者会一进一出就把公司代理关掉。
        cur = W.sysproxy_owned()
        ok = W.set_sysproxy(not cur)
        if ok:
            W.log_event("config", "已" + ("开启" if not cur else "解除") + "本机流量接管（系统代理）")
            if cur:                       # 刚解除接管：手机那边也一并还原
                self.usb_disconnect("解除接管")
        else:
            messagebox.showerror(
                "失败",
                "修改系统代理失败。\n\n"
                "常见原因有两个：\n"
                "1. 权限不足 —— 以管理员身份重新运行本程序\n"
                "2. 系统代理被组策略或安全软件锁定 —— 打开"
                "「Internet 选项 → 连接 → 局域网设置」，"
                "看能否手动勾选「使用代理服务器」")
        self.refresh_header()

    def toggle_tun(self):
        """整机接管（Windows TUN / WinDivert）开关。

        与系统代理是两条独立的接管路径：TUN 在 IP 层按包接管 IPv4 的
        TCP/UDP/ICMP，不需要把系统代理指向本机；开启后代理层自动直通，
        避免同一份流量被削弱两次。不可用时把原因原样告诉用户（非管理员 /
        缺驱动），代理模式照常可用。
        """
        if sys.platform != "win32":
            messagebox.showinfo("提示", "整机接管（TUN）仅支持 Windows；"
                                      "其它系统请在系统设置里填代理。")
            return
        cur = W.tun_is_active()
        res = W.tun_disable() if cur else W.tun_enable()
        if not res.get("ok"):
            messagebox.showerror(
                "失败",
                "整机接管（TUN）开启失败。\n\n" + (res.get("reason") or "未知原因"))
        self.refresh_header()

    def toggle_lan(self):
        """局域网访问开关。

        绑 0.0.0.0 等于把代理端口暴露给整个网段，开启前确认一次。
        这里刻意不做代理层鉴权：Android 原生 Wi-Fi 代理设置只有主机名、
        端口、绕过列表，没有凭据输入口，一旦要求 Proxy-Authorization，
        「手机 Wi-Fi 直连」这条路就彻底不可用。
        """
        if W.G.proxy_host == "127.0.0.1":
            ip = W.G.lan_ip or "本机局域网 IP"
            port = W.G.proxy_port
            if not messagebox.askyesno(
                    "开启局域网访问",
                    "开启后，本机代理端口会对同一网段的设备开放。\n\n"
                    "同一网络下的其它设备可直接把 HTTP 代理指向：\n\n"
                    "    %s:%d\n\n"
                    "请只在可信任的网络（家里 / 公司内网）使用。\n\n"
                    "是否继续？" % (ip, port)):
                return
            # restart_proxy 返回**实际**监听地址；失败时它会把旧监听恢复并抛错，
            # _run 返回 None。不按返回值判断的话，绑失败也会提示「已开启」，
            # 而界面上显示的是新地址、实际只有旧地址可用。
            # 用户在上面的弹窗里确认「开启局域网访问」后才有这一句
            got = self._run(W.restart_proxy("0.0.0.0"))   # nosec B104
            self.refresh_header()
            # 回读比较，确认真的绑到了全网段
            if got != "0.0.0.0":   # nosec B104
                W.log_event("error", "局域网监听开启失败，仍保持 %s" % (W.G.proxy_host,))
                return
            W.log_event("config", "代理监听切换为 0.0.0.0（同网段可访问）")
            messagebox.showinfo("局域网访问已开启",
                                "被测设备的 HTTP 代理填：\n\n    %s:%d"
                                % (ip, port))
        else:
            got = self._run(W.restart_proxy("127.0.0.1"))
            self.refresh_header()
            if got != "127.0.0.1":
                W.log_event("error", "切回仅本机失败，仍保持 %s" % (W.G.proxy_host,))
                return
            W.log_event("config", "代理监听切换为 127.0.0.1（仅本机）")

    # 开启限速时对「本机没被接管」的提示只弹一次：用户明确选了「先不接管」
    # 之后，同一轮里反复开关限速不该再追问。关掉限速或真正接管后重置。
    def _maybe_prompt_takeover(self):
        """开启限速后，若本机流量还没进隧道，问一句要不要一键接管。

        背景（2026-12-21 实测）：「▶开启限速」只把弱网参数灌进引擎，对经过
        8888 端口的流量生效；「一键接管本机流量」才把系统代理指向 8888。
        这是两个独立按钮，而接管按钮被收在默认折叠的「连接与本机设置」里。
        用户点了显眼的限速开关却看不到任何「你还没接管」的提示，以为工具坏了
        —— 日志里 19:21 那次会话就是只有限速、没有接管。

        两条防线避免误伤：
        1. 判据用 sysproxy_owned（本实例有没有接管），不是 sysproxy_enabled
           （别人开的公司代理也算开），否则会提示用户去关掉自己的代理。
        2. 只问不擅自写：确认后走现成的 toggle_sysproxy()，它失败时本就有
           可操作提示；取消则限速照常开，不打扰只测手机/局域网的用户。
        TUN 已接管或已提示过（本轮用户选了不接管）时都不再问。
        """
        if getattr(self, "_takeover_prompted", False):
            return
        try:
            already = W.sysproxy_owned() or W.sysproxy_owned_by_this_process() \
                or W.tun_is_active()
        except Exception:
            # 查询失败不该挡住限速本身：宁可不提示，也不能开不了限速
            return
        if already:
            return
        # 只问这一次；用户选「否」后本轮不再追问
        self._takeover_prompted = True
        proxy = "%s:%d" % (W.G.proxy_host, W.G.proxy_port)
        msg = ("弱网参数已开启，但本机流量还没进来 —— 现在测网页/下载不会变慢。\n\n"
               "要让本机流量经过弱网，需要把系统代理指向 %s。\n\n"
               "是否现在一键接管本机流量？\n"
               "（选「否」则限速仍开着，可用于只测 USB 手机或局域网设备；"
               "接管后会在顶部显示，退出时自动还原）" % proxy)
        if messagebox.askyesno("本机流量尚未接管", msg):
            self.toggle_sysproxy()

    def toggle_run(self):
        """开启 / 关闭限速。关闭不是丢场景：preset_key 保留，再开就复原。"""
        want = not W.G.limit_on
        self._run(W.set_limit(want))
        W.log_event("config", "开启限速" if want else "停止限速，恢复直连")
        if want:
            # 限速开了却没接管 = 本机一点变化都没有，这里补一句引导（见方法注释）
            self._maybe_prompt_takeover()
        else:
            # 关掉限速后手机上的代理就没意义了，留着只会让人以为手机坏了 —— 顺手还原
            self.usb_disconnect("停止限速")
            # 下一轮重新开启时允许再问一次
            self._takeover_prompted = False
        self.load_current()
        self.refresh()

    def stop_all(self):
        """保留旧入口名：等价于关掉限速总开关"""
        self._run(W.set_limit(False))
        W.log_event("config", "停止限速，恢复直连")
        self.usb_disconnect("停止限速")
        self.load_current()
        self.refresh()

    def on_close(self):
        if self._closing:
            return
        self._closing = True
        _auto = getattr(self, "_usb_auto", None)
        if _auto is not None:
            try:
                _auto.stop()
            except Exception as e:
                W.log("退出时停止 USB 自动还原轮询失败：%r" % e)
        waiting = getattr(self, "_engine_wait", None)
        if waiting is not None:
            ready, pending = waiting
            pending.cancel()
            ready.set(True)
        try:
            self.close_share()          # 先关二级窗口：它上面挂着定时刷新，别等主窗销毁才取消
            self.close_preset_notes()   # 场景说明只是只读参考，直接关掉即可
            self.close_param_note()     # 单个参数的「！」小窗同理
            self.close_combo_editor()   # 组合编辑器可能还开着（没保存的内容随之丢弃）
            self.close_shortcuts()      # 快捷键说明窗
            # 配置模板窗（测试替身未必带这个 mixin，缺方法就跳过）
            _close_tpl = getattr(self, "close_config_tpl", None)
            if _close_tpl is not None:
                _close_tpl()
            # 规则/曲线窗（测试替身未必带这两个 mixin，缺方法就跳过）
            for _closer in ("close_rules", "close_chart"):
                _fn = getattr(self, _closer, None)
                if _fn is not None:
                    _fn()
            try:
                # 刚点「连接」就关窗：先让在途 adb 操作落地（最多 3 秒），
                # 否则可能在进程退出后才把代理写进手机，没人再清
                deadline = time.monotonic() + 3.0
                while self.usb_busy and time.monotonic() < deadline:
                    self._usb_pump()
                    time.sleep(0.05)
                self._usb_pump()
            except Exception as e:
                W.log("退出时收尾 USB 操作失败：%r" % e)
            # 手机上还挂着代理就退出 = 手机直接断网，用户根本想不到是这边造成的。
            # 还原放到后台线程并限时等待：adb 卡住时同步跑会让窗口关不掉。
            # 除了正在接管（usb_on），换机没清干净（_usb_prev_failed）或槽位还在时
            # 也要走退出还原，否则 A 没还原成功、usb_on=False 时点关闭就再没人管 A。
            if (getattr(self, "usb_on", False) or getattr(self, "usb_conn_serial", None)
                    or getattr(self, "_usb_prev_failed", None)):
                try:
                    self._usb_restore_on_close("退出程序")
                except Exception as e:
                    W.log("退出时还原手机失败：%r" % e)
            try:
                # 只还原「自己接管的那份」。用户自己的代理开着时退出，不动注册表。
                # 判据用「记录是不是本进程写的」而不是「注册表是否完全等于我们
                # 写的值」：用户中途改过一个字段时后者会变 False，但配置仍是我们
                # 接管的，不还原就把他留在死端口上。_sysproxy_release 本身是逐
                # 字段的，只会还原仍等于我们写入值的字段，不会覆盖别人的改动。
                # 先认「本进程是否拥有接管」：字段相等对另一个实例同样成立，
                # 只用字段比较会让第二个窗口退出时拆掉第一个实例的接管（复审 02）。
                if W.G.sysproxy_on or W.sysproxy_owned_by_this_process():
                    W.set_sysproxy(False)
                    W.log_event("config", "退出：已解除本机流量接管")
            except Exception:
                pass
            try:
                # 整机接管（TUN）退出时必须关掉：WinDivert 句柄随进程退出也会
                # 释放，但显式关闭能保证日志与 atexit 顺序一致，且不再有包被拦。
                if W.tun_is_active():
                    W.tun_disable()
                    W.log_event("config", "退出：已关闭整机接管（TUN）")
            except Exception:
                pass
        finally:
            try:
                # 撤掉定时刷新再销毁窗口：否则 after 回调会在控件已销毁后触发，
                # 在控制台里刷一行 invalid command name（窗口版看不到，但一样是错）
                if getattr(self, "_after_id", None):
                    self.root.after_cancel(self._after_id)
            except Exception:
                pass
            try:
                self.loop.call_soon_threadsafe(self.loop.stop)
            except Exception:
                pass
            try:
                self.root.destroy()
            finally:
                # 日志是攒批落盘的：不在这里冲一次，最后几秒（含退出还原结果）会丢
                try:
                    W.flush_logs()
                except Exception:
                    pass
