# -*- coding: utf-8 -*-
"""探针 JSON 的语义归一化对比。

_gui_callbacks_probe.py 的输出里含三类每次运行都变的随机值：
  1. 临时目录路径  C:\\Users\\...\\Temp\\wn_cb_<8位随机>\\...
  2. combo_id / 场景 key 的 8 位 hex 后缀（uuid 前 8 位）
  3. PIN 四位随机数字（可能出现在 "已换新 PIN：5135" 或裸字段 field='5135'）

把它们替换成占位符后逐一比对结构，才能判定「重构前后行为是否完全一致」。
直接逐字节比会因这三类随机值产生 15 处假差异。

注意 PIN 的归一化必须**带路径语境**：裸的四位数字也可能是端口（8888/8899），
无差别替换会把真实差异掩盖掉。所以只有路径里含 pin 时才归一化四位数字。

用法：
    python tests/_cb_json_diff.py <before.json> <after.json>
返回码 0 = 语义一致；1 = 有真实差异（会打印路径）。
"""
import json
import re
import sys

# wn_cb_ 后面是 mkdtemp 的 8 位随机串，可能含下划线与数字
_RE_TMP = re.compile(r"wn_cb_[\w]+")
# 8 位 hex：combo_id、场景 key 后缀
_RE_HEX8 = re.compile(r"\b[0-9a-f]{8}\b")
_RE_PIN_TIP = re.compile(r"(PIN[：:]\s*)\d{4}")
# 裸四位数字（仅在 pin 语境下用）
_RE_DIGITS4 = re.compile(r"^\d{4}$")


def norm_text(s, path=""):
    s = _RE_TMP.sub("<TMP>", s)
    s = _RE_PIN_TIP.sub(r"\1<PIN>", s)
    s = _RE_HEX8.sub("<HEX8>", s)
    if "pin" in path.lower() and _RE_DIGITS4.match(s):
        return "<PIN>"
    return s


def norm(x, path=""):
    if isinstance(x, str):
        return norm_text(x, path)
    if isinstance(x, list):
        return [norm(v, path) for v in x]
    if isinstance(x, dict):
        return {k: norm(v, path + "/" + k) for k, v in x.items()}
    return x


def diff(a, b, path="", out=None):
    out = [] if out is None else out
    if type(a) is not type(b):
        out.append((path, a, b))
        return out
    if isinstance(a, dict):
        for k in list(a) + [k for k in b if k not in a]:
            if k not in a or k not in b:
                out.append((path + "/" + k, a.get(k, "<missing>"),
                            b.get(k, "<missing>")))
            else:
                diff(a[k], b[k], path + "/" + k, out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append((path + "[len]", len(a), len(b)))
        for i, (p, q) in enumerate(zip(a, b)):
            diff(p, q, "%s[%d]" % (path, i), out)
    elif a != b:
        out.append((path, a, b))
    return out


def main(argv):
    if len(argv) < 3:
        print("用法: python tests/_cb_json_diff.py <before.json> <after.json>")
        return 2
    a = json.load(open(argv[1], encoding="utf-8"))
    b = json.load(open(argv[2], encoding="utf-8"))
    d = diff(norm(a), norm(b))
    if not d:
        print("PASS  归一化后语义完全一致（steps %d 个）"
              % len(a.get("steps", {})))
        return 0
    print("FAIL  归一化后仍有 %d 处差异：" % len(d))
    for p, x, y in d[:40]:
        print("   %s\n      before: %r\n      after : %r"
              % (p, str(x)[:120], str(y)[:120]))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
