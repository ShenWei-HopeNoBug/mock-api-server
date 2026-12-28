# 置灰态可视化：CHECK_BOX disabled 三态 + 投递禁态原因明示

> 抓包配置弹窗「投递到 agent」随「监控规则触发」联动置灰但 UI 上完全不可辨——根因是共享 `CHECK_BOX` QSS 片段未定义 `:disabled` 态，属全仓通病。方案 A（checkbox disabled 三态）+ B2（禁态原因常驻 hint，维持置灰交互）+ C（其余共享片段同款补齐）。

## 1. 背景与根因

### 1.1 现象

`mitmproxy_config_dialog.py` 中「投递到 agent」（`agentDispatchCheckBox`）的可用态从属于「监控规则触发」（`captureWatchCheckBox`）：

- 初始：`setEnabled(capture_watch is True)`（line 154）
- 联动：`captureWatchCheckBox.toggled → agentDispatchCheckBox.setEnabled`（line 193）

监控未勾时投递框置灰（勾选值保留，是「无事件源投递无意义」的归属式置灰设计）——但用户在 UI 上**完全看不出它被置灰**。

### 1.2 根因

`qt_ui/common_style.py` 的 `CHECK_BOX` 片段只定义三态：

```css
QCheckBox{ color:$TEXT; }
QCheckBox::indicator{ border:1px solid $INDICATOR_BORDER; background-color:$PANEL_BG; }
QCheckBox::indicator:checked{ background-color:$ACCENT; border:1px solid $ACCENT_DEEP; }
```

**无 `:disabled` 规则**。置灰时文字仍 `$TEXT`(96,62,30)、指示框仍 `$PANEL_BG`+暖棕边——与可点态逐像素相同。对照 `button_group`（同文件 28-51 行）有完整 `:disabled` 三态，故按钮置灰可见、复选框置灰不可见。

### 1.3 同类隐患（全仓"假置灰"）

共享片段中 `SPIN_BOX`/`COMBO_BOX`/`TEXT_EDIT`/`LINE_EDIT`/`LIST_WIDGET` 均无 `:disabled`；`DIALOG_BASE`/`MODULE_TEXT` 的 `QLabel` 同缺。现网受影响路径：

- 抓包配置弹窗：`captureRecordCheckBox` 关 → `_refresh_record_widgets` 置灰整片（两 ListEditModule、边抓边存 checkbox、攒批阈值 label+spin）；`managedBrowserCheckBox` 关 → 档位 combo 置灰
- 主窗口：服务运行时 `compressCheckBox` + 4 个端口 SpinBox 置灰（`app.py:489-491/524/554/605`；spinbox 走 `main_win_style.py` 内联样式，同缺 disabled）
- ListEditModule：整模块置灰时内部 label/列表框不可辨（按钮走 `button_group` 已有 disabled）

### 1.4 叠加问题：禁态原因不可达

Qt 禁用控件不弹 tooltip。`agentDispatchCheckBox` 的 tooltip 写有前置条件（"须监控规则触发开"），但恰恰在置灰状态下不可 hover——用户没有任何途径知道为何不能点。

## 2. 方案

### 2.1 A：`CHECK_BOX` 补 disabled 三态（`common_style.py`）

```css
QCheckBox{ color:$TEXT; }

QCheckBox:disabled{ color:$DISABLED_TEXT; }

QCheckBox::indicator{
  width:14px; height:14px; border-radius:3px;
  border:1px solid $INDICATOR_BORDER; background-color:$PANEL_BG;
}

QCheckBox::indicator:checked{ background-color:$ACCENT; border:1px solid $ACCENT_DEEP; }

QCheckBox::indicator:disabled{ border:1px solid $DISABLED_BORDER; background-color:$DISABLED_BG; }

QCheckBox::indicator:checked:disabled{ background-color:$ACCENT_DIM; border:1px solid $DISABLED_BORDER; }
```

`checked:disabled` 引入调淡橙——专为本弹窗「置灰但保留勾选值」场景（`agent_dispatch=true` 跨监控关态存留，重开弹窗呈"灰着的勾"）：视觉语义「配置保留、当前不生效」，与未勾态可区分。

