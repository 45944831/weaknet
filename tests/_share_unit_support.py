# -*- coding: utf-8 -*-
"""共享数据规则用例的 payload 构造器。

从 `tests/test_unit_share.py` 原样搬出，函数体未改。
"""
import weaknet as W


def payload(items=None, combos=None, name="同事", ver=2, pin=""):
    return {"ver": ver, "pin": pin, "from": name, "from_id": "peer1",
            "items": items or [], "combos": combos or []}


def names():
    return [it["name"] for it in W.get_user_presets()]
