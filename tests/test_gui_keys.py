# -*- coding: utf-8 -*-
"""gui_keys.py 的回归：快捷键表本身不需要 Tk 窗口也能验证。

钉住三件事：每个键都有唯一绑定、每个动作在 App 上有实现、输入型控件里
不劫持按键。少任何一条，快捷键都会在「按了没反应」或「打字时误触」上翻车。
"""
import pytest

import weaknet_gui as G
from gui.keys import SHORTCUTS, actions, is_text_widget, shortcut_rows

pytestmark = pytest.mark.unit


def test_shortcut_table_shape():
    assert len(SHORTCUTS) >= 5
    seqs = [s for s, _a, _k, _d in SHORTCUTS]
    keys = [k for _s, _a, k, _d in SHORTCUTS]
    assert len(seqs) == len(set(seqs)), "不能有两个动作抢同一个键"
    assert len(keys) == len(set(keys)), "帮助窗里不能出现两个一样的按键"
    for seq, act, shown, desc in SHORTCUTS:
        assert seq.startswith("<") and seq.endswith(">")
        assert act and shown and desc


def test_every_action_exists_on_app():
    for act in actions():
        assert callable(getattr(G.App, act, None)), "快捷键 %s 没有对应方法" % act


def test_help_rows_match_table():
    rows = shortcut_rows()
    assert rows == [(k, d) for _s, _a, k, d in SHORTCUTS]


@pytest.mark.parametrize("cls", ["Entry", "TEntry", "Text", "Spinbox",
                                  "TSpinbox", "Combobox", "TCombobox"])
def test_text_widgets_are_not_hijacked(cls):
    assert is_text_widget(cls) is True


@pytest.mark.parametrize("cls", ["Button", "Frame", "Tk", "Toplevel", "Listbox"])
def test_non_text_widgets_allow_shortcuts(cls):
    assert is_text_widget(cls) is False
