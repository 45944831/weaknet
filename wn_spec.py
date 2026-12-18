# -*- coding: utf-8 -*-
"""L1 规格层：名字规整、默认参数、丢包判定马尔可夫链、方向丢包率、限速判定、
弱网组合文档串。

依赖方向：**只依赖 `wn_conf`（零依赖的规格常量底座），不 import `weaknet`。**
`COMBO_DOC` 在模块级求值（`join(...)`），import 期就要拿到 `COMBO_SPEC`；
以前这里写 `import weaknet as W` 反向读门面，而门面又在模块级
`from wn_spec import COMBO_DOC` —— 两边互为上游，谁先被 import 都会撞上
`partially initialized module`。常量下沉到 `wn_conf` 后这个环消失。

门面从本模块 re-export 全部公开符号，外部 `W.xxx` 的用法不变。
`BYPASS_PROFILE` 是运行时可变状态，留在门面。
"""
import random

from wn_conf import COMBO_SPEC, DEFAULT_PROFILE_NAME, NAME_MAX, PARAM_DEFAULTS


def limit_item_name(name, fallback=""):
    """自定义场景 / 弱网组合的名字：压空白 + 截到 NAME_MAX 个字符。

    所有会写出名字的入口（GUI / API / 共享 / 出厂默认 / 读老存档）都过这里，
    保证落库的名字一律不超上限；输入侧的 maxlength 只是少打几个字的体验优化。
    """
    s = " ".join(str(name or "").split())[:NAME_MAX].rstrip()
    if s:
        return s
    return " ".join(str(fallback or "").split())[:NAME_MAX].rstrip()


# 未命中「接管范围」的程序走直通：原样转发，不注入任何弱网参数。
# 用一个固定的全零 profile，且不随 G.profile 变化（否则切换场景会误伤不该接管的程序）。
def default_profile(name=None):
    prof = dict(PARAM_DEFAULTS)
    prof["name"] = name or DEFAULT_PROFILE_NAME
    return prof


class LossState:
    """丢包判定：方向 + 突发相关性（每条连接每个方向一份）。

    为什么不用「命中后连续 N 块都丢」的计数器：那样会把长期丢包率一起放大
    N 倍（5% × 突发 10 块 = 实际 50%），「丢包率」就不再是丢包率了。
    这里用两状态马尔可夫链：好→坏概率 p_gb、坏→好概率 p_bg = 1/突发块数，
    平稳分布下坏状态占比恰好等于设定丢包率 —— 突发只改分布，不改总量。
    平均突发长度 = 1/p_bg = 设定的块数。
    """

    __slots__ = ("bad", "gen", "good_left")

    def __init__(self):
        self.bad = False
        self.gen = -1
        self.good_left = 0

    def reset(self):
        """切场景 / 重连时清状态，别把上一段的坏状态带进来"""
        self.bad = False
        self.good_left = 0

    def hit(self, rate_pct, burst_len=1, gen=0, gap_len=0):
        # 代数变化 = 切了场景：清掉上一段的「坏」状态。
        # 实例分散在每条连接里没法集中遍历，改成调用时自带代数、这里顺手比对。
        # gen<=0 的调用（单测里的无参调用）不会误清：首次 -1→0 清一次，之后稳定。
        if gen != self.gen:
            self.gen = gen
            self.bad = False
            self.good_left = 0
        if rate_pct <= 0:
            self.bad = False
            self.good_left = 0
            return False
        loss = min(1.0, rate_pct / 100.0)
        try:
            b = max(1, int(burst_len or 1))
        except (TypeError, ValueError):
            b = 1
        if b <= 1 or loss >= 1.0:
            self.bad = False
            return True if loss >= 1.0 else random.random() < loss
        p_bg = 1.0 / b
        # 「丢包间隔」= 突发结束后至少连续多少块不丢。为保持长期丢包率不变，
        # 把好状态的几何部分从 mean_good 里扣掉同样的块数再决定 p_gb；
        # gap=0 时 p_gb = min(1, loss*p_bg/(1-loss))，与旧模型逐位等价。
        mean_good = b * (1.0 - loss) / loss
        try:
            want_gap = max(0, int(gap_len or 0))
        except (TypeError, ValueError):
            want_gap = 0
        gap = min(want_gap, max(0, int(mean_good - 1.0)))
        p_gb = min(1.0, 1.0 / max(1.0, mean_good - gap))
        if self.bad:
            if random.random() < p_bg:
                self.bad = False
                self.good_left = gap
        elif self.good_left > 0:
            self.good_left -= 1
        elif random.random() < p_gb:
            self.bad = True
        return self.bad


