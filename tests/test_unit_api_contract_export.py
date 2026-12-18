# -*- coding: utf-8 -*-
"""API 契约导出：真源一致性、JSON/Markdown 格式、路由不重复。

真值：wn_ctrl_api._CTRL_ROUTES 的 (method, path)。导出必须与真源逐条对应，
不能自己抄一份路由表——新增路由要自动出现在导出里。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import wn_api as AX  # noqa: E402
import wn_ctrl_api as API  # noqa: E402

pytestmark = pytest.mark.unit


def test_manifest_matches_route_source_exactly():
    manifest = AX.route_manifest()
    # 真源里每个 (method, path) 都在导出的对应 path 方法列表里
    src = {(m, p) for (m, p) in API._CTRL_ROUTES}
    exported = {(m, p) for p, methods in manifest["routes"].items() for m in methods}
    assert src == exported
    assert manifest["count"] == len(src)
    assert manifest["path_count"] == len({p for _m, p in src})


def test_manifest_includes_known_routes():
    routes = AX.route_manifest()["routes"]
    for path in ("/api/status", "/api/run", "/api/rules", "/api/tun",
                 "/api/profile", "/api/preset"):
        assert path in routes
    # /api/run 真源注册为 "*"（处理函数内按 method 区分 GET/POST）：
    # 导出忠实反映真源，不臆测展开成 GET/POST
    assert "*" in routes["/api/run"]


def test_to_markdown_has_table_and_count():
    md = AX.to_markdown(AX.route_manifest())
    assert "| 路径 | HTTP 方法 |" in md
    assert "`/api/status`" in md
    assert "共 %d 条路由" % AX.route_manifest()["count"] in md


def test_main_json_and_out(tmp_path, capsys):
    assert AX.main(["--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "routes" in out and out["count"] > 20
    path = str(tmp_path / "api.json")
    assert AX.main(["--json", "--out", path]) == 0
    assert "已写入" in capsys.readouterr().out
    assert json.loads(Path(path).read_text(encoding="utf-8"))["routes"] == out["routes"]


def test_json_and_md_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        AX.main(["--json", "--md"])
