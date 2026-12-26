"""Pure scene/combo note formatting; no runtime state or persistence."""
from wn_conf import CL_ACTIONS, CL_METRICS, CLOSED_LOOP_SPEC, STEP_MAX_MINUTES, STEP_MAX_SECONDS
from wn_spec import COMBO_DOC, COMBO_DOC_SEP, COMBO_EXAMPLES


def combo_doc_parts(doc=None):
    """把文档串拆回 (说明, 例子列表, 提醒列表)。例子每条 4 行。"""
    text = COMBO_DOC if doc is None else doc
    blocks = text.split(COMBO_DOC_SEP)
    if not blocks:
        return "", [], []
    intro = blocks[0]
    examples = []
    for b in blocks[1:len(COMBO_EXAMPLES) + 1]:
        lines = b.split("\n")
        if len(lines) < 4:
            continue
        examples.append({"name": lines[0], "desc": lines[1],
                         "effect": lines[2], "steps": lines[3]})
    tips = blocks[len(COMBO_EXAMPLES) + 1:]
    return intro, examples, tips


def closed_loop_parts():
    """闭环触发的界面文案：(intro, tips 列表)，直接来自 spec 单一真值源。

    spec.closed_loop 的 intro/tips 同时被 Android 的 SpecGen 生成成
    CL_INTRO/CL_TIPS，两端说明窗共用同一份文字，改一处即两端同步。
    """
    intro = str(CLOSED_LOOP_SPEC.get("intro") or "")
    tips = [str(t) for t in (CLOSED_LOOP_SPEC.get("tips") or [])]
    return intro, tips


def split_param_note(note):
    """把一段说明拆成 (作用段, 提醒条目列表)。

    第一段原样作为「作用」；第二段按句号切成一条条「提醒」。
    第二段常含并列的多个提醒（"和…的区别；两项可以叠加"），
    分条列出来比挤成一整行好读。

    只有一段时（老存档 / 自定义文案）退回按句切：首句当作用，其余当提醒。
    """
    text = str(note or "").strip()
    if not text:
        return "", []
    parts = [p.strip() for p in text.split("\n") if p.strip()]
    if not parts:
        return "", []
    if len(parts) == 1:
        sents = _split_sentences(parts[0])
        if not sents:
            return parts[0], []
        return sents[0], sents[1:]
    return parts[0], _split_sentences(" ".join(parts[1:]))


def _split_sentences(text):
    """按中文句号 / 问号 / 感叹号切句，保留标点。"""
    out, buf = [], ""
    for ch in str(text or ""):
        buf += ch
        if ch in "。！？":
            s = buf.strip()
            if s:
                out.append(s)
            buf = ""
    tail = buf.strip()
    if tail:
        out.append(tail)
    return out


def step_seconds(st):
    """一段跑多久（秒）。分秒都空时返回 0 —— 这种段在入库时会被丢掉"""
    try:
        mi = max(0, int(st.get("minutes", 0) or 0))
    except Exception:
        mi = 0
    try:
        se = max(0, int(st.get("seconds", 0) or 0))
    except Exception:
        se = 0
    return min(mi, STEP_MAX_MINUTES) * 60 + min(se, STEP_MAX_SECONDS)


def step_text(st):
    """界面上这段时长怎么写：「2 分 30 秒」"""
    mi = max(0, int(st.get("minutes", 0) or 0))
    se = max(0, int(st.get("seconds", 0) or 0))
    if mi and se:
        return "%d 分 %d 秒" % (mi, se)
    if mi:
        return "%d 分" % mi
    return "%d 秒" % se


# 闭环编辑器下拉标签：双端同一组中文文案，括号里保留代码方便对照文档。
CL_METRIC_LABELS = {
    "rtt_ms": "RTT 耗时 (rtt_ms)",
    "loss_hits": "丢包次数 (loss_hits)",
    "fault_count": "故障次数 (fault_count)",
    "jitter_ms": "抖动 (jitter_ms)",
    "throughput_kbps": "下行吞吐 (throughput_kbps)",
}
CL_ACTION_LABELS = {"next": "跳下一段 (next)", "stop": "停止 (stop)"}


def cl_metric_labels():
    """按 CL_METRICS 顺序返回下拉显示标签（与 Android MyCombos.metricLabels 同序）。"""
    return [CL_METRIC_LABELS.get(m, m) for m in CL_METRICS]


def cl_action_labels():
    """按 CL_ACTIONS 顺序返回动作下拉显示标签。"""
    return [CL_ACTION_LABELS.get(a, a) for a in CL_ACTIONS]


def cl_label_to_code(kind, text):
    """下拉标签 → 内部代码；传入原始代码（脚本/旧测试）时原样保留。"""
    mapping = CL_METRIC_LABELS if kind == "metric" else CL_ACTION_LABELS
    s = str(text or "")
    if s in mapping:
        return s
    for code, label in mapping.items():
        if label == s:
            return code
    return s


def cl_code_to_label(kind, code):
    """内部代码 → 下拉标签；未知值原样返回方便排查脏存档。"""
    mapping = CL_METRIC_LABELS if kind == "metric" else CL_ACTION_LABELS
    s = str(code or "")
    return mapping.get(s, s)

