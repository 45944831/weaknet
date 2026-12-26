# -*- coding: utf-8 -*-
"""L1 组合存储：用户自定义场景与弱网组合的增删改查、落盘、分享段映射。

为什么独立成模块
----------------
门面 `weaknet.py` 里这块 797 行，是最大的职责块（门禁上限 800，余量只剩 3 行）。
它只依赖更上游的底座：`wn_base` 的日志、`wn_conf` 的规格常量、`wn_spec` 的判定、
`wn_state` 的 `G`、`wn_scope` 的事件环 —— 没有任何一条引用指向 L2~L5，
所以可以整块搬出来而不成环。

依赖方向（单向，`tests/_t_import_order.py` 守着）：
    wn_base / wn_conf / wn_spec / wn_state / wn_scope  →  wn_preset  →  weaknet

两条容易踩的语义
----------------
* 本模块有两个**可变模块状态**：`_PRESET_FILES`（候选存档路径，解析后缓存）
  与 `_seeded`（出厂默认是否已播种）。`setattr` 只改目标模块的 `__dict__`，
  所以改门面的 `weaknet._PRESET_FILES` 不会影响这里的读取，测试必须打本模块。
* `log` / `log_event` 分别来自 `wn_base` / `wn_scope`；本模块自己**不**持有
  日志 sink，否则会和它们各写一份缓冲区到同一个文件。
"""
import json
import math
from wn_store import atomic_json, read_json
import os
import random
import time
from pathlib import Path

from wn_base import _app_dir, log
from wn_conf import (CL_ACTIONS, CL_COOLDOWN_SEC, CL_METRICS, CL_MIN_SAMPLES,
                     CL_OPS, CL_WINDOW_SEC, DEFAULT_COMBOS, DEFAULT_SCENES,
                     DEFAULT_SEED, MAX_COMBO_STEPS, NAME_MAX, PARAM_MINS,
                     PRESETS, PROF_LIMITS, STEP_MAX_MINUTES, STEP_MAX_SECONDS)
from wn_scope import log_event
from wn_spec import default_profile, limit_item_name
from wn_state import G




from wn_notes import (  # noqa: F401
    CL_ACTION_LABELS, CL_METRIC_LABELS, cl_action_labels, cl_code_to_label,
    cl_label_to_code, cl_metric_labels, closed_loop_parts, combo_doc_parts,
    split_param_note, _split_sentences, step_seconds, step_text)


def build_preset_profile(key):
    # "u:<id>" = 用户自定义场景（自定义栏），其余为内置预设
    if isinstance(key, str) and key.startswith("u:"):
        return build_user_profile(key)
    name, _cat, extra = PRESETS[key]
    prof = default_profile(name)
    prof.update(extra)
    return prof


# --------------------------------------------------------------------------
# 用户自定义场景（自定义栏）
#
# 用户把自己调好的一组参数命名保存后，会像内置预设一样出现在界面上，
# 点一下即可切换；不需要了可以直接删除。参数存 JSON：
#   源码运行 → 脚本目录；EXE 运行 → EXE 同目录（便于备份与随包携带）；
#   目录不可写（例如装在 Program Files）→ 自动退回 ~/.weaknet/。
# --------------------------------------------------------------------------

_PRESET_FILES = None
USER_PRESET_KEY_PREFIX = "u:"


def _preset_files():
    """候选存储位置，按优先级排列"""
    global _PRESET_FILES
    if _PRESET_FILES is None:
        cands = []
        try:
            cands.append(_app_dir() / "weaknet_presets.json")
        except Exception:
            pass
        try:
            cands.append(Path(os.path.expanduser("~")) / ".weaknet" / "weaknet_presets.json")
        except Exception:
            pass
        _PRESET_FILES = cands or [Path("weaknet_presets.json")]
    return _PRESET_FILES


def _new_pid(used):
    """生成一个未占用的短 id"""
    while True:
        pid = "%08x" % random.getrandbits(32)
        if pid not in used:
            return pid


# 自定义参数的上下限来自 spec 的 params（PROF_LIMITS 在上面统一构建）。

# 每个参数的注释来自 spec 的 param_notes。


