# mitmproxy 配置弹窗 devin_path 输入位方案

> `agent_dispatch` 环境域（capture-agent-dispatch-env-plan）的 UI 批收口之一：
> 全局 `devin_path` 环境键补 Qt 原生弹窗输入位，免手改 JSON。
> sink 表单 `devin_acp` 类型等其余 UI 批项另立文档。

## 1. 背景与目标

env 域落地后 `devin_path` 唯一配置方式是手改 `server/config/mitmproxy_config.json`。
本方案在抓包配置弹窗（Qt 原生，`win_ui.ui` + `setupUi`）补输入行，三控件：
label + `QLineEdit` + 「选择文件…」按钮（`QFileDialog`，无需走桥）。

设计约束：

- 弹窗为 `.ui` + `pyside6-uic` 生成物——**改 .ui 再重新生成，不手改 `win_ui.py`**（红线）
- 行距规律 40px（y = 412/452/492/532）：新行插 y=572；底部按钮行 574→614；窗高 624→664
- 代码态 `_dispatch_hint`（dispatch_hint 禁态说明，`init_ui` 内 setGeometry）同步下移
- 读写沿用对象域语义：**读改写整对象**（保 `enabled` 与其余键），不硬校验

## 2. 目标形态

```
[devin 路径：] [QLineEdit 留空自动探测（PATH → 常见安装位）] [选择文件…]
```

| 控件 | 几何 | 说明 |
|---|---|---|
| `devinPathLabel` (QLabel) | (20, 572, 80, 32) | 「devin 路径：」AlignVCenter（同 `managedBrowserKindLabel`） |
| `devinPathLineEdit` (QLineEdit) | (105, 572, 295, 30) | placeholder「留空自动探测（PATH → 常见安装位）」；x 对齐 combobox |
| `devinPathPickButton` (QPushButton) | (410, 572, 90, 30) | 「选择文件…」→ `QFileDialog.getOpenFileName` `Executable (*.exe)` 回填 |

位移：`captureConfigPushButton`/`confirmPushButton` y 574→614；`_dispatch_hint` 代码几何 574→614；`Dialog` height 624→664。

## 3. 读写语义

- **读** `init_ui`：`agent_dispatch` dict → `.get('devin_path','')` → `setText`；非 dict/缺失 → 空串
- **写** `confirm`：读改写块加 `agent_dispatch['devin_path'] = self.devinPathLineEdit.text().strip()`
- **可编辑性**：永远可编辑——env 属性不随「投递到 agent」勾选置灰
- **写不硬校验**：非空且文件不存在 → `msg_info` 提示「路径不存在，仍会保存；装配时回落自动探测」仍写库（与 workdir 软检同哲学）
- **不加「探测」按钮**：sink 管理页已有页级探测入口，避免重复面

## 4. 改动清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `qt_ui/mitmproxy_config_win/win_ui.ui` | Dialog 高 +40；两按钮 y→614；新增 label/lineedit/button 三控件 |
| 2 | `qt_ui/mitmproxy_config_win/win_ui.py` | `uv run pyside6-uic win_ui.ui -o win_ui.py` 重新生成（不手改） |
| 3 | `qt_ui/mitmproxy_config_win/mitmproxy_config_win_style.py` | 引 `LINE_EDIT` 片段；`button_group` 名单加 `#devinPathPickButton` |
| 4 | `qt_win/mitmproxy_config_dialog.py` | `init_ui` 读回填 + placeholder/tooltip；`add_events` 接 pick → `QFileDialog`；confirm 写键 + 非法路径 `msg_info`；`_dispatch_hint` 几何下移 |

## 5. 影响面

| 面 | 评估 |
|---|---|
| 代码 | 4 文件 ~60 行；uic 再生成是唯一的红线动作 |
| 桥/契约/web 仓 | 零——Qt 原生弹窗不走 bridge |
| 数据/存储 | 零 schema 变化；读改写逻辑已就位，纯加输入位 |
| 测试 | 弹窗无单测覆盖；手验矩阵见 §6 |
| 风险 | 极低；`setFixedSize` 在 `setupUi` 后执行，窗高由 .ui 自身承载 |

## 6. 实施步骤与手验

1. `.ui` 编辑 → uic 再生成 → 样式文件 → dialog 代码 → `ruff check` 归零
2. 手验：开弹窗回填现值 → 改值保存 → json roundtrip → 重开回填一致
3. 手验：选择文件按钮回填；手填不存在路径 → 保存时 `msg_info` 提示但仍写入
4. 手验：置灰 hint 与新行不重叠（watch 关时 hint 显示在新行下方按钮行左侧）

## 7. 实施记录

按计划落位（v0.1.7 分支）：

- `win_ui.ui`：窗高 624→664，按钮行 574→614，新增 `devinPathLabel`/`devinPathLineEdit`/`devinPathPickButton`（y=572）；`pyside6-uic` 再生成 `win_ui.py`
- `mitmproxy_config_win_style.py`：引入 `LINE_EDIT` 片段，`button_group` 加 `#devinPathPickButton`
- `mitmproxy_config_dialog.py`：`init_ui` 读 `dict.devin_path` 回填（非 str 回落空串）；`confirm` 写键 + 非空不存在路径 `msg_info` 软检提示仍保存；`pick_devin_path` 走 `QFileDialog.getOpenFileName`（`Executable (*.exe)`）；`_dispatch_hint` 几何 574→614
- 验证：`ruff check` 归零、`pytest` 全绿、模块 import OK

待办：GUI 手验（弹窗回填/roundtrip/选择文件/非法路径提示/hint 不重叠）需启动应用人工确认。
