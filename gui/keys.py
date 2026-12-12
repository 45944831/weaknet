# -*- coding: utf-8 -*-
"""桌面端键盘快捷键的规格与判定（纯逻辑，可脱离 Tk 单测）。

这里只放「按什么键 → 触发哪个动作」的数据，以及两个判定函数；真正的
Tk 绑定与守卫在 weaknet_gui.App._bind_shortcuts() 里。拆出来的目的和
gui/text / gui/state 一样：快捷键表、说明文案和「输入框里不劫持」这类
规则必须能被 pytest 直接钉住，不能只靠手动按一遍。

约束：这里不许引用 App 实例、不许碰 tk 组件树。
"""
# (Tk 事件串, App 上的方法名, 展示用按键, 动作说明)
# 顺序即帮助窗里的展示顺序：按使用频率从高到低排。
SHORTCUTS = (
    ("<Control-r>", "toggle_run", "Ctrl+R", "开始 / 停止限速"),
    ("<Control-Return>", "apply_custom", "Ctrl+Enter", "应用自定义参数"),
    ("<Control-s>", "save_mine", "Ctrl+S", "保存当前参数为自定义场景"),
    ("<Control-e>", "export_report", "Ctrl+E", "导出测试报告"),
    ("<Control-d>", "toggle_diag", "Ctrl+D", "展开 / 收起「连接与本机设置」"),
    ("<F1>", "show_shortcuts", "F1", "打开本快捷键说明"),
)

# 焦点落在这些控件里时不劫持：用户正在打字，Ctrl+A/C/V 等是输入本能，
# 而 Ctrl+R/E 之类在全屏文本框里按下也应该是「按键被吃掉」而不是突然限速。
# winfo_class() 在 Tk / ttk 下的取值都列上。
TEXT_WIDGETS = frozenset(("Entry", "TEntry", "Text", "Spinbox", "TSpinbox",
                          "Combobox", "TCombobox"))


def shortcut_rows():
    """帮助窗用的两列数据：(按键, 动作说明)。"""
    return [(shown, desc) for _seq, _act, shown, desc in SHORTCUTS]


def is_text_widget(widget_class):
    """焦点控件是否是输入型控件（输入时不触发全局快捷键）。"""
    return widget_class in TEXT_WIDGETS


def actions():
    """全部动作方法名，供单测核对 App 上确实有对应实现。"""
    return tuple(act for _seq, act, _shown, _desc in SHORTCUTS)