# 说明文案的固定结构：第一段讲「这项是干什么的」，第二段讲「坑在哪」。
# 界面上必须分开显示 —— 糊成一坨谁也分不清哪句是提醒
#（_t_param_notes.py 断言每条都是两段，文案两端逐字比对，所以结构不能随意改）。




def _norm_user_profile(name, prof):
    """把外部传入的参数收敛成完整 profile：只接受已知数值字段，并夹到合理区间。

    光做「负值归零」是不够的 —— 丢包率 999、下单比延迟 99999 这类值虽然「非负」，
    落到引擎里会变成「每个包都丢 / 睡死几十秒」，看起来和真断网没区别，
    用户却以为自己保存的是 30% 丢包。这里统一夹一次。
    """
    p = default_profile(name)
    for k, v in (prof or {}).items():
        if k in p and k != "name" and isinstance(v, (int, float)) and not isinstance(v, bool):
            # NaN 必须显式拦掉，不能指望下面的夹取：`json.loads` 默认接受
            # 非标准的 `NaN` 字面量，而 `min(max(MIN, nan), MAX)` 之所以还能
            # 得到 0，全靠 max 的第一个实参是有限常量（`max(0, nan)` 返回 0，
            # `max(nan, 0)` 返回 nan）。参数顺序一改就漏，且 NaN 落进引擎会让
            # 所有比较恒为 False（丢包永不触发、带宽夹取失效）。Android 端
            # clampNum / pct 都写了显式 isNaN 判断，这里对齐（`v != v` 即 NaN）。
            if v != v:
                continue
            # 下限也来自 spec：目前只有「丢包突发」不是 0，夹到 0 会让
            # 「1 块 = 不聚合」的语义变成「0 块」，引擎侧还得再兜一次
            p[k] = min(max(PARAM_MINS.get(k, 0), v), PROF_LIMITS.get(k, v))
    return p


def load_user_presets():
    """读取磁盘上的自定义场景 → [{"id","name","profile"}]。文件不存在/损坏返回 []"""
    for f in _preset_files():
        try:
            if not (f.exists() or Path(str(f) + ".bak").exists()):
                continue
            data = read_json(f)
        except Exception as e:
            # 静默 continue 会让「自定义场景全没了」变成一个查不出来的现象：
            # 文件损坏、权限不足、磁盘满都长一个样。至少留一行可检索的日志。
            log("自定义场景读取失败（%s）：%r" % (f, e))
            continue
        raw = data.get("items") if isinstance(data, dict) else data
        out = []
        for it in (raw or []):
            try:
                name = limit_item_name(it.get("name"))
                if not name:
                    continue
                # 老存档里可能有超长名字：截断后撞名的按重名规则加序号，
                # 免得列表出现两条一模一样的名字分不清
                name = _unique_name(out, name)
                out.append({"id": str(it.get("id") or ""),
                            "name": name,
                            "profile": _norm_user_profile(name, it.get("profile"))})
            except Exception:
                continue
        # 历史脏数据可能缺 id，补上再回写一次
        ids = {x["id"] for x in out if x["id"]}
        for x in out:
            if not x["id"]:
                x["id"] = _new_pid(ids)
                ids.add(x["id"])
        return out
    return []


def _items_payload(items):
    return [{"id": it["id"], "name": it["name"], "profile": it["profile"]} for it in items]


def _combos_payload(combos=None):
    """弱网组合列表的对外形态：id/name/loop/summary/steps。

    字段名与 Android 端 MyCombos.toJsonArray 对齐 —— 同一套脚本在两端都能跑，
    不用为平台各写一份解析。summary 是一行人类可读的段序说明。
    """
    if combos is None:
        combos = get_combos()
    out = []
    for c in combos:
        row = {"id": c["id"], "name": c["name"], "loop": bool(c.get("loop")),
               "summary": combo_summary(c),
               "steps": [{"key": s["key"],
                          "minutes": _safe_int(s.get("minutes", 0), 0),
                          "seconds": _safe_int(s.get("seconds", 0), 0)}
                         for s in c.get("steps", [])]}
        t = c.get("trigger")
        if t:
            row["trigger"] = dict(t)
        out.append(row)
    return out


