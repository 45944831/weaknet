# -*- coding: utf-8 -*-
"""多语言基础：中文文案 → 英文术语表的覆盖检查与翻译交付格式。

范围刻意限定：只把 spec 的场景名/短名、参数显示名和一组核心界面按钮作为
必须覆盖的术语。全量 GUI 翻译会改动大量文案金样与双端规格 hash，必须单独发版，
不是这个文件能替你做完的。这里的价值是给翻译一个**单一真值源**与门禁，
避免以后「英文界面写好了，spec 新增场景忘了翻」。
"""
import argparse
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

GLOSSARY = os.path.join(ROOT, "i18n", "glossary.json")
SPEC = os.path.join(ROOT, "spec", "spec.json")


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def required_terms(spec):
    out = set()
    for p in spec.get("presets") or []:
        for k in ("name", "short"):
            if p.get(k):
                out.add(p[k])
    for p in spec.get("params") or []:
        if p.get("label"):
            out.add(p["label"])
    return out


def check(glossary, spec):
    terms = glossary.get("terms") if isinstance(glossary, dict) else None
    if not isinstance(terms, dict):
        raise ValueError("术语表缺少 terms 对象")
    need = required_terms(spec)
    missing = sorted(t for t in need if not str(terms.get(t) or "").strip())
    empty = sorted(k for k, v in terms.items() if not str(v or "").strip())
    return {"required": len(need), "covered": len(need) - len(missing),
            "missing": missing, "empty": empty,
            "extra": sorted(set(terms) - need)}


def csv_text(glossary):
    if not isinstance(glossary, dict):
        raise ValueError("术语表必须是 JSON 对象")
    terms = glossary.get("terms")
    if not isinstance(terms, dict):
        raise ValueError("术语表缺少 terms 对象")
    out = ["zh-CN,en"]
    for zh, en in sorted(terms.items()):
        out.append('"%s","%s"' % (str(zh).replace('"', '""'), str(en).replace('"', '""')))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="术语表覆盖检查 / 翻译 CSV 导出")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check", help="检查 spec 文案是否全被翻译")
    c.add_argument("--glossary", default=GLOSSARY)
    c.add_argument("--spec", default=SPEC)
    c.add_argument("--json", action="store_true")
    e = sub.add_parser("csv", help="导出可交给翻译的 CSV")
    e.add_argument("--glossary", default=GLOSSARY)
    e.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "check":
            result = check(_load(args.glossary), _load(args.spec))
            ok = not result["missing"] and not result["empty"]
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print("术语覆盖 %d/%d；缺译 %d，空值 %d，附加 %d"
                      % (result["covered"], result["required"], len(result["missing"]),
                         len(result["empty"]), len(result["extra"])))
                for t in result["missing"]:
                    print("  缺译：" + t)
            return 0 if ok else 1
        if args.cmd == "csv":
            with open(args.out, "w", encoding="utf-8", newline="") as f:
                f.write(csv_text(_load(args.glossary)) + "\n")
            print("CSV 已写入 " + args.out)
            return 0
        ap.print_help()
        return 2
    except (OSError, ValueError, csv.Error) as e:
        print("术语表错误：" + str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
