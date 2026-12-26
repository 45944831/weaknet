# -*- coding: utf-8 -*-
"""配置导入导出命令行入口：自定义场景与组合的标准化模板。

纯逻辑在根模块 `wn_config_tpl.py`（GUI 与 CLI 共用的单一真值源），这里只保留
argparse 与打印。导出从运行中的控制口读只读接口（不碰系统代理）；导入默认只
校验并打印计划，必须显式 `--apply` 才下发 `/api/upreset` 与 `/api/combo`。
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import wn_config_tpl as TPL  # noqa: E402

# 兼容既有测试与脚本对 tools/wn_config.py 符号的引用
DEFAULT_URL = TPL.DEFAULT_URL
CF = TPL.CF
ConfigError = TPL.ConfigError
PARAM_KEYS = TPL.PARAM_KEYS
validate = TPL.validate
import_plan = TPL.import_plan


def _json(url, payload=None, timeout=5):
    """保留可 monkeypatch 的控制口注入点（既有测试据此打桩）。"""
    return TPL._json(url, payload, timeout)


def export_config(base_url, timeout=5, getter=None, include_rules=False):
    get = getter or (lambda path: _json(base_url.rstrip("/") + path, timeout=timeout))
    return TPL.export_config(base_url, timeout, getter=get, include_rules=include_rules)


def apply_plan(plan, base_url, timeout=5, poster=None):
    post = poster or (lambda path, body: _json(base_url.rstrip("/") + path, body, timeout))
    return TPL.apply_plan(plan, base_url, timeout, poster=post)


def main(argv=None):
    ap = argparse.ArgumentParser(description="自定义场景/组合的配置模板导入导出")
    sub = ap.add_subparsers(dest="cmd")
    e = sub.add_parser("export", help="从控制口导出模板")
    e.add_argument("--url", default=DEFAULT_URL)
    e.add_argument("--out", required=True)
    e.add_argument("--timeout", type=float, default=5)
    e.add_argument("--include-rules", action="store_true", help="附带按域名规则（仅 Windows 生效）")
    i = sub.add_parser("import", help="校验并（可选）下发模板")
    i.add_argument("--file", required=True)
    i.add_argument("--url", default=DEFAULT_URL)
    i.add_argument("--apply", action="store_true", help="真正下发；默认只校验")
    i.add_argument("--allow-other-spec", action="store_true")
    i.add_argument("--include-rules", action="store_true", help="同时下发模板里的按域名规则（覆盖本机规则）")
    i.add_argument("--timeout", type=float, default=5)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "export":
            bundle = export_config(args.url, args.timeout, include_rules=args.include_rules)
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(bundle, f, ensure_ascii=False, indent=2)
            print("已导出 %d 个自定义场景 / %d 个组合%s → %s"
                  % (len(bundle["presets"]), len(bundle["combos"]),
                     " / %d 条规则" % len(bundle["rules"]) if "rules" in bundle else "",
                     args.out))
        elif args.cmd == "import":
            with open(args.file, "r", encoding="utf-8") as f:
                bundle = json.load(f)
            validate(bundle, args.allow_other_spec)
            plan = import_plan(bundle, include_rules=args.include_rules)
            if args.apply:
                n = apply_plan(plan, args.url, args.timeout)
                print("已下发 %d 项配置" % n)
            else:
                print("校验通过：%d 项配置待下发（加 --apply 才执行）" % len(plan))
        else:
            ap.print_help()
            return 2
    except (OSError, ValueError, ConfigError) as err:
        print("配置错误：" + str(err), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