def _dump_store(items=None, combos=None):
    """把自定义场景与弱网组合一起写回磁盘（两者共用一个文件）"""
    if items is None:
        items = get_user_presets()
    if combos is None:
        combos = get_combos()
    # seed 是「这轮出厂默认已经注入过」的凭据：用户把默认项全删了也不该在下次
    # 启动时复活，所以标记必须跟着每次写盘一起落下去。
    payload = json.dumps({"version": 1,
                          "seed": DEFAULT_SEED,
                          "items": _items_payload(items),
                          "combos": _combos_payload(combos)},
                         ensure_ascii=False, indent=2).encode("utf-8")
    for f in _preset_files():
        try:
            if f.parent and not f.parent.exists():
                f.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(f, json.loads(payload), backup=True)
            return True
        except Exception as e:
            log("写入 %s 失败：%r" % (f, e))
            continue
    return False


def _dump_user_presets(items):
    """写回磁盘（挑第一个可写的位置）。失败返回 False"""
    return _dump_store(items=items)


# --------------------------------------------------------------------------
# 出厂默认（5 支自定义场景 + 5 支弱网组合）
#
# 只在「这台机器第一次跑这个 seed」时注入一次，写进的仍是普通用户条目：
# 能改、能删、能共享，删掉后不会在下次启动复活。判定靠存储文件里的 seed 字段，
# 不靠「列表是不是空的」——否则用户把自己建的全删了，默认项就会自己长回来。
#
# 已有存档一律保留（升级上来的用户也有自己的场景与组合），只在末尾追加，
# 同名跳过。默认组合只引用内置预设 key：自定义场景 id 是各端现编的，
# 跨端对不上，写进组合会变成「已删除的场景」。
# --------------------------------------------------------------------------

_seeded = False


def _store_seeded():
    """磁盘上的存档是否已经打过本轮 seed 标记（损坏的文件跳过，与 load_* 一致）"""
    for f in _preset_files():
        try:
            if not (f.exists() or Path(str(f) + ".bak").exists()):
                continue
            data = read_json(f)
        except Exception:
            continue
        return isinstance(data, dict) and data.get("seed") == DEFAULT_SEED
    return False


def _ensure_seeded():
    """首次访问用户数据时注入出厂默认；get_user_presets / get_combos 都会先过这里。

    本函数里的 load_combos / norm_combo_steps / _dump_store 定义在文件更下方，
    但调用发生在模块加载完毕之后，所以顺序不影响。
    """
    global _seeded
    if _seeded:
        return
    _seeded = True
    if _store_seeded():
        return

    items = load_user_presets()
    combos = load_combos()
    used = {x["id"] for x in items} | {c["id"] for c in combos}
    names = {x["name"] for x in items}
    cnames = {c["name"] for c in combos}
    added = [0, 0]

    for d in DEFAULT_SCENES:
        name = limit_item_name(d.get("name"))
        if not name or name in names:
            continue
        pid = _new_pid(used)
        used.add(pid)
        items.append({"id": pid, "name": name,
                      "profile": _norm_user_profile(name, d.get("params"))})
        names.add(name)
        added[0] += 1

    for d in DEFAULT_COMBOS:
        name = limit_item_name(d.get("name"))
        if not name or name in cnames:
            continue
        steps = norm_combo_steps(d.get("steps"))
        if not steps:
            continue
        cid = _new_pid(used)
        used.add(cid)
        # 示例组合可带闭环规则：走与共享/API 同一条 norm_combo_trigger 白名单，
        # 非法规则直接丢掉（当普通组合用），不让出厂默认塞进永不触发的死规则。
        trigger = norm_combo_trigger(d.get("trigger"))
        combo = {"id": cid, "name": name,
                 "loop": bool(d.get("loop")), "steps": steps}
        if trigger:
            combo["trigger"] = trigger
        combos.append(combo)
        cnames.add(name)
        added[1] += 1

    # 先落内存再写盘：_dump_store → combo_summary → scene_name 会反查自定义场景，
    # 缓存没就绪会绕回 get_user_presets 读到空列表。
    G.user_presets = items
    G.combos = combos
    _dump_store(items, combos)        # 无论有没有追加都要写标记，避免每次启动重扫
    if added[0] or added[1]:
        log("已载入出厂默认：%d 支自定义场景、%d 支弱网组合" % (added[0], added[1]))


