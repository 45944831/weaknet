# -*- coding: utf-8 -*-
"""控制口 API 契约导出：从路由真源导出机器可读的接口清单。

为什么需要它
------------
控制口路由散在 `wn_ctrl_api.py` 的每个 `@_route` 装饰器里，没有一份机器可读
的目录给 CI / SDK 使用者。`_t_api_parity.py` 校验双端行为一致性，但它读的是
真源、不产出清单。本工具把同一份 `_CTRL_ROUTES` 导出成 JSON / Markdown，
**不另抄一份路由表**——新增路由自动出现在导出里，不会漂移。

真值：`wn_ctrl_api._CTRL_ROUTES` 的 (method, path) → 处理函数；方法参数由
处理函数签名决定（writer, method, body），业务入参看函数体里的解析分支。
这里只导出「有哪些路由、各支持什么 HTTP 方法」，不臆测每个字段的含义。

用法
----
    py -3 tools/wn_api.py --json --out api.json
    py -3 tools/wn_api.py --md                # 打印 Markdown 表格
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def route_manifest():
    """读取真源路由表，返回按路径分组的 {path: [methods...]}。"""
    import wn_ctrl_api as API
    by_path = defaultdict(list)
    for (method, path) in API._CTRL_ROUTES:
        by_path[path].append(method)
    out = {}
    for path in sorted(by_path):
        methods = by_path[path]
        # "*" 表示不限方法；列出时保留原样，不做成 GET/POST 的臆测展开
        out[path] = sorted(set(methods))
    return {"count": sum(len(v) for v in out.values()),
            "path_count": len(out), "routes": out}


def to_markdown(manifest):
    lines = ["| 路径 | HTTP 方法 |", "| --- | --- |"]
    for path, methods in manifest["routes"].items():
        lines.append("| `%s` | %s |" % (path, " / ".join(methods)))
    lines.append("")
    lines.append("共 %d 条路由 / %d 个路径（源自 wn_ctrl_api 的 @_route 装饰器）"
                 % (manifest["count"], manifest["path_count"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="导出控制口 API 契约（路由真源）")
    fmt = ap.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="输出 JSON（默认 Markdown）")
    fmt.add_argument("--md", action="store_true", help="输出 Markdown 表格")
    ap.add_argument("--out", help="写入文件；不写则打印")
    args = ap.parse_args(argv)
    try:
        manifest = route_manifest()
    except Exception as e:
        print("读取路由真源失败：%s" % e, file=sys.stderr)
        return 2
    if args.json:
        text = json.dumps(manifest, ensure_ascii=False, indent=2)
    else:
        text = to_markdown(manifest)
    if args.out:
        try:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        except OSError as e:
            print("写入失败：%s" % e, file=sys.stderr)
            return 2
        print("已写入 " + args.out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
