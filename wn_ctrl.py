# -*- coding: utf-8 -*-
"""L4 运行时控制：场景切换、组合播放、限速、重启代理。

从 weaknet.py 拆出。依赖全部是已下沉底座：wn_state(G)/wn_scope(事件环)/
wn_preset(组合)/wn_session(会话)/wn_spec(规格)/wn_notes(时长格式)/
wn_data(数据面)/wn_proxy(代理入口)/wn_loops(后台循环)。**不 import weaknet**。

打桩：`set_profile` 的 GUI 调用点走 `W.set_profile`（模块属性，打门面有效），
本模块内的组合播放收尾走自己的全局（打 wn_ctrl）。两处都要覆盖。
"""
import asyncio
import inspect
import math
import time

import wn_state as S
import wn_identity as I
import wn_preset as P
import wn_session as SE
import wn_data as D
import wn_proxy as PX
import wn_loops as LO
from wn_base import log
from wn_conf import (CL_ACTIONS, CL_COOLDOWN_SEC, CL_METRICS,
                     CL_OPS, CL_WINDOW_SEC)
from wn_notes import step_seconds
from wn_scope import log_event
from wn_spec import default_profile, has_limits

G = S.G
handle_proxy = PX.handle_proxy
flap_loop = LO.flap_loop
Abort = D.Abort

async def set_profile(prof, key):
    """切换场景。

    关键：原地更新 G.profile（而不是替换成新 dict）。已在途的连接持有的是同一个
    dict 引用，这样「停止模拟 / 切换场景」能让正在传输的连接立刻生效，
    否则它们会一直拿着旧参数跑完（表现为点了停止还是慢、黑洞里的请求一直挂着）。
    """
    # 本调用拿到的代数。下面 cancel+await flap_task 会让出事件循环，
    # 期间并发的 /api/preset 可能又换了一次场景；收尾时必须认代数，
    # 否则旧调用会用自己那份 prof 把新场景的开关/参数覆盖掉。
    G.profile_gen += 1
    # 组合播放中的直连段只是一轮测试里的一段，不能把整轮会话截断（复审 06）。
    in_combo = (G.combo_task is not None
                and G.combo_task is asyncio.current_task())
    if G.test_open and not has_limits(prof) and not in_combo:
        SE.end_test_session()
    my_gen = G.profile_gen
    cur = G.profile
    cur.clear()
    cur.update(prof)
    G.profile = cur
    G.preset_key = key
    G.gen += 1                     # 代数 +1：唤醒所有挂起（黑洞/卡顿）的连接
    # 令牌桶必须在这里同步新速率。等待中的 consume 只在下次醒来时才检查 rate，
    # 若等 pipe 下一轮再 sync，点「停止」要等当前 64KB 块按旧速率走完
    # （300kbps 下约 1.7s），用户看到的是「点了停止还在慢慢下」。
    for _k, _b in (("up_kbps", G.bucket_up), ("down_kbps", G.bucket_down)):
        if _b is not None:
            try:
                _b.sync(cur.get(_k, 0))
            except Exception:
                pass
    try:
        if G.wake is not None:
            G.wake.set()
        G.wake = asyncio.Event()
    except Exception:
        pass
    if G.flap_task:
        G.flap_task.cancel()
        try:
            await G.flap_task
        except (asyncio.CancelledError, Exception):
            pass
        # 先认代数再动共享句柄。await 期间可能被更新的 set_profile 接手，
        # 它已经建好了自己的 flap_task；本调用若在这里写 None 就会抹掉新句柄，
        # 新任务失去引用后再也停不掉，表现为「双 flap」。
        if G.profile_gen != my_gen:
            # 已经有更新的 set_profile 接手：参数、桶、开关、flap_task 都由它收尾，
            # 这次旧调用到此为止，一个共享字段都不能写。
            return
        G.flap_task = None
    G.gate_open = True
    # 应用带内容的场景即视为「开启限速」，回到全零（直连）即视为「关闭」
    G.limit_on = has_limits(prof)
    if G.limit_on:
        SE.ensure_test_session()
        G.last_profile = dict(prof)     # 记住最后一次生效的场景，供「再次开启」复原
        SE.record_test_scene(prof, key)
        # 草稿已落地：清掉，否则「测试中改参数 → 停止 → 再开启」会拿测试前的
        # 旧草稿覆盖刚调好的值。
        G.pending_profile = None
        G.pending_key = ""
        I.clear_draft()
    else:
        # 回到直连 = 本次测试结束。基线留着不动，下次开启时重新打点，
        # 这样「停止后再导出」仍能读到刚结束那次测试的增量。
        # 组合里的直连段例外：整轮保持同一会话，并记下这一段（复审 06）。
        if in_combo:
            SE.ensure_test_session()
            SE.record_test_scene(prof, key)
        else:
            SE.end_test_session()
    if prof["flap_sec"] > 0:
        G.flap_task = asyncio.create_task(LO.flap_loop())