def get_user_presets():
    """内存缓存的自定义场景列表（首次调用时从磁盘加载并注入出厂默认）"""
    _ensure_seeded()
    if G.user_presets is None:
        G.user_presets = load_user_presets()
    return G.user_presets


def find_user_preset(pid):
    pid = str(pid)
    for it in get_user_presets():
        if it["id"] == pid:
            return it
    return None


def _find_preset_by_name(name):
    """按名字找自定义场景（忽略大小写与首尾空白）。

    被 `_resolve_shared_step` 调用，属 L1 组合块；留在 L4 会形成反向引用。
    """
    for it in get_user_presets():
        if it["name"].strip().lower() == str(name or "").strip().lower():
            return it
    return None


def build_user_profile(key):
    """key（'u:<id>' 或裸 id）→ 完整 profile"""
    it = find_user_preset(key[2:] if str(key).startswith(USER_PRESET_KEY_PREFIX) else key)
    if it is None:
        raise KeyError(key)
    prof = default_profile(it["name"])
    prof.update(it["profile"])
    prof["name"] = it["name"]
    return prof


def _unique_name(items, name, self_id=None):
    """同名自动加序号，避免列表里出现两个一样名字分不清。

    加后缀也要守住 NAME_MAX：10 字满了就先截短基础名再拼 " (2)"，
    否则自动去重反而造出一条超长名字。
    """
    name = limit_item_name(name)
    others = {it["name"] for it in items if it["id"] != self_id}
    if name not in others:
        return name
    for i in range(2, 100):
        suffix = f" ({i})"
        cand = name[:NAME_MAX - len(suffix)].rstrip() + suffix
        if cand not in others:
            return cand
    return limit_item_name(f"{name} {int(time.time())}")


def upsert_user_preset(name, prof, pid=None):
    """新增或覆盖一条自定义场景，返回 (item, items)"""
    items = get_user_presets()
    name = limit_item_name(name, "自定义")
    item = find_user_preset(pid) if pid else None
    if item is None:
        item = {"id": _new_pid({it["id"] for it in items}), "name": "", "profile": None}
        items.append(item)
    item["name"] = _unique_name(items, name, item["id"])
    item["profile"] = _norm_user_profile(item["name"], prof)
    ok = _dump_user_presets(items)
    if not ok:
        log("保存自定义场景失败（存储位置均不可写）")
    return item, items


def delete_user_preset(pid):
    """删除一条自定义场景，返回 (是否删掉, 剩余列表)"""
    items = get_user_presets()
    pid = str(pid)
    left = [it for it in items if it["id"] != pid]
    if len(left) == len(items):
        return False, items
    # 删之前先看谁在用：这些组合里的对应段会变成空段，循环组合甚至可能整轮无段可播。
    # 不提示的话，用户只会发现「我的组合播不动了」，却找不到原因。
    try:
        hits = combos_using_scene(pid)
        if hits:
            log("[WeakNet] 删除场景后，以下组合有段失效：%s"
                % "；".join("%s（第 %s 段）" % (h["name"], ",".join(map(str, h["steps"])))
                            for h in hits))
            log_event("config", "删除场景影响 %d 支组合：%s"
                      % (len(hits), "、".join(h["name"] for h in hits)))
    except Exception:
        pass
    G.user_presets = left
    ok = _dump_user_presets(left)
    if not ok:
        log("删除自定义场景后写盘失败（改动仅存在于本次运行）")
    return True, left


# --------------------------------------------------------------------------
# 弱网组合：多支场景按顺序自动播放
#
# 一次「地铁通勤」通常是好几段 Different 网络（进站 5G → 隧道掉到 4G 弱网 → 站间
# 断一下），手动跟着点不现实，所以让用户把几支场景排好队、每段给个时长存下来，
# 点一下就自动按序播放。存在自定义场景同一个文件里（combos 段），重装跟着留着。
# --------------------------------------------------------------------------

