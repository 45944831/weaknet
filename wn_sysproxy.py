"""System-proxy ownership, recovery and registry transactions."""
import json
import os
import sys
import time
from pathlib import Path
import wn_preset
from wn_base import log
from wn_scope import log_event
from wn_state import G
from wn_ports import can_bind
from wn_store import atomic_json

SYSPROXY_STATE_NAME = "weaknet_sysproxy.json"
SYSPROXY_LOCK_NAME = "weaknet_sysproxy.lock"
# 接管要动的字段全集。AutoConfigURL / AutoDetect 看着与我们无关，其实是致命的：
# WinINET 用 INTERNET_OPEN_TYPE_PRECONFIG 开会话时（Chrome / Edge / .NET 默认都是），
# 解析顺序是「先自动配置（PAC）→ 再自动检测（WPAD）→ 最后才是静态代理」。
# 只写 ProxyServer 而不中和这两个，企业网里 PAC 一到手就把流量接管回去，
# 界面显示「已接管」、实际一点弱网都没加 —— 静默失效，比报错难查得多。
SYSPROXY_REGS = ("ProxyEnable", "ProxyServer", "ProxyOverride",
                 "AutoConfigURL", "AutoDetect")
# 这组是「路由决策」字段：它们决定系统最终走不走我们写的 ProxyServer。
# 一旦 ProxyServer 被别人改走，说明整套代理配置已经易主，这组字段不能再还原 ——
# 否则会把别人「PAC 已关」的静态代理重新变成「PAC 优先」，等于让他的配置失效。
SYSPROXY_ROUTE_REGS = ("ProxyEnable", "AutoConfigURL", "AutoDetect")
SYSPROXY_OVERRIDE = "localhost;127.*;<local>"
_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


def _sysproxy_sidecar(name):
    """接管记账 / 锁文件的位置（与自定义场景、设置同一套候选目录）"""
    try:
        return wn_preset._preset_files()[0].with_name(name)
    except Exception:
        return Path(name)


def _reg_snapshot(k, names):
    """读一组注册表值 → {name: [值, 类型]}；字段不存在记 None。

    「不存在」与「存在但为空串」必须分开记：还原时前者要 DeleteValue，后者
    要写回空串。混成一种就会给用户凭空造出一个原本不存在的代理配置。
    """
    import winreg
    out = {}
    for n in names:
        try:
            v, t = winreg.QueryValueEx(k, n)
            out[n] = [v, int(t)]
        except OSError:
            out[n] = None
    return out


def _reg_current(names=SYSPROXY_REGS):
    """当前注册表快照；打不开键返回 None（与「全是空」区分开）。"""
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH)
    except Exception:
        return None
    try:
        return _reg_snapshot(k, names)
    finally:
        try:
            winreg.CloseKey(k)
        except Exception:
            pass


def _reg_same(a, b, name):
    """两个快照在同一字段上是否完全一致（值 + 类型；不存在 == 不存在）。"""
    va = (a or {}).get(name)
    vb = (b or {}).get(name)
    if va is None or vb is None:
        return va is None and vb is None
    try:
        return str(va[0]) == str(vb[0]) and int(va[1]) == int(vb[1])
    except (TypeError, ValueError, IndexError):
        return False


def _reg_same_after_refresh(a, b, name):
    """回读比较，额外兼容 WinINET 自管字段 AutoDetect。

    `_notify_proxy_changed()` 刷新设置后，Windows 会把刚写进去的 AutoDetect
    直接删掉（本机实测 REG_DWORD 0 与 REG_SZ "0" 都会被删）。缺失等价于
    「未开启 WPAD 自动检测」，就是我们写入 0 想达到的效果。若仍按逐字段
    全等判定：接管的自检会回滚整套配置（api/sysproxy 永远返回 ok=false），
    解除时也认不出「这个字段其实是我们关掉的」，用户的原值反而丢掉。
    """
    if (name == "AutoDetect" and (a or {}).get(name) is None
            and (b or {}).get(name) is not None):
        return True
    return _reg_same(a, b, name)


def _notify_proxy_changed():
    """通知系统立即重新读取代理设置（两个 InternetSetOption 都是必需的）"""
    try:
        import ctypes
        ctypes.windll.wininet.InternetSetOptionW(0, 39, 0, 0)  # SETTINGS_CHANGED
        ctypes.windll.wininet.InternetSetOptionW(0, 37, 0, 0)  # REFRESH
    except Exception:
        pass