`config/theme.py` `PALETTE` 追加：

```python
'ACCENT_DIM': (222, 175, 120),    # 调淡橙：勾选保留但禁态（置于 ACCENT 条目旁）
```

- 特异性：`:checked:disabled` 伪类多于 `:disabled` 天然胜出；仍按 `:disabled` → `:checked:disabled` 顺序书写保底。

### 2.2 B2：禁态原因常驻 hint（维持置灰交互，不动 .ui）

禁用控件无 tooltip → 以**随禁态同步显隐的常驻小字 hint** 承载原因：

1. `qt_ui/mitmproxy_config_win/mitmproxy_config_win_style.py` window 串追加：
   ```python
   + qss('#dispatchHintLabel{ color:$DISABLED_TEXT; font-size:9pt; }')
   ```
2. `qt_win/mitmproxy_config_dialog.py` `init_ui`（label 创建于 checkbox 回填之后）：
   ```python
   # 禁态原因 hint：agent 投递受监控订阅门控（禁用控件不出 tooltip，原因常驻明示）
   hint = QLabel('※ 投递到 agent 需先开启监控规则触发', self)
   hint.setObjectName('dispatchHintLabel')
   hint.setGeometry(20, 574, 225, 30)        # 按钮行左侧空档
   hint.setVisible(capture_watch is not True) # 初态：watch 关 → 显示
   self._dispatch_hint = hint
   ```
   `add_events` 加一行（`toggled(bool)` 与 `setHidden(bool)` 签名天然匹配，无需 slot）：
   ```python
   self.captureWatchCheckBox.toggled.connect(self._dispatch_hint.setHidden)
   ```
   顺带补监控框 tooltip（enabled 控件 tooltip 可达，零 .ui 改动）：
   ```python
   self.captureWatchCheckBox.setToolTip('命中 capture.db 已启用规则的请求产生监控事件；开启后「投递到 agent」可选')
   ```

- `QLabel` 已在文件 imports 内；不改 `.ui`/`win_ui.py` 生成物；`setEnabled` 联动矩阵、`confirm()` 保存语义、勾选值保留性质全不变。

### 2.3 C：其余共享片段同款补 disabled

`common_style.py` 各片段追加（模式统一）：

| 片段 | 追加规则 |
|---|---|
| `SPIN_BOX` | `QSpinBox:disabled{ color:$DISABLED_TEXT; border:1px solid $DISABLED_BORDER; background-color:$DISABLED_BG; }` |
| `COMBO_BOX` | `QComboBox:disabled{ ...同款... }` |
| `TEXT_EDIT` | `QTextEdit:disabled{ ...同款... }` |
| `LINE_EDIT` | `QLineEdit:disabled{ ...同款... }` |
| `LIST_WIDGET` | `QListWidget:disabled{ border:1px solid $DISABLED_BORDER; background-color:$DISABLED_BG; }` |
| `DIALOG_BASE` | `QLabel:disabled{ color:$DISABLED_TEXT; }` |
| `MODULE_TEXT` | `QLabel:disabled{ color:$DISABLED_TEXT; }` |

外加 `qt_ui/main_win/main_win_style.py` 内联 `QSpinBox` 块补同款 `:disabled`（不走共享片段，单开一行）。

## 3. 影响面

| 文件 | 变更性质 |
|---|---|
| `qt_ui/common_style.py` | 7 个片段增量追加 disabled 规则 |
| `config/theme.py` | PALETTE +`ACCENT_DIM` |
| `qt_ui/mitmproxy_config_win/mitmproxy_config_win_style.py` | +`#dispatchHintLabel` 选择器 |
| `qt_win/mitmproxy_config_dialog.py` | +hint label +1 connect +初态可见性 +tooltip 补写 |
| `qt_ui/main_win/main_win_style.py` | +`QSpinBox:disabled` 一条 |

### 3.1 逐消费方核查（`setDisabled`/`setEnabled` 全仓 grep 对账）