COMBO_KEY_PREFIX = "c:"
# 组合上限（段数 / 单段分秒）来自 spec 的 combo。






def default_min_samples(threshold, op):
    """未显式指定 min_samples 时的默认值（与 Android Trigger.defaultMinSamples 同口径）。

    fault_count / loss_hits 的样本数就是命中次数本身：规则写「故障 >= 2 即停」
    却默认要满 3 个样本时，第 2 次故障会被样本门槛挡住、第 3 次才触发。
    因此 ">=" 取 min(CL_MIN_SAMPLES, max(1, ceil(threshold)))；"<=" 保持 spec 默认。
    """
    if op == ">=":
        try:
            th = float(threshold)
        except (TypeError, ValueError):
            return CL_MIN_SAMPLES
        if math.isfinite(th) and th >= 0:
            return max(1, min(CL_MIN_SAMPLES, int(math.ceil(th))))
    return CL_MIN_SAMPLES


def norm_combo_trigger(trigger):
    """把外部传入的闭环规则收敛成合法字典；不合法返回 None。

    白名单来自 spec，避免控制口 / 共享数据塞进未知指标后在播放器里变成
    「写了规则但永远不触发」。缺项用 spec 默认值补齐，老组合没有该字段时
    返回 None，保持四字段旧结构不变。
    """
    if not isinstance(trigger, dict) or not trigger:
        return None
    metric = str(trigger.get("metric") or "")
    op = str(trigger.get("op") or "")
    action = str(trigger.get("action") or "next")
    if metric not in CL_METRICS or op not in CL_OPS or action not in CL_ACTIONS:
        return None
    raw_threshold = trigger.get("threshold")
    if isinstance(raw_threshold, bool):
        return None
    try:
        threshold = float(raw_threshold)
    except (TypeError, ValueError):
        return None
    # NaN 会绕过下面两个比较（NaN < 0 与 NaN > 1000000 都为 False），
    # 存进去就是一条「写了规则但永远不触发」的死规则；±inf 也一并拦掉。
    if not math.isfinite(threshold) or threshold < 0 or threshold > 1000000:
        return None

    def _int(key, default, lo, hi):
        try:
            return max(lo, min(hi, int(trigger.get(key, default))))
        except (TypeError, ValueError):
            return default

    return {"metric": metric, "op": op, "threshold": threshold,
            "action": action,
            "window_sec": _int("window_sec", CL_WINDOW_SEC, 1, 3600),
            "min_samples": _int("min_samples", default_min_samples(threshold, op), 1, 100),
            "cooldown_sec": _int("cooldown_sec", CL_COOLDOWN_SEC, 0, 600)}


def combo_trigger_text(combo):
    """闭环规则的一行说明（界面 / 日志用）"""
    t = (combo or {}).get("trigger")
    if not t:
        return ""
    metric = {"rtt_ms": "RTT", "loss_hits": "丢包次数",
              "fault_count": "故障次数", "jitter_ms": "抖动",
              "throughput_kbps": "下行吞吐"}.get(t.get("metric"), t.get("metric"))
    return "%s %s %s → %s" % (metric, t.get("op"), t.get("threshold"),
                              "下一段" if t.get("action") == "next" else "停止")


