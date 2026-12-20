# -*- coding: utf-8 -*-
"""报告「渲染后」验证 + 日志格式 golden。

只断言 Markdown 文本是不够的：表格少一列、转义失效、设备名里的
`![](//evil/x)` 在渲染器里变成真图片 —— 这些问题在纯文本里都看不出来。
这里用真实 Markdown 渲染器跑一遍，断言**渲染结果**。

日志同理：按行解析是排查的前提，一条事件被拆成两行就等于丢了类型字段。
"""
import re
import time
from datetime import datetime

import pytest

import report_gen as R
import weaknet as W
import wn_base as WB  # 日志层已下沉：log() 读 wn_base 的 _LOG_SINK

pytestmark = pytest.mark.unit


def _payload(events=None, **over):
    p = {
        "version": W.VERSION,
        "build": W.BUILD,
        "spec_hash": W.SPEC_HASH,
        "profile": W.default_profile("测试场景"),
        "preset_key": "direct",
        "limit_on": False,
        "stats": {"up_bytes": 0, "down_bytes": 0, "conns": 0},
        "events": events or [],
        "scope": {},
    }
    p.update(over)
    return p


def _render(md):
    """真实渲染成 HTML；markdown 未安装时明确跳过而不是静默通过。"""
    md_mod = pytest.importorskip("markdown", reason="需要 markdown 做渲染后验证")
    return md_mod.markdown(md, extensions=["tables", "fenced_code"])


# ---------------------------------------------------------------- 渲染后


def test_report_renders_tables_as_real_tables():
    md = R.build(_payload(), param_specs=W.PARAM_SPECS,
                 param_notes=W.PARAM_NOTES, generated_at="2026-12-04 10:00:00")
    html = _render(md)
    assert "<table>" in html
    # 测试概况表至少有「版本 / 规格哈希」两行
    assert html.count("<tr>") >= 3
    # 表头不能被当成正文段落
    assert "<th>" in html


def test_device_name_cannot_inject_image_or_script():
    """设备名里的 Markdown/HTML 注入，渲染后不能变成标签。"""
    evil = '![](//evil.example/x) <script>alert(1)</script> [链接](//evil)'
    p = _payload(events=[{"seq": 1, "t": "10:00:00", "type": "share",
                          "msg": "来自 " + evil}])
    md = R.build(p, param_specs=W.PARAM_SPECS, param_notes=W.PARAM_NOTES,
                 generated_at="2026-12-04 10:00:00")
    html = _render(md)
    assert "<img" not in html.lower(), "设备名被渲染成了图片标签"
    assert "<script" not in html.lower(), "设备名被渲染成了 script 标签"
    # 原文应作为可见文本存在（转义后仍可读）
    assert "evil.example" in html


def test_pipe_in_cell_does_not_break_table():
    """单元格里的 `|` 若没转义，会把一行拆成多列。"""
    p = _payload(events=[{"seq": 1, "t": "10:00:00", "type": "note",
                          "msg": "a|b|c"}])
    p["profile"]["name"] = "场景|甲|乙"
    md = R.build(p, param_specs=W.PARAM_SPECS, param_notes=W.PARAM_NOTES,
                 generated_at="2026-12-04 10:00:00")
    # 场景名会进「测试概况」表格单元格：`|` 必须转义成 `\|`，
    # 否则一行会被拆成多列。注意不要用「任意含 a 的表格行」来定位——
    # 之前规格哈希恰好含 a，测试靠这个假命中通过，实际没验证任何单元格。
    lines = [ln for ln in md.splitlines()
             if ln.startswith("|") and "场景\\|甲\\|乙" in ln]
    assert lines, md[:2000]
    for ln in lines:
        cells = re.split(r"(?<!\\)\|", ln.strip())[1:-1]
        assert len(cells) == 2, ln
    # 事件列表里的 `|` 也要转义，不能原样留成 Markdown 表格分隔符
    assert "a\\|b\\|c" in md
    html = _render(md)
    assert "场景|甲|乙" in html


def test_empty_run_report_renders_without_broken_layout():
    md = R.build(_payload(), param_specs=W.PARAM_SPECS,
                 param_notes=W.PARAM_NOTES, generated_at="2026-12-04 10:00:00")
    html = _render(md)
    assert html.count("<table>") >= 1
    # 不能出现空表格（只有表头没有数据行）造成的「|---|---|」裸露
    assert "|---|" not in html