| 窗口 | 现有置灰路径 | 修复后 |
|---|---|---|
| 抓包配置弹窗 | agentDispatchCheckBox / managedBrowserKindComboBox / 录制区 6 控件 | 全部可见 + hint |
| 主窗口 | compressCheckBox / 4×端口 SpinBox / 服务按钮（button_group 已有态） | checkbox/spinbox 补齐 |
| ListEditModule | 整模块随录制关闭置灰；按钮已有态 | label/列表框补齐 |
| download_config / server_config / output_static / text_input | 无对应控件置灰路径（output_static 置灰全是按钮，已有态） | 增量规则为无害 no-op |
| ManagedBrowserResetDialog | checkbox 从不置灰 | no-op |

### 3.2 零改动区

`.ui`/`win_ui.py` 生成物、交互逻辑（`setEnabled` 联动矩阵）、`confirm()` 保存语义、配置格式、桥协议、web 仓、打包流程、测试文件——全部不动。

## 4. 风险与注意点

1. **QSS 伪态特异性**：`:checked:disabled` > `:disabled`，按序书写保底；
2. **`QListWidget::item:disabled` 不在 Qt 官方 item 伪态表**：列表项文字置灰不确定生效——实施时验证，不生效可接受（模块 label/按钮已灰足以传达禁态）；
3. **hint label 几何**：y=574 按钮行左空档 225px ≥ 文案 ~170px（9pt）；后续 .ui 改版需复核位置；
4. **"灰着的勾"验证路径**：需构造 `capture_watch=false + agent_dispatch=true` 配置（开两者→保存→关监控→保存→重开）或直接改 `server/config/mitmproxy_config.json`。

## 5. 验证

- `uv run ruff check .` 归零；
- `uv run python main.py` → 抓包配置弹窗手动矩阵：
  - 监控关：投递框灰 + hint 显示；勾监控 → 投递可点 + hint 隐；
  - `capture_watch=false + agent_dispatch=true` 配置下：投递呈"调淡橙勾"形态；
  - 录制关：整片区（列表/边抓边存/阈值 label+spin）可见置灰；
- 主窗口：启动任一服务 → 端口 spinbox/compressCheckBox 可见置灰；
- 其余弹窗巡检：禁态控件无不一致渲染。

## 6. 实施顺序

1. `theme.py` +`ACCENT_DIM`；
2. `common_style.py` 7 片段补 disabled；
3. `main_win_style.py` QSpinBox 补一条；
4. `mitmproxy_config_win_style.py` +`#dispatchHintLabel`；`mitmproxy_config_dialog.py` hint/tooltip/connect；
5. `ruff check` 归零 + 手动矩阵验证 §5；
6. `fix(ui)` 或 `style(ui)` 单 commit，Refs 指本文件。

## 7. 实施记录

### 2026-12-28 实施完成（§6 步骤 1–4）

- **theme.py**：`PALETTE` +`'ACCENT_DIM': (222, 175, 120)`（置于 ACCENT_DEEP 后）
- **common_style.py**：`CHECK_BOX` 补 `QCheckBox:disabled` + `::indicator:disabled` + `::indicator:checked:disabled` 三条；`DIALOG_BASE`/`MODULE_TEXT` 各补 `QLabel:disabled`；`LINE_EDIT`/`SPIN_BOX`/`TEXT_EDIT`/`COMBO_BOX`/`LIST_WIDGET` 各补 `:disabled` 一条
- **main_win_style.py**：内联 `QSpinBox` 块补 `QSpinBox:disabled`
- **mitmproxy_config_win_style.py**：改多行组合写法 + 追加 `#dispatchHintLabel` 选择器（9pt `$DISABLED_TEXT`）
- **mitmproxy_config_dialog.py**：`captureWatchCheckBox.setToolTip` 代码覆盖 .ui 旧文案（顺带去除已过时的「编辑面为后续迭代」）；`init_ui` 建 `_dispatch_hint`（x20 y574 w225 h30，初态 `capture_watch is not True` → show）；`add_events` +`toggled → setHidden` 直连
- **验证**：`ruff check .` 归零；`pytest` 511 passed / 1 skipped；样式模块 import 渲染无 KeyError、`ACCENT_DIM` 字面量在位
- **遗留**：手动矩阵冒烟 §5 待真机执行（重点 `checked:disabled` 形态与 hint 显隐联动）

## 8. 方案修正

（暂无）