def norm_combo_steps(steps, rejected=None):
    """把外部传入的步骤收敛成合法列表：丢掉没有场景 / 时长全空的段，超上限的裁掉。

    rejected 传入一个 list 时，被丢掉的段会以 {"index": 原序号(从 1 起),
    "reason": str, "key": str} 记进去，调用方据此提示用户哪一段有问题。

    组合里不允许再选另一支组合（COMBO_KEY_PREFIX 开头的 key）：播放器是按段/steps
    线性推进的，套一层嵌套它既不会展开也不会报错，只会把这一段静默跳过 —— 用户排的
    第 2 段凭空不见最难排查，所以在入库这一层就掐死。
    """
    out = []
    for i, s in enumerate(steps or [], 1):
        try:
            key = str(s.get("key") or "").strip()
        except Exception:
            continue
        if key.startswith(COMBO_KEY_PREFIX):
            # 嵌套组合一律不要：见上面 docstring 的说明
            if isinstance(rejected, list):
                rejected.append({"index": i, "key": key, "reason": "combo"})
            continue
        if not key:
            continue
        mi = 0
        se = 0
        try:
            mi = max(0, min(STEP_MAX_MINUTES, int(s.get("minutes", 0) or 0)))
        except Exception:
            pass
        try:
            se = max(0, min(STEP_MAX_SECONDS, int(s.get("seconds", 0) or 0)))
        except Exception:
            pass
        if mi <= 0 and se <= 0:
            continue                       # 分秒都填 0 的段没法定时，等于没排
        out.append({"key": key, "minutes": mi, "seconds": se})
        if len(out) >= MAX_COMBO_STEPS:
            break
    return out


def load_combos():
    """读取磁盘上的弱网组合 → [{"id","name","loop","steps"}]。文件不存在/损坏返回 []"""
    for f in _preset_files():
        try:
            if not (f.exists() or Path(str(f) + ".bak").exists()):
                continue
            data = read_json(f)
        except Exception as e:
            log("弱网组合读取失败（%s）：%r" % (f, e))
            continue
        raw = data.get("combos") if isinstance(data, dict) else None
        out = []
        for c in (raw or []):
            try:
                name = limit_item_name(c.get("name"))
                if not name:
                    continue
                steps = norm_combo_steps(c.get("steps"))
                if not steps:              # 全被拦掉的空壳组合没必要显示
                    continue
                name = _unique_name(out, name)
                item = {"id": str(c.get("id") or ""), "name": name,
                        "loop": bool(c.get("loop")), "steps": steps}
                trigger = norm_combo_trigger(c.get("trigger"))
                if trigger:
                    item["trigger"] = trigger
                out.append(item)
            except Exception:
                continue
        ids = {x["id"] for x in out if x["id"]}
        for x in out:
            if not x["id"]:
                x["id"] = _new_pid(ids)
                ids.add(x["id"])
        return out
    return []


def get_combos():
    """内存缓存的弱网组合（首次调用时从磁盘加载并注入出厂默认）"""
    _ensure_seeded()
    if G.combos is None:
        G.combos = load_combos()
    return G.combos


def find_combo(cid):
    cid = str(cid)
    for c in get_combos():
        if c["id"] == cid:
            return c
    return None


def scene_profile(key):
    """任意场景 key（内置 / 'u:<id>' 自定义）→ 完整 profile"""
    key = str(key)
    if key.startswith(USER_PRESET_KEY_PREFIX):
        return build_user_profile(key)
    return build_preset_profile(key)


def scene_name(key):
    """key → 显示名；查不到返回 key 本身（界面至少还能看出是哪一支）"""
    key = str(key)
    try:
        if key.startswith(COMBO_KEY_PREFIX):
            c = find_combo(key[len(COMBO_KEY_PREFIX):])
            return c["name"] if c else "已删除的组合"
        if key.startswith(USER_PRESET_KEY_PREFIX):
            return build_user_profile(key).get("name") or key
        return build_preset_profile(key).get("name") or key
    except Exception:
        return key


def upsert_combo(name, steps, loop=False, cid=None, trigger=None):
    """新增或覆盖一个组合，返回 (combo, combos)

    归一化后一段都不剩时（全是嵌套组合 / 全是空时长）**不落库**，返回
    (None, combos) 让调用方自己决定怎么提示。存一个 0 段的空壳组合毫无意义：
    播不了、点开是空的，还会在列表里占一行让人以为排好了。
    覆盖已有组合时原组合保持不变 —— 传了个空壳不该把人家排好的那支抹掉。
    """
    combos = get_combos()
    name = limit_item_name(name, "弱网组合")
    combo = find_combo(cid) if cid else None
    bad = []
    steps = norm_combo_steps(steps, bad)
    if bad:
        log("组合「%s」丢掉 %d 段：里面选的是别的组合（不允许嵌套）→ %s"
            % (name, len(bad), ", ".join("第 %d 段" % b["index"] for b in bad)))
    if not steps:
        log("组合「%s」没有一段可用，未保存" % name)
        return None, combos
    if combo is None:
        combo = {"id": _new_pid({c["id"] for c in combos}), "name": "",
                 "loop": False, "steps": []}
        combos.append(combo)
    combo["name"] = _unique_name(combos, name, combo["id"])
    combo["loop"] = bool(loop)
    combo["steps"] = steps
    if trigger is None:
        # 老入口（共享 / 老 GUI）不传这一项：保留已有规则，别把用户配的闭环悄悄抹掉
        pass
    else:
        t = norm_combo_trigger(trigger)
        if t:
            combo["trigger"] = t
        else:
            combo.pop("trigger", None)
    ok = _dump_store(combos=combos)
    if not ok:
        log("保存弱网组合失败（存储位置均不可写）")
    return combo, combos


