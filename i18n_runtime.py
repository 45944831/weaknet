# -*- coding: utf-8 -*-
"""多语言运行时：中文原文 → 目标语言的查表翻译。

为什么是「查表」而不是「重写 GUI」
--------------------------------
GUI 的每一句中文都同时是文案金样与双端规格的一部分；把它们改成函数调用会
牵动大量测试与 spec_hash，代价远高于收益。这里只做一件可被单测钉死的事：
**按术语表把已有中文替换成英文，查不到就原样返回**。

默认语言是中文（恒等变换），用户什么都不用做；只有显式设 `WEAKNET_LANG=en`
才翻译。不引入任何鉴权、配置向导或启动门槛——这与「弱网工具不给用户加步骤」
的产品红线一致。

术语表的真值源是 `i18n/glossary.json`；`tools/wn_i18n.py check` 保证 spec 里的
场景名/参数名全部有译文。本模块只消费它，不另存一份。
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GLOSSARY = ROOT / "i18n" / "glossary.json"

LANGS = ("zh-CN", "en")


def language(env=None):
    """从环境变量解析语言；未知值一律回退中文，不给用户报错。"""
    env = os.environ if env is None else env
    lang = str((env.get("WEAKNET_LANG") or "zh-CN")).strip()
    return lang if lang in LANGS else "zh-CN"


def load_terms(path=GLOSSARY):
    """读术语表；文件缺失/损坏时返回空表（打包环境也要能启动）。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    terms = data.get("terms")
    return dict(terms) if isinstance(terms, dict) else {}


class Translator:
    """把中文原文翻成目标语言；缺失译文时原样返回中文（不抛异常）。"""

    def __init__(self, lang, terms=None):
        self.lang = lang
        self.terms = dict(terms or {})

    def t(self, zh):
        if self.lang == "zh-CN":
            return zh
        return self.terms.get(zh, zh)


def make(env=None, path=GLOSSARY):
    """按环境构造翻译器：中文恒等、不读表；英文读表、缺词回退中文。"""
    lang = language(env)
    return Translator(lang, load_terms(path) if lang != "zh-CN" else {})


# 核心界面示例覆盖的原文；新增只需在 glossary 里补译文，这里不动。
CORE_LABELS = (
    "App 弱网测试工具", "当前场景", "连接", "活跃", "下行", "上行", "闸门",
    "一键接管本机流量", "解除接管", "开启局域网访问", "关闭局域网访问",
    "整机接管（TUN）", "关闭整机接管（TUN）", "按域名规则", "实时曲线",
    "快捷键", "服务运行中", "限速未开启", "限速运行中", "周期断网中",
    "畅通", "已断网", "▶ 开启限速", "⏹ 停止限速（恢复直连）",
)


def core_view(translator):
    """核心界面示例：原文 → 译文的映射，给 CLI 预览和测试用。"""
    return {zh: translator.t(zh) for zh in CORE_LABELS}
