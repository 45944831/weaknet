# -*- coding: utf-8 -*-
"""L4 设置与身份：设置文件、用户名、PIN、分享节流。

从 weaknet.py 拆出。依赖 wn_preset(路径)/wn_state(G)/wn_conf(规格常量)/
wn_base(log)，全部是已下沉底座；**不 import weaknet**。

打桩：`_settings_file` 的调用点全在本模块内（load_settings/save_settings/
ensure_identity），测试必须 `setattr(wn_identity, "_settings_file", ...)`。
打门面只改副本 —— 这是 LOAD_GLOBAL 语义，不是约定。
"""
import os
import secrets
import socket
import time
import uuid
from pathlib import Path

import wn_preset as P
import wn_state as S
from wn_base import log
from wn_conf import PIN_LEN, SHARE_VER
from wn_scope import log_event
from wn_store import atomic_json, read_json

G = S.G
_settings_file_impl = P._preset_files

def _settings_file():
    """用户名的落盘位置（与自定义场景同一套候选目录）"""
    try:
        return P._preset_files()[0].with_name("weaknet_settings.json")
    except Exception:
        return Path("weaknet_settings.json")


def _default_user_name():
    """默认名：优先取系统用户名，取不到退回主机名"""
    for key in ("USERNAME", "USER"):
        v = os.environ.get(key)
        if v and v.strip():
            return v.strip()[:24]
    try:
        return (socket.gethostname() or "WeakNet")[:24]
    except Exception:
        return "WeakNet"


def load_settings():
    """纯读，不做补全。

    补全不能放在这里：读一次就现编一个 id 的话，同一次运行里前后两次读会拿到
    两个不同的 id —— 表现就是「改个名字，局域网里就多出一个同名的幽灵设备」
    （对方按 id 区分 peer，旧 id 要过 TTL 才消失）。补全统一交给 ensure_identity。
    """
    try:
        f = _settings_file()
        if f.exists() or Path(str(f) + ".bak").exists():
            d = read_json(f)
            if isinstance(d, dict):
                return d
    except Exception as e:
        # 设置文件损坏会让用户名/id/PIN 全部回到默认值，而界面上看不出来
        log("设置读取失败（%s）：%r" % (_settings_file(), e))
    return {}


def save_settings(d):
    try:
        f = _settings_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(f, d, backup=True)
        return True
    except Exception:
        return False


def clean_name(name, fallback="WeakNet"):
    """用户名/场景名清洗：压掉多余空白，去掉控制字符，限长。

    控制字符必须去掉：设备名来自局域网推送，会进日志、事件环与报告；
    一个带 `\\x1b[31m` 的名字能在终端里伪造输出，`\\x00` 会让下游按 C 字符串
    截断。`str.split()` 只处理空白，管不到这些。
    """
    s = " ".join(str(name or "").split())
    s = "".join(ch for ch in s if ch.isprintable())[:24]
    return s or fallback


def ensure_identity():
    """保证「我是谁」有值且已落盘：缺 id / 名字时才生成并保存一次。

    id 用来区分局域网广播是不是自己发的，必须稳定 —— 否则改名或重启都会
    换一个身份，对方会看到多个同名设备。
    """
    d = load_settings()
    changed = False
    if not d.get("id"):
        d["id"] = uuid.uuid4().hex[:12]
        changed = True
    if not d.get("name"):
        d["name"] = _default_user_name()
        changed = True
    if "share_pin" not in d:
        d["share_pin"] = new_share_pin()
        changed = True
    if changed:
        save_settings(d)
    G.self_id = d["id"]
    G.user_name = d["name"]
    G.share_pin = normalize_pin(d.get("share_pin"))
    G.allow_legacy = bool(d.get("allow_legacy", False))
    return d


def normalize_pin(v):
    """PIN 只接受 4 位数字；其他形态一律视为空（不匹配）"""
    s = "".join(ch for ch in str(v or "") if ch.isdigit())[:PIN_LEN]
    return s if len(s) == PIN_LEN else ""


def new_share_pin():
    # PIN 是局域网共享的唯一凭据，必须用密码学随机源：random 的 Mersenne
    # Twister 状态可被几个输出反推，4 位 PIN 会被预测。randbelow 不引入新依赖。
    return "%04d" % secrets.randbelow(10000)


def set_share_pin(pin=None, refresh=False):
    """设置/刷新共享 PIN。refresh=True 时忽略 pin 参数直接换一个随机的。"""
    d = ensure_identity()
    p = new_share_pin() if refresh else normalize_pin(pin)
    if not p:
        return {"ok": False, "error": "PIN 需为 4 位数字"}
    d["share_pin"] = p
    save_settings(d)
    G.share_pin = p
    log_event("share", "共享 PIN 已" + ("刷新" if refresh else "更新"))
    return {"ok": True, "pin": p}


def set_allow_legacy(v):
    d = ensure_identity()
    d["allow_legacy"] = bool(v)
    save_settings(d)
    G.allow_legacy = bool(d["allow_legacy"])
    log_event("share", "旧版设备推送：" + ("允许（仅进收件箱）" if G.allow_legacy else "已拒绝"))
    return {"ok": True, "allow_legacy": G.allow_legacy}


def share_proto_ver(payload):
    try:
        return int(payload.get("ver") or 1)
    except Exception:
        return 1


# PIN 退避参数：前 5 次不锁（允许手误），之后 60s 起、按次数翻倍、上限 15 分钟。
SHARE_FAIL_FREE = 5
SHARE_FAIL_LOCK = 60.0
SHARE_FAIL_MAX = 900.0