def delete_combo(cid):
    """删除一个组合，返回 (是否删掉, 剩余列表)"""
    combos = get_combos()
    cid = str(cid)
    left = [c for c in combos if c["id"] != cid]
    if len(left) == len(combos):
        return False, combos
    G.combos = left
    ok = _dump_store(combos=left)
    if not ok:
        log("删除弱网组合后写盘失败（改动仅存在于本次运行）")
    return True, left


def combo_summary(combo):
    """一行说明：5G 0:30 → 4G 弱网 1:00 → …（界面列表/日志用）"""
    parts = []
    for s in combo.get("steps", []):
        parts.append("%s %s" % (scene_name(s["key"]), step_text(s)))
    tail = "（循环）" if combo.get("loop") else ""
    t = combo_trigger_text(combo)
    return " → ".join(parts) + tail + ("｜闭环：" + t if t else "")


def combo_missing_refs(steps):
    """列出引用了「不存在场景」的段号（1 起）。空列表 = 每段都能解析。

    自定义场景是按本机 id 存的，换机器、删场景、版本降级都会让 key 悬空。
    保存时不校验，用户就会存下一支「看着排好了、播起来全是空的」组合。
    """
    bad = []
    for i, s in enumerate(steps or [], 1):
        try:
            key = str((s or {}).get("key") or "").strip()
        except Exception:
            continue
        if not key:
            continue
        try:
            scene_profile(key)
        except Exception:
            bad.append(i)
    return bad


def combo_playable_steps(combo):
    """组合里当前还能播的段号（0 起）。场景已被删除的段不在其中。"""
    out = []
    for i, st in enumerate((combo or {}).get("steps") or []):
        try:
            scene_profile((st or {}).get("key"))
        except Exception:
            continue
        out.append(i)
    return out


def combos_using_scene(pid):
    """哪些组合引用了这条自定义场景 → [{"id","name","steps":[段号, 1 起]}]。

    删场景前先问这一句：删掉之后那些段会变成空段，循环组合甚至可能整轮无段可播。
    """
    key = USER_PRESET_KEY_PREFIX + str(pid)
    hits = []
    for c in get_combos():
        idx = [i for i, s in enumerate(c.get("steps") or [], 1)
               if str((s or {}).get("key") or "") == key]
        if idx:
            hits.append({"id": c["id"], "name": c["name"], "steps": idx})
    return hits


# --------------------------------------------------------------------------
# 共享契约：一段里引用的场景，对方机器上未必存在
#
# 组合里的每一段记的是「场景 key + 时长」。自定义 key 长这样 u:8f3a —— 这个 id 是
# 我这台机器存盘时现编的，推给别人时对方那一栏里根本没有这个 id，直接照搬过去会
# 解析成「已删除的场景」，组合看着收下了、播起来每段都是空的。所以：
#   自定义段 → 连同名字与整份参数快照一起推（与 items 里的自定义环境一个道理）；
#   内置段   → 带上名字，对方版本里没这一档时能把话说清楚而不是静默丢掉。
# --------------------------------------------------------------------------