# ---------------------------------------------------------------- 性能 / 体积


def test_100k_events_report_completes_quickly():
    """10 万事件：生成报告不能退化成分钟级（GUI 导出会卡死）。"""
    events = [{"seq": i, "t": "10:%02d:%02d" % (i // 60 % 60, i % 60),
               "type": ("connect", "loss", "delay", "reject")[i % 4],
               "msg": "事件 %d 示例消息" % i} for i in range(100000)]
    t0 = time.monotonic()
    md = R.build(_payload(events=events), param_specs=W.PARAM_SPECS,
                 param_notes=W.PARAM_NOTES, generated_at="2026-12-04 10:00:00")
    elapsed = time.monotonic() - t0
    assert elapsed < 20, "10 万事件生成报告用了 %.1fs" % elapsed
    assert len(md) < 20 * 1024 * 1024, "报告超过 20MB：%d 字节" % len(md)


# ---------------------------------------------------------------- 导出编码


def test_exported_report_is_utf8_without_bom_and_lf(tmp_path):
    """导出文件必须是 UTF-8 无 BOM、LF 换行。

    BOM 会让某些 Markdown 渲染器把第一个标题当成正文；
    CRLF 会让跨平台 diff 每次都显示整文件改动。
    """
    md = R.build(_payload(), param_specs=W.PARAM_SPECS,
                 param_notes=W.PARAM_NOTES, generated_at="2026-12-04 10:00:00")
    f = tmp_path / "report.md"
    with open(f, "w", encoding="utf-8", newline="") as fh:
        fh.write(md)
    raw = f.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "导出文件带了 UTF-8 BOM"
    assert b"\r\n" not in raw, "导出文件用了 CRLF"
    # 中文必须能原样读回
    assert "弱网测试报告" in raw.decode("utf-8")


def test_default_filename_has_no_path_separators():
    name = R.default_filename(at=datetime(2026, 12, 4, 10, 0, 0))
    assert name.endswith(".md")
    for bad in ("/", "\\", ":", ".."):
        assert bad not in name, name


# ---------------------------------------------------------------- 日志 golden


def test_log_sink_writes_one_line_per_event(tmp_path):
    """消息里的换行必须被压平：一条事件 = 一行日志。"""
    sink = W._LogSink(tmp_path / "weaknet.log")
    sink.write("[share] 设备名里带\n换行\r\n和回车")
    sink.flush()
    lines = (tmp_path / "weaknet.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1, lines
    assert "设备名里带" in lines[0] and "换行" in lines[0]
    # 时间戳前缀格式固定为 HH:MM:SS
    assert lines[0][2] == ":" and lines[0][5] == ":"


def test_log_event_line_format_is_stable(tmp_path, monkeypatch):
    """事件日志格式 `[type] msg` 是排查脚本的契约，不能悄悄变。"""
    sink = WB._LogSink(tmp_path / "weaknet.log")
    monkeypatch.setattr(WB, "_LOG_SINK", sink)
    monkeypatch.setattr(W.G, "events", type(W.G.events)())
    W.log_event("reject", "拒绝转发到本机/控制口目标：127.0.0.1:8899")
    sink.flush()
    line = (tmp_path / "weaknet.log").read_text(encoding="utf-8").splitlines()[0]
    # 落盘格式固定为 `HH:MM:SS [type] msg`，排查脚本按这个正则切
    import re
    assert re.match(r"^\d{2}:\d{2}:\d{2} \[reject\] ", line), line
    assert "127.0.0.1:8899" in line
    # 保留落盘格式，同时内存事件新增会话归属。
    ev = list(W.G.events)[-1]
    assert set(ev) == {"seq", "t", "type", "msg", "session_id"}
    assert ev["session_id"] == (W.G.test_seq if W.G.test_open else None)
    assert ev["type"] == "reject"


def test_log_sink_rotates_when_too_large(tmp_path):
    """超过 4MB 必须轮转，否则长期运行会把磁盘写满。"""
    f = tmp_path / "weaknet.log"
    sink = W._LogSink(f)
    monkeypatch_size = W._LogSink.MAX_BYTES
    try:
        W._LogSink.MAX_BYTES = 4096
        for _ in range(200):
            sink.write("x" * 100)
        sink.flush()
        assert f.exists()
        assert (tmp_path / "weaknet.old.log").exists() or f.stat().st_size <= 4096 + 200
    finally:
        W._LogSink.MAX_BYTES = monkeypatch_size
