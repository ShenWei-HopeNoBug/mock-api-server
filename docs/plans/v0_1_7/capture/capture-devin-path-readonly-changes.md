# devin_path 输入框只读化（增量）

> 上游方案：`capture-devin-path-ui-plan.md`。增量点：输入框只读浏览制，
> 对齐主面板 `serverWorkDirLineEdit` 范式（禁用态 + fontMetrics 省略 + tooltip 全文）。

## 1. 变更动机与范式

输入框初版可手输；改为主面板工作目录同款：**只读浏览 + 省略显示**：

- `.ui` 直接 `enabled=false` → 不可手改，只能经按钮选择/清空
- 全路径存 member，输入框只放展示态：`fontMetrics().elidedText(raw, Qt.ElideRight, width-24)`
- tooltip = `textwrap.wrap(56)` + `<br>` 全路径（`html.escape`）

与 workdir 的本质差异：`devin_path` **空值 = 自动探测**是合法态，只读后手删通道关闭，
必须补「清空」按钮作回退入口（workdir 永不为空故无此件）。

## 2. 改动清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `qt_ui/mitmproxy_config_win/win_ui.ui` | `devinPathLineEdit` 加 `enabled=false`、宽 295→250；`devinPathPickButton` 收窄 90→68 文案「选择…」；新增 `devinPathClearButton`「清空」(433,572,67,30) → uic 再生成 |
| 2 | `qt_ui/mitmproxy_config_win/mitmproxy_config_win_style.py` | `button_group` 名单加 `#devinPathClearButton`（`LINE_EDIT:disabled` 三态样式已就位零补） |
| 3 | `qt_win/mitmproxy_config_dialog.py` | 新增 `self._devin_path` member 存真值；`_refresh_devin_path_display()`（elide + wrap tooltip + 空态探测说明）；`pick_devin_path` 写 member；新增 `clear_devin_path`；confirm/软检改读 member |

## 3. 正确性红线

真值/显示分离后 `devinPathLineEdit.text()` 是**损坏数据**（可能含 `…`），
所有读写路径必须走 `self._devin_path`；`text()` 仅为展示副产物。

## 4. 手验矩阵

- 长路径（68+ 字符）显示 `…` 截断 + tooltip 全路径换行
- 选择文件回填 → member 更新 → 保存 roundtrip 写全路径（非省略态）
- 「清空」→ 空态 placeholder 回归 + json 写 `""`
- 输入框不可聚焦编辑（禁用态观感走 `LINE_EDIT:disabled`）

## 5. 实施记录

按计划落位（v0.1.7 分支）：

- `win_ui.ui`：`devinPathLineEdit` `enabled=false` + 宽 295→250；`devinPathPickButton` 收窄 68 文案「选择…」；新增 `devinPathClearButton`「清空」(433,572,67,30)；uic 再生成
- 样式：`button_group` 加 `#devinPathClearButton`（`:disabled` 三态复用现成）
- `mitmproxy_config_dialog.py`：`self._devin_path` member 真值；`_refresh_devin_path_display()`（elide + `textwrap.wrap(56)` tooltip + 空态「未配置：自动探测」）；`pick_devin_path` 写 member；`clear_devin_path` 回退；confirm/软检改读 member
- 红线自查：全文件无 `devinPathLineEdit.text()` 真值读取残留
- 验证：ruff 归零、pytest 全绿、import OK

待办：GUI 手验四项（elide 截断/tooltip 全文/清空回退/roundtrip 写全路径）留人工确认。