async def select_scene(prof, key):
    """选中一支场景：弱网已开启就立即生效，没开启就只记下、不碰流量。

    这是界面上「点场景 = 立即生效」的真正含义：**生效的前提是弱网已经开着**。
      - 已在测试中：切场景立刻落到引擎参数上（已在途的连接也跟着变）
      - 没开始：只更新 preset_key，等用户点「▶ 开启限速」时按这个 key 复原。
        反过来不行——选一下场景就把流量限住，等于偷偷替用户开始了测试。
    """
    G.preset_key = key
    if G.combo_task is not None and key != P.COMBO_KEY_PREFIX + str(G.combo_id):
        # 用户手动点了别的场景：正在播放的组合必须停下，否则它会到点把场景抢回去
        await stop_combo()
    # 没开启限速时只改 preset_key，不能把「只是选中」的 prof 记成
    # last_profile（报告兜底会据此谎报测过）。但参数要留成草稿：用户停止后
    # 调好的值，点「开启」时必须原样生效，不能回落到旧场景或默认值。
    if not G.limit_on:
        G.pending_profile = dict(prof)
        G.pending_key = key
        I.save_draft(prof, key)
        return False
    await set_profile(prof, key)
    # 开关只跟「参数是否真的会动流量」走，不能无条件置 True：运行中点「直连」
    # 这一档时 set_profile 已把参数清成全零，再置 True 就是「界面/API 显示弱网
    # 已开启，实际一个限制都没施加」，导出报告还会把直连流量当弱网结果。
    # 显式「开启」按钮的意图由 set_limit 负责，这里不越权。
    G.limit_on = has_limits(prof)
    return True


# ---------------------------------------------------------------- 弱网组合播放