def share_steps(combo):
    """组合内的段 → 可推送的形态（每段补齐 scene 名，自定义段额外带 profile）"""
    out = []
    for s in (combo or {}).get("steps", []):
        key = str(s.get("key") or "").strip()
        if not key:
            continue
        item = {"key": key,
                "minutes": max(0, _safe_int(s.get("minutes", 0), 0)),
                "seconds": max(0, _safe_int(s.get("seconds", 0), 0))}
        try:
            prof = scene_profile(key)
        except Exception:
            prof = None
        # 这是「段里引用的场景显示名」，不是用户给组合起的名字：内置预设
        # 最长 14 字（弱 Wi-Fi（隔墙/远端）），不能按 NAME_MAX 截，否则共享
        # 到对端按名字反查自定义场景时会对不上。只防脏数据撑爆协议包。
        item["scene"] = str((prof or {}).get("name") or key)[:40]
        if key.startswith(USER_PRESET_KEY_PREFIX):
            item["profile"] = dict(prof) if prof else None
        out.append(item)
    return out


def _share_clean(name, fallback=""):
    """共享段里的场景标签：压空白 + 协议限长（40）。

    注意不是「组合取名」——内置预设显示名最长 14 字，这里必须留够；
    用户给场景/组合起的名字一律走 limit_item_name（NAME_MAX）。
    """
    s = " ".join(str(name or "").split())[:40]
    return s or fallback


def _find_combo_by_name(name):
    target = str(name or "").strip().lower()
    for c in get_combos():
        if c["name"].strip().lower() == target:
            return c
    return None


def _resolve_shared_step(step):
    """把别人推来的一段映射到本机记录。（key, None）表示可用，丢段返回 (None, 原因)。

    这里会发生写库：对面用到的自定义场景我们这边没有时，按快照在本地建一条同名
    自定义场景 —— 组合是「一段引用某场景」，场景本体不落地这一段就无从播放。
    """
    key = str((step or {}).get("key") or "").strip()
    if not key or key.startswith(COMBO_KEY_PREFIX):
        return None, "嵌套组合"
    nm = _share_clean((step or {}).get("scene") or (step or {}).get("name"))
    snapshot = step.get("profile") if isinstance(step.get("profile"), dict) else None
    if key.startswith(USER_PRESET_KEY_PREFIX):
        if nm:
            it = _find_preset_by_name(nm)
            if it is not None:
                return USER_PRESET_KEY_PREFIX + it["id"], None
        if snapshot:
            nm = nm or "对方的环境"
            newit, _all = upsert_user_preset(nm, _norm_user_profile(nm, snapshot))
            return USER_PRESET_KEY_PREFIX + newit["id"], None
        return None, "缺场景参数"
    try:
        scene_profile(key)          # 本版本是否有这一档内置预设
        return key, None
    except Exception:
        pass
    # 版本差异（对方比我们新）：退一步按名字找本地同类场景，还找不到才丢
    if nm:
        it = _find_preset_by_name(nm)
        if it is not None:
            return USER_PRESET_KEY_PREFIX + it["id"], None
    return None, "本机没有「%s」这一档" % (nm or key)


def _safe_int(v, default=0):
    """把外部输入转成 int，失败返回 default。

    收件箱里的组合段来自对端推送，`minutes: "abc"` 这类畸形值以前会让
    `int()` 抛 ValueError；调用方（resolve_inbox）已经把条目从收件箱里
    pop 出来了，于是条目凭空消失、界面/HTTP 侧没有任何提示。
    """
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(v))
        except (TypeError, ValueError, OverflowError):
            return default


def _resolve_shared_steps(steps):
    """整份组合的段做本机映射，返回 (可用段, 被丢掉的说明列表)"""
    out, dropped = [], []
    for i, s in enumerate(steps or [], 1):
        if not isinstance(s, dict):
            continue
        key, why = _resolve_shared_step(s)
        if key is None:
            dropped.append("第%d段（%s）" % (i, why))
            continue
        out.append({"key": key,
                    "minutes": max(0, min(STEP_MAX_MINUTES,
                                             _safe_int(s.get("minutes", 0), 0))),
                    "seconds": max(0, min(STEP_MAX_SECONDS,
                                             _safe_int(s.get("seconds", 0), 0)))})
    return out, dropped

