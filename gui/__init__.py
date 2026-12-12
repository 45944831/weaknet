# -*- coding: utf-8 -*-
"""GUI 视图层：配色底座、纯逻辑层与各面板 Mixin。

入口 `weaknet_gui.py` 留在仓库根目录（`python weaknet_gui.py` 是既定启动方式，
PyInstaller 也以它为打包入口），这里只放被它复用的模块。

分层（依赖方向单向向下，同层之间不互相 import）：

* 底座：`theme` 配色与 ttk 主题、`text` 纯文本与排版常量、`perf` 帧统计
* 纯逻辑：`state` 引擎状态 → 文案/色调、`keys` 快捷键规格
* 面板：`actionbar` / `comboeditor` / `header` / `leftcol` / `notes` /
  `presets` / `scope` / `share` / `usb`，都是 App 的 Mixin，
  由 `weaknet_gui.App` 多继承组装，MRO 负责解析 `self.X()` 互调。

**本 `__init__` 故意不 import 任何子模块**：`state` / `text` / `keys` / `perf`
是纯逻辑，要能在没有 Tk 的环境里被 pytest 直接覆盖；一旦在这里拉 `theme`，
`import tkinter` 就会提前发生，纯逻辑测试会被迫依赖显示环境。
"""

__all__ = []
