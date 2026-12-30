# -*- coding: utf-8 -*-
"""真 Python 3.8 运行时冒烟（纯标准库、不依赖 pytest，不写任何文件）。

CI 的 py38-syntax job 此前只用 3.8 解释器跑 check_py38.py（AST 语法 + 常见
3.9+ API 名单），从未在 3.8 上真正 import 产品并执行核心纯函数。本脚本补上
「真解释器跑一遍核心路径」：模块可导入、模板校验、闭环触发归一化、报告生成、
草稿编解码往返（用临时目录隔离，绝不碰仓库根配置）。

用法：python tools/py38_runtime_smoke.py（需 Python 3.8+，建议在 CI 用 3.8 跑）
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def main():
    # 1) 核心模块全部可导入（运行时零第三方依赖）
    import weaknet as W
    import wn_conf as CF
    import wn_config_tpl as TPL
    import wn_preset as P
    import wn_identity as ID
    import report_gen as RG
    import wn_ctrl_api  # noqa: F401
    import wn_rules  # noqa: F401

    # 2) 模板校验 + 清洗（规格真值来自 spec）
    prof = {"latency_down_ms": 120, "name": "旧机脏字段", "bogus_key": 1}
    cleaned = TPL.clean_profile(prof)
    assert "name" not in cleaned and "bogus_key" not in cleaned
    assert cleaned.get("latency_down_ms") == 120
    bundle = {
        "schema": 1, "spec_hash": CF.SPEC_HASH,
        "presets": [{"id": "p1", "name": "场景", "profile": cleaned}],
        "combos": [{"id": "c1", "name": "组合", "loop": False,
                    "steps": [{"key": "u:p1", "minutes": 1, "seconds": 0}]}],
    }
    assert TPL.validate(bundle, False) is True
    plan = TPL.import_plan(bundle)
    assert len(plan) == 2 and "/api/upreset" in plan[0]

    # 3) 闭环触发归一化
    metric = CF.CL_METRICS[0] if hasattr(CF, "CL_METRICS") else "rtt_ms"
    op = CF.CL_OPS[0] if hasattr(CF, "CL_OPS") else ">="
    action = CF.CL_ACTIONS[0] if hasattr(CF, "CL_ACTIONS") else "next"
    trig = P.norm_combo_trigger({"metric": metric, "op": op,
                                 "threshold": 300, "action": action})
    assert trig is not None and trig["threshold"] == 300.0
    assert P.norm_combo_trigger({"metric": "bogus"}) is None

    # 4) 报告生成（Markdown 基础渲染）
    payload = {"version": "1.1.32", "build": 142, "spec_hash": CF.SPEC_HASH,
               "profile": {}, "stats": {}, "events": []}
    md = RG.build(payload)
    assert isinstance(md, str) and len(md) > 100

    # 5) 草稿编解码往返（临时文件隔离，不碰仓库根配置）
    tmp = tempfile.mkdtemp(prefix="wn_py38_smoke_")
    try:
        old = ID._settings_file
        ID._settings_file = lambda: Path(tmp) / "settings.json"
        try:
            ID.save_draft({"latency_down_ms": 200}, "4g")
            got = ID.load_draft()
            assert got is not None and got[0] == "4g"
            assert got[1].get("latency_down_ms") == 200
            # 手改的 c: 组合 key 应被丢弃
            with open(ID._settings_file(), "w", encoding="utf-8") as f:
                json.dump({"id": "x", "name": "u", "share_pin": "0000",
                           "stopped_draft": {"version": 1, "key": "c:abc",
                                             "profile": {"latency_down_ms": 200}}}, f)
            assert ID.load_draft() is None
        finally:
            ID._settings_file = old
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 6) 引擎门面关键纯函数可调用
    assert hasattr(W, "build_user_profile") or hasattr(W, "Spec")
    print("Python %s 运行时冒烟通过" % sys.version.split()[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