def _share_fail_cleanup(now):
    """失败表按来源 IP 记。局域网最多个位数设备，但伪造源地址可以刷表，
    所以超过 512 条时清掉已过期的，避免长期运行内存缓慢增长。"""
    if len(G.share_fail) <= 512:
        return
    for k in [k for k, v in G.share_fail.items() if v.get("until", 0.0) <= now]:
        G.share_fail.pop(k, None)


def share_throttle_left(peer_ip):
    """距离解锁还剩几秒；0 = 未锁定。"""
    if not peer_ip:
        return 0.0
    st = G.share_fail.get(peer_ip)
    if not st:
        return 0.0
    left = float(st.get("until", 0.0)) - time.monotonic()
    return left if left > 0 else 0.0


def note_share_fail(peer_ip):
    if not peer_ip:
        return
    now = time.monotonic()
    _share_fail_cleanup(now)
    st = G.share_fail.setdefault(peer_ip, {"n": 0, "until": 0.0})
    st["n"] = int(st.get("n", 0)) + 1
    if st["n"] >= SHARE_FAIL_FREE:
        over = st["n"] - SHARE_FAIL_FREE
        lock = min(SHARE_FAIL_MAX, SHARE_FAIL_LOCK * (2 ** min(over, 4)))
        st["until"] = now + lock
        log_event("share", "PIN 连续错误 %d 次，锁定 %.0f 秒（%s）"
                  % (st["n"], lock, peer_ip))


def note_share_ok(peer_ip):
    if peer_ip:
        G.share_fail.pop(peer_ip, None)


def share_auth_error(payload, target_pin=None, peer_ip=None):
    """共享推送的鉴权判定：None = 放行，否则返回 (HTTP 状态码, 原因)。

    默认安全：ver<2（旧版、无 PIN）直接 409 拒收；用户在面板里显式打开
    allow_legacy 后才接受，且调用方会把内容强制降级为「只进收件箱」。
    连续 PIN 错误按来源 IP 退避：4 位 PIN 无退避时可被快速穷举。
    """
    left = share_throttle_left(peer_ip)
    if left > 0:
        return 429, "PIN 连续错误，请 %.0f 秒后再试" % left
    if share_proto_ver(payload) < SHARE_VER:
        if not G.allow_legacy:
            return 409, "对方是旧版 WeakNet（无 PIN），已拒收；可在共享面板允许旧版设备"
        return None
    want = G.share_pin if target_pin is None else normalize_pin(target_pin)
    if not want:
        # 原来这里 fail-open 放行，等于本机没设 PIN 时任何人都能推送内容进来。
        # 没有可校验的口令就必须拒收，并明确提示去共享面板设置 PIN。
        return 409, "本机尚未设置共享 PIN，无法校验推送；请先在共享面板设置 4 位 PIN"
    if normalize_pin(payload.get("pin")) != want:
        note_share_fail(peer_ip)
        left = share_throttle_left(peer_ip)
        if left > 0:
            return 429, "PIN 连续错误，已锁定 %.0f 秒" % left
        return 403, "PIN 不正确"
    note_share_ok(peer_ip)
    return None


def set_user_name(name):
    d = ensure_identity()          # 先补齐 id 再改名，避免改完名字 id 还是空的
    d["name"] = clean_name(name)
    save_settings(d)
    G.user_name = d["name"]
    return G.user_name


# 停止态草稿（W4/W12）：带版本存进 weaknet_settings.json，冷启动后恢复。
# 版本不等于 DRAFT_VERSION、字段缺失或类型不对时一律丢弃并清理，
# 绝不让坏存档把引擎参数搞坏（旧版无此字段，天然迁移为空草稿）。
DRAFT_KEY = "stopped_draft"
DRAFT_VERSION = 1


def save_draft(profile, key):
    """保存「停止态调好的参数」；组合 key 不存（下一段会由播放器给参数）。"""
    if not isinstance(profile, dict) or not key or str(key).startswith("c:"):
        return False
    d = load_settings()
    prof = {k: v for k, v in profile.items()
            if k != "name" and isinstance(v, (int, float)) and not isinstance(v, bool)}
    d[DRAFT_KEY] = {"version": DRAFT_VERSION, "key": str(key), "profile": prof}
    return save_settings(d)


def clear_draft():
    """草稿已落地（开启限速）或失效时销掉落盘记录。"""
    d = load_settings()
    if DRAFT_KEY not in d:
        return True
    d.pop(DRAFT_KEY, None)
    return save_settings(d)


def load_draft():
    """读回并校验草稿；返回 (key, profile) 或 None。坏数据自动清理。"""
    raw = (load_settings() or {}).get(DRAFT_KEY)
    if not isinstance(raw, dict):
        return None
    key, prof = raw.get("key"), raw.get("profile")
    if raw.get("version") != DRAFT_VERSION or not isinstance(key, str) \
            or not key or key.startswith("c:") or not isinstance(prof, dict):
        clear_draft()
        log("停止态草稿版本/结构不符，已丢弃")
        return None
    # 复用 _norm_user_profile 的 spec 白名单与区间夹取，避免坏存档进引擎
    clean = P._norm_user_profile("草稿", prof)
    return key, clean


def restore_draft():
    """启动时恢复停止态草稿到 G（preset_key 同步，开启时 key 才匹配）。"""
    got = load_draft()
    if got is None:
        return None
    key, prof = got
    G.pending_profile = dict(prof)
    G.pending_key = key
    G.preset_key = key
    log_event("config", "已恢复上次停止态草稿：" + key)
    return key, prof


def init_identity():
    """启动时装载「我是谁」；没设置过就用系统用户名"""
    ensure_identity()
    restore_draft()
