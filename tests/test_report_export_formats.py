# -*- coding: utf-8 -*-
"""报告导出格式扩展：HTML / CSV 与 Markdown 同源、转义、结构正确。

真值：build() 的 Markdown 是单一真源；HTML 从它渲染、CSV 从同一批统计函数
取值。这里断言「三格式数字一致」「恶意文本不注入」「结构可被消费」。
"""
import csv
import io
import xml.etree.ElementTree as ET

import pytest

import report_gen as R
from _report_gen_support import base_payload, SPECS, NOTES  # noqa: E402

pytestmark = pytest.mark.unit


def test_html_is_self_contained_and_parses():
    html = R.build_html(base_payload(), SPECS, NOTES, generated_at="t")
    assert html.startswith("<!DOCTYPE html>")
    assert '<meta charset="utf-8">' in html
    assert "<style>" in html and "<script" not in html.lower()
    assert "http://" not in html and "https://" not in html  # 无外链
    # 报告关键结构都在
    assert "一句话结论" in html and "流量统计" in html and "产物指纹" in html


def test_html_renders_table_and_headings():
    p = base_payload(limit_on=True, stats={"total": 7, "active": 2, "up": 10,
                                           "down": 2048, "bypass": 0, "uptime": 1})
    html = R.build_html(p, SPECS, NOTES, generated_at="t")
    assert "<h1>" in html and "<h2>" in html
    assert "<table>" in html and "<th>" in html and "<td>" in html
    assert "<code>" in html  # build 里的 `code` 被渲染


def test_html_escapes_injection_attempt():
    # 设备名/URL 对端可控 → 事件消息里塞 HTML，渲染后必须转义，不能成标签
    evil = '<img src=x onerror="alert(1)">'
    p = base_payload(events=[{"type": "config", "msg": evil}])
    html = R.build_html(p, SPECS, NOTES, generated_at="t")
    # 没有活的 <img> 标签，也没有可执行属性（引号已被转义成实体）
    assert "<img" not in html
    assert 'onerror="alert' not in html
    assert "&quot;" in html  # 原文里的引号变成了实体
    # 整体仍是可解析的 HTML 片段（包一层根元素）
    ET.fromstring("<root>" + html.split("<body>", 1)[1].split("</body>")[0] + "</root>")


def test_html_and_markdown_share_same_numbers():
    p = base_payload(limit_on=True, stats={"total": 9, "active": 3, "up": 100,
                                           "down": 4096, "bypass": 0, "uptime": 60})
    md = R.build(p, SPECS, NOTES, generated_at="t")
    html = R.build_html(p, SPECS, NOTES, generated_at="t")
    # 同一会话的连接在两种格式里都出现且一致
    assert "9 条连接" in md and "9 条连接" in html


def test_csv_has_key_value_header_and_stats():
    p = base_payload(limit_on=True, stats={"total": 5, "active": 1, "up": 10,
                                           "down": 20, "bypass": 0, "uptime": 3})
    text = R.build_csv(p, SPECS, NOTES, generated_at="t")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["key", "value", "note"]
    mapping = {r[0]: r[1] for r in rows[1:]}
    assert mapping["stat.total"] == "5"
    assert mapping["version"] == str(p.get("version", ""))
    assert mapping["redacted"] == "True"


def test_csv_rfc4180_escaping_and_redaction():
    raw_name = '带,逗号"、竖线|和换行\n的场景'
    p = base_payload(profile={"name": raw_name})
    text = R.build_csv(p, SPECS, NOTES, generated_at="t")
    rows = list(csv.reader(io.StringIO(text)))  # 能被标准 csv 读回 = 转义正确
    mapping = {r[0]: r[1] for r in rows[1:]}
    # 值必须原样往返：逗号/引号/换行按 RFC 4180 转义，竖线不能被 Markdown 规则改写
    assert mapping["profile_name"] == raw_name


def test_markdown_build_unchanged_by_export_additions():
    # 新增导出函数不能改动金样 Markdown 的开头/结构
    text = R.build(base_payload(), SPECS, NOTES, generated_at="t")
    assert text.startswith("# WeakNet 弱网测试报告")
    assert "## 一句话结论" in text and "## 产物指纹" in text


def test_build_for_format_dispatches_by_extension():
    """GUI 导出按扩展名选渲染器：.html/.csv 各自生效，其余回退 Markdown。"""
    p = base_payload()
    md = R.build(p, SPECS, NOTES, generated_at="t")
    assert R.build_for_format(".md", p, SPECS, NOTES, generated_at="t") == md
    html = R.build_for_format(".HTML", p, SPECS, NOTES, generated_at="t")
    assert html.startswith("<!DOCTYPE html>") and "<h1>" in html
    assert R.build_for_format("htm", p, SPECS, NOTES, generated_at="t").startswith("<!DOCTYPE html>")
    csv_text = R.build_for_format(".csv", p, SPECS, NOTES, generated_at="t")
    assert csv_text.startswith("key,value,note\n")
    # 未知/空扩展名回退 Markdown，不静默产出错误格式
    assert R.build_for_format("", p, SPECS, NOTES, generated_at="t") == md
    assert R.build_for_format(".txt", p, SPECS, NOTES, generated_at="t") == md
