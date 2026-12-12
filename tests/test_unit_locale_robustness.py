# -*- coding: utf-8 -*-
"""非中文 locale / 非 UTF-8 区域设置下的鲁棒性（可自动化的那一半）。

为什么这样测
------------
真正把系统区域改成英文 / 日文再重启需要改注册表并重启 explorer，不能在测试
里做。但「中文文案会不会在不同 locale 下崩」这件事的根因是固定的：只要代码
**从不依赖 locale 默认编码**，落盘和输出就一定是 UTF-8。所以这里用 AST
静态钉住两条纪律，再在受控子进程里用非 UTF-8 默认编码实跑一次落盘路径：

  * 所有 open() 文本文件都显式 encoding=；
  * 子进程把 locale.getpreferredencoding 换成 cp1252 后，含中文的存档
    读取仍然正确（因为用了 encoding="utf-8"）。

多显示器负坐标 / 管理员权限差异需要真实桌面环境，写在 docs/testing.md
的手动清单里，不塞进自动化测试。
"""
import json
import subprocess
import sys

import pytest

import weaknet as W

pytestmark = pytest.mark.unit


def test_all_text_file_writes_pin_utf8():
    """源码里所有 open(...) 的文本模式都必须显式 encoding，不能赌 locale。

    允许二进制模式（没有 encoding 也安全）；用 AST 而不是正则，避免注释里
    出现 open( 就误报。
    """
    import ast

    src = open(W.__file__, encoding="utf-8").read()
    tree = ast.parse(src)
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        # 只认内置的裸 open()：op.open(...) 是 urllib opener，与文件编码无关。
        if not isinstance(fn, ast.Name) or fn.id != "open":
            continue
        # 找 mode 参数（关键字或第二个位置参数）
        mode = None
        for kw in node.keywords:
            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                mode = kw.value.value
        if mode is None and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            mode = node.args[1].value
        if mode and "b" in str(mode):
            continue                      # 二进制模式，encoding 无意义
        kw_names = {kw.arg for kw in node.keywords}
        if "encoding" not in kw_names:
            bad.append(node.lineno)
    # 少量纯读取 stdout/sys 的地方可能没有 encoding；白名单为空表示全都要有
    assert not bad, "这些 open() 没写 encoding=，非 UTF-8 locale 下会崩：%s" % bad


def test_chinese_archive_loads_under_non_utf8_locale(tmp_path, monkeypatch):
    """把 locale 默认编码换成 cp1252，含中文的存档仍按 UTF-8 正确读出。"""
    store = tmp_path / "weaknet_presets.json"
    store.write_text(json.dumps({
        "combos": [{"name": "中文场景-测试", "steps": [
            {"key": "4g", "seconds": 1}]}]
    }, ensure_ascii=False), encoding="utf-8")

    # 在子进程里把 locale.getpreferredencoding 强制成 cp1252，模拟英文 Windows。
    # 若实现用了默认编码读文件，这里会 UnicodeDecodeError。
    code = (
        "import locale,sys,json\n"
        "from pathlib import Path\n"
        "locale.getpreferredencoding = lambda *a, **k: 'cp1252'\n"
        "sys.path.insert(0, %r)\n"
        "import weaknet as W, wn_preset as P\n"
        "P._PRESET_FILES = [Path(%r)]\n"
        "items = W.load_combos()\n"
        "assert items and items[0]['name'] == '中文场景-测试', items\n"
        "print('OK')\n"
    ) % (str(W.__file__).rsplit("\\", 1)[0], str(store))
    p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=30)
    assert p.returncode == 0 and "OK" in p.stdout, (p.stdout, p.stderr)