def _sysproxy_state_read():
    """读接管记账；不存在 / 损坏 / 版本不认 一律当没有记录。"""
    try:
        with open(_sysproxy_sidecar(SYSPROXY_STATE_NAME), "r", encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        return None
    if not isinstance(st, dict) or st.get("version") != 1:
        return None
    if not isinstance(st.get("written"), dict) or not isinstance(st.get("prev"), dict):
        return None
    return st


def _sysproxy_state_write(st):
    """原子写记账（tmp + replace）：强杀时最多丢新记录，不会留半截 JSON。"""
    p = _sysproxy_sidecar(SYSPROXY_STATE_NAME)
    try:
        atomic_json(p, st)
        return True
    except Exception as e:
        log("[WeakNet] 系统代理接管记录写入失败：%r" % (e,))
        return False


def _sysproxy_state_clear():
    try:
        _sysproxy_sidecar(SYSPROXY_STATE_NAME).unlink()
    except Exception:
        pass


def _pid_alive(pid):
    """进程是否还活着。

    Windows 上**不能**用 os.kill(pid, 0)：CPython 会走到 TerminateProcess，
    等于把「检查」变成「击杀」。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        # 句柄在 64 位上是 8 字节：不声明 restype 会被截成 32 位 int，
        # 高 32 位丢失后 GetExitCodeProcess 失败 → 活进程被误判成已死，
        # 多实例互斥锁形同虚设（另一个实例的接管会被当残留还原掉）。
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k.CloseHandle.restype = ctypes.c_int
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        k.GetExitCodeProcess.restype = ctypes.c_int
        k.GetExitCodeProcess.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.c_ulong)]
        h = k.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259          # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    except Exception:
        return False


def _sysproxy_lock_acquire():
    """用户级锁：同一用户同一时刻只允许一个实例接管系统代理。

    两个实例各自备份、各自还原时，后还原的会把先还原的结果再改一遍，最终留下
    一个指向已退出实例端口的代理 —— 表现为整机断网，且看不出是谁造成的。
    """
    p = _sysproxy_sidecar(SYSPROXY_LOCK_NAME)
    try:
        if p.exists():
            try:
                pid = int((p.read_text(encoding="utf-8") or "0").strip() or 0)
            except Exception:
                pid = 0
            if pid and pid != os.getpid() and _pid_alive(pid):
                log("[WeakNet] 系统代理已由另一个 WeakNet 实例（pid %d）接管，本次不改注册表" % pid)
                return False
        if p.parent and not p.parent.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except Exception as e:
        # 锁写不了不该让主功能瘫掉：退化到「无锁接管」，进程内还原仍然有效
        log("[WeakNet] 系统代理接管锁不可用（继续尝试接管）：%r" % (e,))
        return True


def _sysproxy_lock_release():
    p = _sysproxy_sidecar(SYSPROXY_LOCK_NAME)
    try:
        if not p.exists():
            return
        try:
            pid = int((p.read_text(encoding="utf-8") or "0").strip() or 0)
        except Exception:
            pid = 0
        # pid 已死 = 上次强杀留下的锁。留着它虽然会被下次接管覆盖，但恢复流程
        # 结束时仍应清干净：现场检查（崩溃探针）要求「还原后不留锁」。
        if pid in (0, os.getpid()) or not _pid_alive(pid):
            p.unlink()
    except Exception:
        pass


def sysproxy_enabled():
    """系统代理当前是否开启 —— **不管是谁开的**。

    这个值只适合展示「本机代理状态」。要判断「是不是本工具在接管」，用
    sysproxy_owned()。两者混成一个，就会出现：公司代理本来开着 → 界面显示
    「已接管」→ 用户点一下解除 → 公司代理被关掉。
    """
    if sys.platform != "win32":
        return False
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH)
        try:
            v, _ = winreg.QueryValueEx(k, "ProxyEnable")
        finally:
            winreg.CloseKey(k)
        return bool(v)
    except Exception:
        return False


def _sysproxy_owned_written():
    """本实例写进注册表的那组值（先看记账文件，再看进程内备份）。"""
    st = _sysproxy_state_read()
    if st:
        return st.get("written") or {}
    return G.sysproxy_written or {}


def _sysproxy_owned_prev():
    """接管前的原始值（同样先看记账文件）。"""
    st = _sysproxy_state_read()
    if st:
        return st.get("prev") or {}
    return G.sysproxy_prev or {}


def sysproxy_owned():
    """本实例是否仍然拥有系统代理接管。

    判据是「注册表当前值 == 我们写进去的值」。用户中途手动改了代理，所有权即
    失效 —— 此时既不该显示「已接管」，退出时也不该去动注册表：那份配置已经不
    是我们的了。
    """
    if sys.platform != "win32":
        return False
    written = _sysproxy_owned_written()
    if not written:
        return False
    cur = _reg_current()
    if cur is None:
        return False
    # 只比对记录里真实存在的字段：v1.1.20 及更早的记账没有 PAC 两项，
    # 按全字段比对会把它误判成「已失效」，于是界面显示未接管、退出也不还原。
    keys = [n for n in SYSPROXY_REGS if n in written]
    return bool(keys) and all(_reg_same_after_refresh(cur, written, n) for n in keys)


def sysproxy_owned_by_this_process():
    """接管记录是不是**本进程**写的。

    与 `sysproxy_owned()` 分工不同：那个判「注册表还等不等于我们写的值」，
    用于界面显示与状态判断；这个判「记录归谁」，用于退出时该不该还原。

    退出还原必须按后者。用户中途改了一个字段（比如手动加了个代理例外），
    注册表已经不完全等于我们写的值，`sysproxy_owned()` 变 False，但那份
    配置仍然是本进程接管的 —— 不还原就把他的网络留在 127.0.0.1:8888 这个
    已经没人监听的死端口上。

    反过来也成立：另一个实例写下的记录 PID 不是本进程，本进程退出时绝不能
    替它还原（那会把对方正在用的接管拆掉）。
    """
    if sys.platform != "win32":
        return False
    st = _sysproxy_state_read()
    if not st:
        return False
    try:
        pid = int(st.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    return pid > 0 and pid == os.getpid()


def _sysproxy_write(k, name, value):
    """按快照写一个字段；value 为 None 表示「原来没有这个字段」→ 删掉。"""
    import winreg
    if value is None:
        try:
            winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass                       # 本来就不存在，正是想要的状态
        # 其余 OSError（权限被拒 / 值被策略锁定）必须往上抛：吞掉的话
        # AutoConfigURL 删不掉也当成功，接管看起来生效、实际被 PAC 盖住，
        # 是本文件里最难查的一种静默失效。
        return
    winreg.SetValueEx(k, name, 0, int(value[1]), value[0])


def _sysproxy_takeover(k):
    """接管：备份 → 记账 → 写入；任何一步失败都回滚到接管前的样子。"""
    import winreg
    if sysproxy_owned():
        # 已经拥有：保留原有 prev，只刷新写入值（端口可能变了）。否则会把
        # 「自己上次写的值」当成用户原值备份下来，退出时还原成 127.0.0.1
        # 就再也回不去了。
        prev = dict(_sysproxy_owned_prev())
        missing = [n for n in SYSPROXY_REGS if n not in prev]
        if missing:
            # 旧版记账缺字段（比如没有 PAC 两项）。这几项当初没被改过，当前
            # 注册表值就是用户的原始值 —— 不补齐的话，这次释放会把用户真实的
            # PAC 当成「我们自己写的」删掉。
            prev.update(_reg_snapshot(k, missing))
    else:
        if not _sysproxy_lock_acquire():
            return False
        prev = _reg_snapshot(k, SYSPROXY_REGS)
    written = {
        "ProxyEnable": [1, winreg.REG_DWORD],
        "ProxyServer": ["127.0.0.1:%d" % G.proxy_port, winreg.REG_SZ],
        "ProxyOverride": [SYSPROXY_OVERRIDE, winreg.REG_SZ],
        # None = 原来这个值存在也要删掉（_sysproxy_write 里走 DeleteValue）。
        # PAC 地址留着的话，WinINET 会优先用脚本，我们写的静态代理直接被忽略。
        "AutoConfigURL": None,
        "AutoDetect": [0, winreg.REG_DWORD],
    }
    persisted = _sysproxy_state_write({
        "version": 1, "pid": os.getpid(), "port": int(G.proxy_port),
        "written": written, "prev": prev, "at": time.time(),
    })
    G.sysproxy_prev = prev
    G.sysproxy_written = written
    done = []
    try:
        for n in SYSPROXY_REGS:
            _sysproxy_write(k, n, written[n])
            done.append(n)
    except Exception as e:
        # 写到一半失败：把已写进去的字段按 prev 还原，别留半套配置
        log("[WeakNet] 写入系统代理失败，回滚已写字段：%r" % (e,))
        failed = []
        for n in done:
            try:
                _sysproxy_write(k, n, prev.get(n))
            except Exception as re_err:
                failed.append("%s(%s)" % (n, type(re_err).__name__))
        G.sysproxy_prev = None
        G.sysproxy_written = None
        G.sysproxy_on = False
        if failed:
            # 回滚本身也失败：注册表里可能还留着我们写的半套值。此时删掉记账
            # 等于把原值彻底弄丢，保留记录供下次启动按残留还原（复审 03）。
            log("[WeakNet] 回滚系统代理失败，保留接管记录供下次启动恢复：%s"
                % ", ".join(failed))
        else:
            _sysproxy_state_clear()
        _sysproxy_lock_release()
        _notify_proxy_changed()
        return False
    _notify_proxy_changed()
    # 回读自检：写完必须能证明「当前值 == 我们写的值」。企业策略锁、安全软件
    # 拦截都可能让 SetValueEx 返回成功但值没落地（PAC 删不掉就是典型）。不校验
    # 就会「界面显示已接管、实际一点弱网都没加」，用户白测一轮还找不到原因。
    if not sysproxy_owned():
        log("[WeakNet] 系统代理写入后回读不一致，已按原值回滚")
        log_event("error", "系统代理接管失败：注册表可能被策略或安全软件锁定")
        failed = []
        for n in SYSPROXY_REGS:
            try:
                _sysproxy_write(k, n, prev.get(n))
            except Exception as re_err:
                failed.append("%s(%s)" % (n, type(re_err).__name__))
        G.sysproxy_prev = None
        G.sysproxy_written = None
        G.sysproxy_on = False
        if failed:
            log("[WeakNet] 回滚系统代理失败，保留接管记录供下次启动恢复：%s"
                % ", ".join(failed))
        else:
            _sysproxy_state_clear()
        _sysproxy_lock_release()
        _notify_proxy_changed()
        return False
    G.sysproxy_on = True
    if not persisted:
        log("[WeakNet] 接管记录未能落盘：正常退出仍可还原，异常退出将退回端口探测")
    return True


def _sysproxy_release(k):
    """解除：只还原「当前值仍等于自己写入值」的字段。

    用户在接管期间手动把代理改成了别的（或另一个程序改了），那个字段就不再是
    我们的，必须原样保留 —— 否则「关闭 WeakNet」会顺手关掉别人刚设好的代理。
    """
    written = _sysproxy_owned_written()
    prev = _sysproxy_owned_prev()
    if not written:
        # 从未接管（或记录已被清）：什么都不做。**绝不**无条件写 ProxyEnable=0。
        _sysproxy_state_clear()
        G.sysproxy_on = False
        return True
    cur = _reg_snapshot(k, SYSPROXY_REGS)
    # 代理地址已不是我们写的 → 那个代理是别人在用的活配置，此时还原
    # ProxyEnable（尤其原来为 0）等于把人家刚设好的代理关掉。路由决策字段
    # （开关 / PAC / 自动检测）一律不动。
    server_ours = _reg_same(cur, written, "ProxyServer")
    kept, restored = [], []
    for n in SYSPROXY_REGS:
        if n not in written:
            # 旧版记账只记了 3 个字段：没记 = 当初没动过，跳过而不是当失败
            continue
        if n in SYSPROXY_ROUTE_REGS and not server_ours:
            kept.append(n)
            continue
        if _reg_same_after_refresh(cur, written, n):
            _sysproxy_write(k, n, prev.get(n))
            restored.append(n)
        else:
            kept.append(n)
    _notify_proxy_changed()
    # WinINET 的 SETTINGS_CHANGED / REFRESH 会把 AutoDetect 删掉（本机实测写 0/1
    # 都会被删）。用户原本开着 WPAD 时，必须在刷新之后再写回原值，否则
    # 「解除接管」顺手把人家的配置弄丢了。
    auto_failed = False
    if "AutoDetect" in restored:
        try:
            _sysproxy_write(k, "AutoDetect", prev.get("AutoDetect"))
        except Exception as e:
            auto_failed = True
            log("[WeakNet] 还原 AutoDetect 失败：%r" % (e,))
    if auto_failed:
        # 补写失败：AutoDetect 还没回来，记录必须保留供下次启动再补一次；
        # 删掉记录等于把用户原本开着的 WPAD 永久弄丢（复审 03）。
        _notify_proxy_changed()
        G.sysproxy_on = False
        return False
    _sysproxy_state_clear()
    _sysproxy_lock_release()
    G.sysproxy_prev = None
    G.sysproxy_written = None
    G.sysproxy_on = False
    if kept:
        log("[WeakNet] 系统代理的 %s 已被其它程序修改，保留现状不还原" % ", ".join(kept))
    return True


def _sysproxy_disable_only():
    """只把 ProxyEnable 置 0（老版本残留的退化还原路径，没有原值可依）"""
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0, winreg.KEY_SET_VALUE)
    except Exception as e:
        log("[WeakNet] 打开系统代理注册表失败：%r" % (e,))
        return False
    try:
        winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
    except Exception as e:
        log("[WeakNet] 关闭系统代理失败：%r" % (e,))
        return False
    finally:
        try:
            winreg.CloseKey(k)
        except Exception:
            pass
    _notify_proxy_changed()
    return True


def _auto_release_sysproxy():
    """退出时自动解除接管，避免工具被关掉后系统代理指向已失效的端口。

    判据必须是「本进程拥有接管」而不是「系统代理是否开着」或「字段是否相等」：
    用户自己的（或公司策略下发的）代理开着时退出，这里什么都不该做；另一个
    实例接管时字段同样相等，但记录 PID 不是本进程，也绝不能替它还原（复审 02）。
    """
    try:
        if not (G.sysproxy_on or sysproxy_owned_by_this_process()):
            return
        set_sysproxy(False)
        log("[WeakNet] 已自动解除系统代理接管")
    except Exception as e:
        log("[WeakNet] 自动解除系统代理接管失败：%r" % (e,))


def set_sysproxy(enable):
    """开启 / 解除本机系统代理接管。

    enable=True ：备份原值 → 落盘记账 → 写自己的值（部分失败整体回滚）
    enable=False：只还原「当前值仍等于自己写入值」的字段，然后删掉记账

    返回 True 表示注册表最终处于期望状态。enable=False 时如果本来就不是本实例
    在接管，直接返回 True —— 无事可做，不是失败。
    """
    if sys.platform != "win32":
        return False
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0,
                           winreg.KEY_READ | winreg.KEY_WRITE)
    except Exception as e:
        log("[WeakNet] 打开系统代理注册表失败：%r" % (e,))
        return False
    try:
        if enable:
            return _sysproxy_takeover(k)
        return _sysproxy_release(k)
    except Exception as e:
        # 原来这里裸 except 直接 return False：注册表写失败时用户只看到
        # 「接管没生效」，日志里一点线索都没有。保留 False 的返回语义，只补日志。
        log("[WeakNet] %s系统代理失败：%r" % ("开启" if enable else "解除", e))
        return False
    finally:
        try:
            winreg.CloseKey(k)
        except Exception:
            pass


def _stale_restore_fields(cur, st, keys):
    """按接管记录挑出仍属于本项目、需要还原的注册表字段。

    崩溃可能停在任意两次写之间，现场是「我们的值 / 原值 / 第三方值」的混合。
    只还原仍等于写入值的字段；ProxyServer 被第三方换掉时，不再动路由三字段。
    """
    written = st.get("written") or {}
    prev = st.get("prev") or {}
    # 用 _reg_same_after_refresh 而不是 _reg_same：WinINET 刷新后会把我们
    # 写进去的 AutoDetect 删掉，精确比较会认为「这个字段不是我们的」，
    # 于是用户原本开着的 WPAD 永远不还原。
    restore = [n for n in keys if _reg_same_after_refresh(cur, written, n)]
    server_foreign = (not _reg_same(cur, written, "ProxyServer")
                      and not _reg_same(cur, prev, "ProxyServer"))
    if server_foreign:
        restore = [n for n in restore if n not in SYSPROXY_ROUTE_REGS]
    return restore, prev


def _stale_fallback_release(cur, port):
    """无接管记录时的退化路径：只在 ProxyServer 精确等于本程序端口时关闭。"""
    enabled = cur.get("ProxyEnable")
    server = cur.get("ProxyServer")
    if not enabled or not server:
        return False
    if str(server[0] or "") != "127.0.0.1:%d" % port:
        return False
    if not can_bind(port, "127.0.0.1"):
        return False
    ok = _sysproxy_disable_only()
    log("[WeakNet] 检测到上次异常退出残留的系统代理（%s，无接管记录），已关闭" % (server[0],))
    log_event("config", "检测到上次异常退出残留的系统代理，已还原")
    return ok


def release_stale_sysproxy(proxy_port=None):
    """启动时清掉「上次崩溃 / 被 taskkill 留下的系统代理」。

    正常退出走 atexit（CLI）或窗口关闭（GUI）还原；被强杀时那段代码根本不会
    执行，注册表里就留下 ProxyEnable=1 + ProxyServer=127.0.0.1:8888 —— 指向
    一个已经没有进程在听的端口，表现为整机断网，用户很难看出原因。

    首选路径是读接管记账：只有「记录里的值仍与注册表一致」且「端口上没人监听」
    才按记录里的原值还原 —— 这是唯一能原样还原的路径。
    没有记录（v1.1.20 及更早版本留下的残留，或记录被删）时才退回端口探测，
    并且要求 ProxyServer **精确等于** 127.0.0.1:<本程序端口>，不再用子串匹配：
    子串会把 127.0.0.1:8888.example 之类误判成自己的。

    非 Windows 直接跳过，不 import winreg，也不新增任何依赖。
    """
    if sys.platform != "win32":
        return False
    try:
        port = int(proxy_port or 0)
    except (TypeError, ValueError):
        return False
    if port <= 0:
        return False
    cur = _reg_current()
    if cur is None:
        return False

    st = _sysproxy_state_read()
    if st:
        written = st.get("written") or {}
        # 旧版记账只有 3 个字段：只比对它记过的，缺的视为「当初没动过」。
        # 按新全集硬比对会把旧记录一律判失效，上次强杀留下的代理就再也清不掉了。
        keys = [n for n in SYSPROXY_REGS if n in written]
        if not keys:
            _sysproxy_state_clear()
            _sysproxy_lock_release()
            return False
        # 端口仍被占用：多半是另一个实例在跑，它的接管是有效的，别动。
        # 必须用**记录里的端口**判断，不能用本次启动参数：上次跑在 8899、
        # 这次默认 8888 时，8899 上的实例还活着，用 8888 去探测会误判成残留，
        # 把活实例的代理配置还原掉。
        try:
            rec_port = int(st.get("port") or 0) or port
        except (TypeError, ValueError):
            rec_port = port
        if not can_bind(rec_port, "127.0.0.1"):
            return False
        # 逐字段判归属；旧实现要求「全部等于写入值」才还原，部分写入会留下
        # 整机断网且记录已被删的残局。判据细节见 _stale_restore_fields。
        restore, prev = _stale_restore_fields(cur, st, keys)
        if not restore:
            # 要么已经全部还原（记录没来得及删），要么没有任何字段还属于我们
            _sysproxy_state_clear()
            _sysproxy_lock_release()
            return False
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0,
                               winreg.KEY_READ | winreg.KEY_WRITE)
        except Exception as e:
            log("[WeakNet] 打开系统代理注册表失败（残留还原）：%r" % (e,))
            return False
        auto_err = None
        try:
            for n in restore:
                _sysproxy_write(k, n, prev.get(n))
            # 与 _sysproxy_release 同一套收尾：刷新会删掉 AutoDetect，用户原本
            # 开着 WPAD 时必须在刷新之后写回，否则强杀重启一次就永久丢掉。
            _notify_proxy_changed()
            if "AutoDetect" in restore:
                try:
                    _sysproxy_write(k, "AutoDetect", prev.get("AutoDetect"))
                except Exception as e:
                    auto_err = e
                    log("[WeakNet] 残留还原 AutoDetect 失败：%r" % (e,))
        except Exception as e:
            # 还原也可能失败（策略锁定）：记录保留，下次启动再试，
            # 不能删记录假装处理过。
            log("[WeakNet] 残留系统代理还原失败：%r" % (e,))
            _notify_proxy_changed()
            return False
        finally:
            try:
                winreg.CloseKey(k)
            except Exception:
                pass
        if auto_err is not None:
            # 补写被拒绝：AutoDetect 缺失且无法确认恢复，记录保留供下次启动重试；
            # 旧实现这里继续走成功分支把记录删了（复审 03）。
            _notify_proxy_changed()
            return False
        _sysproxy_state_clear()
        _sysproxy_lock_release()
        G.sysproxy_prev = None
        G.sysproxy_written = None
        G.sysproxy_on = False
        log("[WeakNet] 检测到上次异常退出残留的系统代理，已按接管记录还原")
        log_event("config", "检测到上次异常退出残留的系统代理，已还原")
        return True

    # —— 退化路径：没有记账，只能按端口认领 ——
    return _stale_fallback_release(cur, port)