def reorder_extra_delay(prof):
    """乱序深度 > 1 时命中的块额外延后多少秒。

    深度 1 保持旧的「相邻两块交换」语义（由 DelayLine 的押块逻辑实现）；
    深度 > 1 时在押块释放的基础上再追加 0~(depth-1)*scale 毫秒，
    尺度取抖动值与 20ms 中的较大者 —— 无基础延迟的直连档也能越过后续块。
    """
    try:
        depth = int(prof.get("reorder_depth") or 1)
    except (TypeError, ValueError):
        depth = 1
    if depth <= 1:
        return 0.0
    try:
        scale = max(20.0, float(prof.get("jitter_ms") or 0))
    except (TypeError, ValueError):
        scale = 20.0
    return random.uniform(0.0, (depth - 1) * scale) / 1000.0


def loss_rate(prof, direction):
    """该方向实际生效的丢包率（%）。

    方向项 > 0 时覆盖总丢包率，= 0 表示沿用 —— 于是「上行 0 / 下行 5%」
    也能表达：把总丢包率填 0，只填下行丢包。两端同一套口径
    （Java 端 Profile.lossRateUp / lossRateDown）。
    """
    key = "loss_up_pct" if direction == "up" else "loss_down_pct"
    try:
        v = float(prof.get(key) or 0)
    except (TypeError, ValueError):
        v = 0.0
    if v > 0:
        return v
    try:
        return float(prof.get("loss_pct") or 0)
    except (TypeError, ValueError):
        return 0.0


def has_limits(prof):
    """这组参数是否真的会「动」流量（与全默认的直连有没有区别）。

    用来推断限速总开关的语义：应用了带内容的场景就等于把限速打开，
    回到全零就等于是关掉。这样网页 / GUI / 接口三个入口不用各自维护一份状态。

    ``stall_ms`` / ``flap_blackout_sec`` / ``loss_burst_len`` 不算：前两个分别
    只在 loss_pct>0、flap_sec>0 时才被用到，第三个只改变丢包的「分布」而不改变
    总量 —— 单独改这几项不会改变任何流量，与 Java 端 Profile.hasLimits() 的
    口径保持一致（否则同一份参数在两端会得出「有没有在限速」的不同结论）。
    ``loss_gap_len`` / ``reorder_depth`` 同理：前者只改丢包节奏、后者只在
    ``reorder_pct > 0`` 时生效。
    """
    d = default_profile()
    for k, dv in d.items():
        if k in ("name", "stall_ms", "flap_blackout_sec", "loss_burst_len",
                 "jitter_tail_pct", "loss_gap_len", "reorder_depth"):
            continue
        if prof.get(k, dv) != dv:      # 缺项按默认值算，部分字典也能判定
            return True
    return False


# 预置场景：名称 / 分类 / 参数覆盖全部来自 spec/spec.json。
# 已退网制式（2G / 3G / 拨号）不再单列：要「极慢网」直接用自定义参数压带宽。


# 每个内置场景的注释来自 spec 的 notes。为什么不按参数值自动生成：
# 光看数字（110ms / 3Mbps / 4% 丢包）分不清「4G 弱网」和「弱 Wi-Fi」差在哪，
# 也看不出该用哪一档复现某个 bug。


# 弱网组合的说明 / 例子 / 提醒来自 spec 的 combo：两端说同一句话。
COMBO_DOC_SEP = "\x1f"
COMBO_INTRO = COMBO_SPEC["intro"]
COMBO_EXAMPLES = [dict(e) for e in COMBO_SPEC["examples"]]
COMBO_TIPS = list(COMBO_SPEC["tips"])


# 三块内容拼成的完整文档串（两端逐字一致，由 _t_combo_notes.py 比对）
#
# 为什么拼成一份大字符串而不是留三个独立结构：Java 那边要写成 String[][]，
# 解析它的源码来比对极易在「多行拼接的字符串」上出错 ——
# 表现是两边明明一样、测试却说不一样，比没有测试更坏。
# 拼成一份后，解析只需处理「一个 String 常量」，稳得多。
COMBO_DOC = COMBO_DOC_SEP.join(
    [COMBO_INTRO]
    + ["\n".join([e["name"], e["desc"], e["effect"], e["steps"]])
       for e in COMBO_EXAMPLES]
    + list(COMBO_TIPS))


# 未接管（直通）档：与 G.profile 分开，避免「停止模拟」把直通档也改掉。
# 2026-12-11 从门面胶水块下沉到规格层（它就是 default_profile 的派生值）；
# 门面 re-export 保持 W.BYPASS_PROFILE 旧路径。
BYPASS_PROFILE = default_profile("（未接管 · 直通）")
