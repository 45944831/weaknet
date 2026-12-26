# -*- coding: utf-8 -*-
"""全局运行时状态：`class G`（50 个类属性做单例）。

**依赖方向**：`wn_conf`（端口常量）+ `wn_spec`（`default_profile`），不 import
`weaknet`。这样 `wn_proc` 可以 `from wn_state import G` 拿到**同一个类对象**，
而不用反向 import 门面：

    wn_conf → wn_spec → wn_state → wn_proc → weaknet

**为什么必须单例**：`G` 有 50 个属性，引擎几乎所有块都读写它。拆分后如果各模块
各持一份副本，状态立刻分叉。所以 `weaknet.py` 只做 `from wn_state import G`，
不重新定义 —— 模块间共享的是同一个类对象的引用。

`G` 里存的是**类属性**（不是实例属性），全部调用方都写 `G.xxx`，靠类对象本身
当单例容器；`reset` 之类需要「清空」的操作由门面侧的流程函数负责，本模块只声明
初始值。
"""
import time
from collections import deque

from wn_conf import BYTES_SAMPLE_STEP_SEC, DEFAULT_CTRL_PORT, DEFAULT_PROXY_PORT
from wn_spec import default_profile


class G:
    snapshot_seq = 0
    profile = default_profile()
    preset_key = "direct"
    # 限速总开关：启动后默认关闭（False）——应用只是待命，不施加任何弱网参数，
    # 流量原样转发。用户必须显式开启（点「开启限速」或选一个场景）才生效。
    limit_on = False
    last_profile = None                # 最后一次生效过的场景（「再次开启」时复原用）
    # 停止态编辑的草稿：没开启限速时选场景 / 调参数只记在这里，点「开启」时
    # 按它生效。旧实现只记 preset_key，custom 这一类没有预设可查，开启时会
    # 回落到 last_profile 或默认值，用户刚调好的参数被静默丢掉。
    pending_profile = None
    pending_key = ""
    gate_open = True
    events = deque(maxlen=300)
    event_seq = 0               # 事件序号：deque 满了以后 len 不再变化，界面靠它判断有没有新事件
    conns_total = 0
    conns_active = 0
    bytes_up = 0
    bytes_down = 0
    # ---- 本次测试会话（报告口径）----
    # 上面四个是引擎生命周期累计值：直接拿它出报告，会把「开始测试之前的历史
    # 流量」算成本次样本 —— 引擎跑过一次连接后，哪怕本次开着场景一条新流量
    # 都没有，报告也会判「有效」。每次从「未开启」变为「开启」时打一份基线，
    # 报告只读增量；同一次测试里切场景不重置。
    test_seq = 0                 # 会话号，0 = 还没开始过测试
    test_open = False            # 当前是否处于一次测试会话内
    test_started_at = 0.0        # 会话开始的墙上时间（报告里展示）
    test_base = {}               # total/up/down/bypass 的基线
    test_fault_base = {}         # type -> 基线（见 fault_cum）
    test_started_mono = 0.0
    test_final = None
    test_scenes = []
    test_event_base = 0
    test_participants = set()
    metrics = {}                 # stage -> {up, down, bypass}，本地管线口径
    test_metrics_base = {}
    # 故障累计：事件环形缓冲只有 300 条，长测时早期故障会被连接/错误事件挤掉，
    # 从环形缓冲重算会漏报。这里按类型累计，永不回绕。
    fault_cum = {}
    active = set()            # 在途 writer，整体断网时掐断
    contexts = set()          # 在途连接上下文，空闲回收用（ConnCtx.register/cleanup 维护）
    flap_task = None
    proxy_server = None
    proxy_host = "127.0.0.1"
    proxy_port = DEFAULT_PROXY_PORT
    ctrl_port = DEFAULT_CTRL_PORT
    lan_ip = "127.0.0.1"
    started_at = time.time()
    started_mono = time.monotonic()
    gen = 0                     # 参数代数：每次切换场景 +1，用于唤醒在途连接
    wake = None                 # asyncio.Event：参数切换时唤醒挂起（黑洞/卡顿）的连接
    # set_profile 的调用代数：await G.flap_task 期间若别的请求又换了场景，
    # 旧调用凭这个计数器发现自己过期，不能用旧 prof 覆盖新的状态收尾。
    profile_gen = 0
    # 原先散落在模块级的几个可变状态收进 G，随应用生命周期统一管理/复位。
    proc_name_cache = {"at": 0.0, "map": {}}   # pid -> exe 名，带 TTL
    # 系统代理接管的进程内镜像（权威副本在 weaknet_sysproxy.json，见 set_sysproxy）。
    # sysproxy_prev 是接管前的原始值，sysproxy_written 是本次写进去的值 ——
    # 只有后者与注册表当前值完全一致，才认为「这份配置还归我们管」。
    sysproxy_prev = None
    sysproxy_written = None
    sysproxy_on = False         # 当前是否是本工具开启的系统代理
    # 接管范围：all=全部程序 / only=仅下列程序 / exclude=排除下列程序
    scope_mode = "all"
    scope_list = []             # exe 名（小写）列表
    scope_seen = {}             # 观测到的进程名 -> 次数（便于用户选择要接管谁）
    # 共享 PIN 失败退避：peer_ip -> {"n": 次数, "until": monotonic 解锁时刻}。
    # 4 位 PIN 只有 1 万种组合，不限速的话同网段几分钟就能穷举完。
    share_fail = {}
    bytes_bypass = 0            # 未接管程序的直通流量（不计入弱网统计）
    # 全局令牌桶：上下行各一份，所有连接共享。
    # ——必须是全局的。早先每条连接各建一个桶，结果开 8 条并发下载能跑出设定带宽的
    # 2.6 倍：带宽是链路级的资源，8 条连接只是分同一条链路，不该各自拿一份配额。
    bucket_up = None
    bucket_down = None
    user_presets = None         # 自定义栏（用户保存的场景），None = 尚未从磁盘加载
    combos = None               # 弱网组合（多场景按序播放），None = 尚未从磁盘加载
    combo_task = None           # 正在播放的组合（asyncio.Task），没有则为 None
    combo_id = None             # 正在播放/暂停在手的组合 id
    combo_step = -1             # 当前播到第几段（0 起）
    combo_deadline = 0          # 当前段什么时候结束（time.time()，界面倒计时用）
    # 闭环条件触发的观测量（单调钟时间戳，秒）：请求→响应头的 RTT、注入丢包命中
    rtt_samples = deque(maxlen=300)
    loss_hits = deque(maxlen=300)
    # 下行字节采样 (单调钟秒, 累计字节)：闭环吞吐指标取窗口内首尾差折算 kbps；
    # 按 BYTES_SAMPLE_STEP_SEC 固定节拍记录，避免高吞吐把 300 点挤成零点几秒
    bytes_samples = deque(maxlen=300)
    bytes_sample_last = 0.0       # 上次记录累计字节的单调钟时刻（节拍节流）
    # 闭环触发结构化记录（跨段保留最近 50 次，供 /api/status 与报告时间线消费）
    closed_loop_events = deque(maxlen=50)
    combo_trigger_last = 0.0    # 上次触发的单调钟时刻（冷却用）
    combo_trigger_armed = True  # 条件回落后重新允许触发
    combo_trigger_fired = False # 是否曾触发过：区分「从未触发」与「刚触发、冷却中」，
                                # 不能用 last==0.0 当哨兵（time.monotonic 起点可能 < 冷却秒数）
    # ---- 环境共享 ----
    self_id = ""                # 本机标识（区分广播是不是自己发的）
    user_name = ""              # 局域网上显示的名字
    peers = {}                  # peer id -> {id,name,ip,platform,share,at}
    inbox = {}                  # 收到的同名环境，等本地决定保留 / 覆盖
    share_port = 0              # 共享服务端口（0 = 未开启）
    share_server = None
    discover_listen = False     # 是否成功监听了 UDP 广播
    share_pin = ""              # 4 位共享 PIN：推送方必须带对，否则 403
    allow_legacy = False        # 是否接受 ver=1（无 PIN）旧版推送，且只进收件箱


def sample_down_bytes(now=None):
    """按固定节拍（BYTES_SAMPLE_STEP_SEC）记一个累计下行字节点（闭环 throughput_kbps 用）。

    每次写成功都 append 会让 maxlen=300 在高吞吐下只覆盖零点几秒，
    「窗口吞吐」退化成末端瞬时速率；固定节拍后 300 点可覆盖 60 秒窗口。
    """
    now_m = time.monotonic() if now is None else now
    last = G.bytes_sample_last
    if last <= 0 or now_m - last >= BYTES_SAMPLE_STEP_SEC:
        G.bytes_sample_last = now_m
        G.bytes_samples.append((now_m, G.bytes_down))


def reset_down_byte_samples():
    """组合每段开始时清空字节采样并复位节流钟，让本段首次写入立即出点。"""
    G.bytes_samples.clear()
    G.bytes_sample_last = 0.0