def _trigger_value(metric, fault_base, now, window):
    """闭环观测量的当前值 + 有效样本数（判定用）。

    全部取「当前段内」的实测值：RTT 取窗口内样本中位数，丢包命中数取窗口内
    命中次数（两类样本在每段开始时清空），故障次数取本段累计增量 —— 不用
    配置值自证配置值。
    """
    if metric == "rtt_ms":
        vals = sorted(v for ts, v in G.rtt_samples if now - ts <= window)
        if not vals:
            return None, 0
        return vals[len(vals) // 2], len(vals)
    if metric == "loss_hits":
        n = sum(1 for ts in G.loss_hits if now - ts <= window)
        return n, n
    if metric == "fault_count":
        n = sum(max(0, int(G.fault_cum.get(k, 0)) - int(fault_base.get(k, 0)))
                for k in ("disconnect", "dns", "timeout", "reject", "flap"))
        return n, n
    if metric == "jitter_ms":
        # 窗口内相邻 RTT 样本差的绝对值均值（与 RTT 同源，至少 2 个样本）
        vals = [v for ts, v in G.rtt_samples if now - ts <= window]
        if len(vals) < 2:
            return None, 0
        diffs = [abs(vals[i] - vals[i - 1]) for i in range(1, len(vals))]
        return sum(diffs) / len(diffs), len(vals)
    if metric == "throughput_kbps":
        # 窗口内下行字节差 / 时间差 × 8 / 1024，只在经过引擎的流量上算
        pts = [(ts, b) for ts, b in G.bytes_samples if now - ts <= window]
        if len(pts) < 2:
            return None, 0
        t0, b0 = pts[0]
        t1, b1 = pts[-1]
        dt = t1 - t0
        # 首尾跨度不足 1s 时，首突发会被折算成虚高吞吐（如 0.2s 突发 48KB 折出 1875kbps）
        if dt < 1.0 or b1 < b0:
            return None, 0
        return (b1 - b0) * 8.0 / 1024.0 / dt, len(pts)
    return None, 0


def _trigger_action(combo, fault_base):
    """评测组合上的闭环规则，返回 "next" / "stop" / None。

    冷却 + 回落才重新武装：条件一直满足时只在第一次触发，不会把一段 30 秒
    的组合瞬间跳完。指标 / 比较符 / 动作都按 spec 白名单校验，未知值直接忽略。
    """
    rule = combo.get("trigger")
    if not isinstance(rule, dict):
        return None
    metric = str(rule.get("metric") or "")
    op = str(rule.get("op") or ">=")
    action = str(rule.get("action") or "next")
    if metric not in CL_METRICS or op not in CL_OPS or action not in CL_ACTIONS:
        return None
    try:
        threshold = float(rule.get("threshold"))
    except (TypeError, ValueError):
        return None
    # 旧存档 / 直接构造的规则可能带 NaN：比较恒为 False，静默失效不如直接忽略。
    if not math.isfinite(threshold):
        return None
    try:
        window = max(1, int(rule.get("window_sec", CL_WINDOW_SEC)))
        need = max(1, int(rule.get("min_samples",
                                      P.default_min_samples(threshold, op))))
        cooldown = max(0, int(rule.get("cooldown_sec", CL_COOLDOWN_SEC)))
    except (TypeError, ValueError):
        return None
    now = time.monotonic()
    value, samples = _trigger_value(metric, fault_base, now, window)
    if value is None or samples < need:
        G.combo_trigger_armed = True
        return None
    hit = value >= threshold if op == ">=" else value <= threshold
    if not hit:
        G.combo_trigger_armed = True
        return None
    # 显式 fired 标记区分「从未触发」与「刚触发、冷却中」：Linux 上
    # time.monotonic() 起点在容器/刚开机时可能 < cooldown，若用 last==0 当哨兵，
    # now - 0 < cooldown 会把首次触发误判成冷却期内吞掉（Android 端同口径）。
    if not G.combo_trigger_armed or (
            G.combo_trigger_fired and now - G.combo_trigger_last < cooldown):
        return None
    G.combo_trigger_armed = False
    G.combo_trigger_fired = True
    G.combo_trigger_last = now
    G.closed_loop_events.append({
        "t": time.strftime("%H:%M:%S"),
        "mono": now,
        "session_id": G.test_seq if G.test_open else None,
        "metric": metric, "op": op, "threshold": threshold,
        "value": round(value, 4), "action": action, "samples": samples,
    })
    log_event("config", "闭环触发：%s %s %s（实测 %s）→ %s"
              % (metric, op, threshold, value, action))
    return action


async def _combo_runner(combo):
    """按 steps 顺序换场景：每段跑满它的时长后自动切下一段。

    循环由 combo['loop'] 决定；不循环就停在最后一段（用户既然排了队，播完保持末段
    比自动回到直连更符合预期 —— 他还在用这个网络环境看 App 的反应）。
    """
    key = P.COMBO_KEY_PREFIX + combo["id"]
    steps = combo["steps"]
    try:
        while True:
            # 这一轮真正播出去的段数。全失效时必须主动退出：循环组合会每轮跳过
            # 唯一的等待点（_sleep_step），for 循环空转、while 里没有一次 await，
            # 整个 asyncio 事件循环被占住 —— 代理和控制接口一起失去响应，
            # 表现是「点了开始弱网，界面和 App 全卡死」。
            played = 0
            for i, st in enumerate(steps):
                try:
                    prof = P.scene_profile(st["key"])
                except Exception:
                    # 这一段的场景被删了 / key 不认识：跳过它，别把整个组合带崩
                    log("组合「%s」第 %d 段的场景不可用，已跳过" % (combo["name"], i + 1))
                    continue
                played += 1
                dur = step_seconds(st)
                G.combo_step = i
                G.combo_deadline = time.time() + dur
                await set_profile(prof, key)     # 不经 select_scene：那是手动切场景的入口
                G.limit_on = has_limits(prof)    # 直连段不假装「弱网已开启」
                # 闭环只看当前段：上一段的高延迟/丢包命中若留在窗口里，新段第 1 秒
                # 就会被判越阈（例如「4G 弱网 → 5G 正常，仍慢就停止」直接停在新段开头）
                G.rtt_samples.clear()
                G.loss_hits.clear()
                S.reset_down_byte_samples()
                fault_base = dict(G.fault_cum)
                # 段内回落重新武装；combo_trigger_fired / last 不在此重置，
                # 否则 cooldown_sec 会在切到新段时失效、条件仍满足就连跳。
                G.combo_trigger_armed = True
                timeline = _sleep_step
                if len(inspect.signature(timeline).parameters) >= 3:
                    action = await timeline(
                        dur, combo["id"],
                        lambda: _trigger_action(combo, fault_base))
                else:
                    action = await timeline(dur, combo["id"])
                if action == "stop":
                    G.combo_deadline = 0
                    keep_key = G.preset_key
                    # 不能在此调 stop_combo()：它会 cancel 并 await 当前任务自身。
                    # 与手动关闭限速（set_limit(False)）同口径：撤参数回直连、关开关、
                    # 封账会话；preset_key 保留以便再次点「开启」复原。
                    await set_profile(default_profile(), keep_key)
                    G.limit_on = False
                    SE.end_test_session()
                    log_event("config", "闭环触发停止组合「%s」，已停止弱网回直连（原第 %d 段）"
                              % (combo["name"], i + 1))
                    return
                if P.find_combo(combo["id"]) is None:
                    # 播放途中被删掉了：到这里就停，不能再替它改参数
                    log("组合「%s」已被删除，停止播放" % combo["name"])
                    return
            if played == 0:
                log("[WeakNet] 组合「%s」的所有段都已失效，停止播放" % combo["name"])
                log_event("config", "组合「%s」里的场景都已不可用（可能已被删除），已停止播放"
                          % combo["name"])
                return
            if not combo.get("loop"):
                G.combo_deadline = 0             # 播完了：界面上的倒计时收掉
                if not has_limits(G.profile):
                    # 末段是直连：这一轮测试到此结束，别让后续直连流量继续计入
                    SE.end_test_session()
                log_event("config", "组合「%s」播放完毕，停在最后一段" % combo["name"])
                return
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log("组合播放异常：" + repr(e))
    finally:
        # 正常播完 / 出错退出后要把「正在播放」的状态收起来；
        # stop_combo 已经把 G.combo_task 置空了，那时这里不该再动别的字段
        if G.combo_task is asyncio.current_task():
            G.combo_task = None
            G.combo_id = None
            G.combo_step = -1
            G.combo_deadline = 0


async def _sleep_step(dur, cid, on_tick=None):
    """睡满一段，但每 0.5s 醒一次看组合还在不在：删掉后不该傻等到这段跑完

    计时用**单调钟**：这段的时长是「跑多久」，不是「日历上的哪一刻」。用墙上
    时间的话，系统校时把时钟回拨 10 分钟，一个 1 分钟的段会跑 11 分钟；快进
    则直接跳过整段。界面上的倒计时仍用 combo_deadline（墙上时间），偏差只影响
    显示，不影响实际播放。
    """
    end = time.monotonic() + max(0, dur)
    while True:
        rest = end - time.monotonic()
        if rest <= 0:
            return
        await asyncio.sleep(min(0.5, rest))
        if on_tick is not None:
            action = on_tick()
            if action:
                return action
        if P.find_combo(str(cid)) is None:
            return


async def start_combo(cid):
    """立刻按这个组合开始播放（弱网必须已经开着，否则给组合对象会让流量被偷偷限住）

    整支组合一段都播不了时抛 ValueError —— 让调用方明确告诉用户，而不是启动一个
    每轮什么都不做、还占着事件循环的空播放器。
    """
    combo = P.find_combo(cid)
    if combo is None:
        raise KeyError(cid)
    if not P.combo_playable_steps(combo):
        raise ValueError("组合「%s」里的场景都已不可用（可能已被删除），无法播放"
                         % combo["name"])
    await stop_combo()                    # 换组合时先掐掉上一支，避免两个 Task 抢着改参数
    # 新一轮手动开启：重置上一轮遗留的冷却计时与触发标记
    G.combo_trigger_last = 0.0
    G.combo_trigger_armed = True
    G.combo_trigger_fired = False
    G.combo_id = combo["id"]
    G.combo_step = -1
    G.combo_task = asyncio.create_task(_combo_runner(combo))
    log_event("config", "开始播放组合「%s」：%s" % (combo["name"], P.combo_summary(combo)))
    return combo


async def select_combo(cid):
    """选中一个组合：弱网已开启就从第一段开始播，没开启只记下来（同 select_scene 规则）"""
    combo = P.find_combo(cid)
    if combo is None:
        raise KeyError(cid)
    if not P.combo_playable_steps(combo):
        # 先校验再改 preset_key：否则会留下一个指向「播不了的组合」的选中态
        raise ValueError("组合「%s」里的场景都已不可用（可能已被删除）" % combo["name"])
    G.preset_key = P.COMBO_KEY_PREFIX + combo["id"]
    if not G.limit_on:
        # 还没开始测试：把组合的末段参数记下来没意义，这里只记「选了它」，
        # 等用户点「开启限速」时 set_limit 会认出 c: 前缀并开始播放
        G.combo_id = combo["id"]
        G.combo_step = -1
        return False
    await start_combo(combo["id"])
    return True


async def delete_combo_and_stop(cid):
    """删除一支组合，并在它是当前播放 / 选中项时一并停播、切回直连。

    把「删当前播放的组合」收口到引擎侧统一约定（docs/op-matrix.md 遗留 #1）：
    控制口、GUI、以及未来新增的共享导入覆盖入口都走这一个函数，不再各自
    判断 active、各自 stop_combo，避免漏停导致 preset_key 悬挂指向已删组合、
    弱网参数无限期残留。返回 (是否删掉, 剩余列表)。
    """
    cid = str(cid)
    combo = P.find_combo(cid)
    active = (str(G.combo_id) == cid
              or G.preset_key == P.COMBO_KEY_PREFIX + cid)
    ok, left = P.delete_combo(cid) if combo else (False, P.get_combos())
    if ok:
        if active:
            # set_profile 会把 preset_key 置 direct、limit_on 置 False
            await stop_combo()
            await set_profile(default_profile(), "direct")
            log_event("config", "删除组合后切回直连")
        log_event("config", "删除弱网组合：" + combo["name"])
    return ok, left


async def stop_combo():
    """停掉正在播放的组合（换场景 / 关限速 / 删组合时都要走这里）"""
    task = G.combo_task
    G.combo_task = None
    G.combo_id = None
    G.combo_step = -1
    G.combo_deadline = 0
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


def combo_state():
    """给界面看的播放进度：None=没在播；否则 {name, step, total, left}"""
    if G.combo_task is None or G.combo_id is None:
        return None
    combo = P.find_combo(G.combo_id)
    if combo is None:
        return None
    return {"id": combo["id"], "name": combo["name"],
            "step": G.combo_step + 1, "total": len(combo["steps"]),
            "left": max(0, int(G.combo_deadline - time.time())),
            "loop": bool(combo.get("loop")),
            "trigger": P.combo_trigger_text(combo)}


async def set_limit(on):
    """限速总开关。

    关闭不是丢掉用户选的场景：preset_key 保留，下次开启直接复原，
    免得每次开关都要重选一遍。开启时若当前是「直连」，就按 preset_key 重建。
    """
    on = bool(on)
    key = G.preset_key
    if on:
        if str(key).startswith(P.COMBO_KEY_PREFIX):
            # 选中组合又没开始播放的情形（典型：选了组合后点了停止，再点开启）
            try:
                await start_combo(key[len(P.COMBO_KEY_PREFIX):])
            except KeyError:
                log("选中的组合已不存在，已切回上一次的场景")
                await set_profile(G.last_profile or default_profile(), "custom")
                # 兜底换来的场景可能本来就是全零（从没测过 / 用户上次选的是直连）：
                # 这时再置 True 就是「显示已开启、实际直连」。开关按实际参数落，
                # 与 select_scene 同口径；用户显式点开启的意图由下面的 else 分支保留。
                G.limit_on = has_limits(G.profile)
                return G.limit_on
            except ValueError as e:
                # 组合还在，但里面的场景全被删了：不能开一个空播放器
                log("[WeakNet] %s；已切回上一次的场景" % (e,))
                log_event("config", "组合里的场景都已不可用，已切回上一次的场景")
                await set_profile(G.last_profile or default_profile(), "custom")
                G.limit_on = has_limits(G.profile)
                return G.limit_on
        else:
            # 停止态调过的参数优先：key 相同才认，避免拿上一次的草稿套到
            # 另一支场景上。没有草稿时才按预设 / 最后生效场景复原。
            if G.pending_profile is not None and G.pending_key == key:
                prof = dict(G.pending_profile)
            else:
                try:
                    prof = P.build_preset_profile(key)
                except Exception:
                    # key 是 "custom"（自定义参数）一类没有预设可查的情况：
                    # 用最后一次生效过的场景复原，避免开启时把用户调好的参数冲掉
                    prof = G.last_profile or default_profile()
            await set_profile(prof, key)
    else:
        # 关闭前把「运行中调过的参数」记成草稿：否则再开启会按预设重建，
        # 用户刚调好的值被静默覆盖（真机路径：选 4G → 把延迟调到 800 →
        # 停一下再开，回到预设的 60ms，前后两次测的不是同一套参数）。
        # 停止态调参已由 select_scene 存草稿，这里补上「运行中调参」那一半。
        # 组合 key 不存：下一段会由播放器重新给参数，草稿反而会盖掉它。
        if not str(key).startswith(P.COMBO_KEY_PREFIX) and has_limits(G.profile):
            G.pending_profile = dict(G.profile)
            G.pending_key = key
            I.save_draft(G.pending_profile, key)
        SE.end_test_session()                 # 截止时刻封账：后续排队投递不算本次
        await stop_combo()                 # 关掉限速时组合不能继续在后台换场景
        await set_profile(default_profile(), key)
    G.limit_on = on                     # 覆盖 set_profile 的推断：自定义全零也算「已开启」
    if G.limit_on:
        # 自定义全零（显式选择）时 set_profile 不认为「有弱网」，不会开会话；
        # 只要用户点了开启，本次测试仍要有个基线，报告才不会被历史流量污染。
        SE.ensure_test_session()
    else:
        SE.end_test_session()
    return G.limit_on


async def restart_proxy(host):
    """切换监听地址：优先「先绑新的、成功后再关旧的」，失败时保持旧监听可用。

    旧实现先 close 再 bind：端口被占用 / 权限不足时 bind 抛错，旧监听已经没了，
    而 G.proxy_host 也被改成目标值 —— 界面显示新地址，实际哪都连不上。
    这里先尝试直接绑；Windows 上同端口换绑可能因旧监听占用而失败，再退回
    「关旧→绑新」，若新地址仍绑不上，就把旧地址重新绑回来再抛错。
    """
    old = G.proxy_server
    old_host = G.proxy_host
    port = G.proxy_port

    async def _bind(h):
        return await asyncio.start_server(handle_proxy, h, port, limit=1 << 20)

    new = None
    try:
        new = await _bind(host)
    except OSError:
        if old is None:
            raise
        try:
            old.close()
            await old.wait_closed()
        except Exception:
            pass
        G.proxy_server = None
        try:
            new = await _bind(host)
        except OSError:
            # 新地址绑不上：把旧监听恢复回来，别让用户「切一下就不能用」
            try:
                G.proxy_server = await _bind(old_host)
                G.proxy_host = old_host
                log_event("error", "切换监听为 %s:%d 失败，已恢复 %s:%d"
                          % (host, port, old_host, port))
            except OSError:
                G.proxy_server = None
                log_event("error", "切换监听为 %s:%d 失败，且无法恢复 %s:%d"
                          % (host, port, old_host, port))
            raise
    G.proxy_server = new
    G.proxy_host = host
    if old is not None:
        try:
            old.close()
            await old.wait_closed()
        except Exception:
            pass
    if host not in ("127.0.0.1", "localhost", "::1"):
        log_event("config", "局域网代理已开启（同网段设备可直连 %s:%d）"
                  % (host, G.proxy_port))
    # 返回**实际**监听地址：失败路径会把旧监听恢复回来，调用方不能假设
    # 「传什么就成什么」——GUI 要按这个值决定提示文案。
    return G.proxy_host
