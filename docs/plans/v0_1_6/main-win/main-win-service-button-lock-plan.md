# 主面板服务按钮禁用态聚合（修 catchServerButton 使能泄漏）

> mcp-workdir-lock-plan 实施中发现的同型残留：`catchServerButton` 被 mock/MCP 两槽单源覆写，
> mock+MCP 并存时停其一即误启用抓包按钮，可绕过抓包↔mock/MCP 互斥。

## 1. 背景与问题

### 1.1 缺陷机制

`qt_win/app.py` 三个服务槽以**自身状态布尔绝对覆写** `catchServerButton`：

- `server_status_change`：`catchServerButton.setDisabled(disabled)`（mock 非 READY 即禁）
- `mitmproxy_server_status_change`：`setDisabled(mitmproxy_btn_disabled)`（自身过渡态）
- `mcp_server_status_change`：`catchServerButton.setDisabled(disabled)`（MCP 非 READY 即禁）

泄漏序列：mock RUNNING → MCP RUNNING → 停 MCP（READY）→ MCP 槽写 `setDisabled(False)` 重新启用抓包按钮，但 mock 还在跑 → 用户可点击启动抓包，mock+抓包并发运行，破坏互斥设计（对称方向「MCP RUNNING → mock RUNNING → 停 mock」同样漏）。

### 1.2 设计事实

- 互斥矩阵：抓包 ↔ mock/MCP 互斥；**mock 与 MCP 可共存**（MCP instructions 引用 mock 端口）。
- 桌宠菜单 `_pet_service_enabled`（~L1232）**已实现正确矩阵**且注明「复刻主面板跨服务禁用矩阵（双写点）」——复刻方是对的，被复刻的主面板是错的。

### 1.3 其余按钮核查

- `serverButton`（自身 + mitmproxy 写入）：mock↔抓包互斥，两写入方不会并存 → 无实际泄漏；
- `mcpServerButton`（自身 + mitmproxy 写入）：MCP↔抓包互斥 → 无实际泄漏；
- `staticDownloadButton`/`compressCheckBox`/各 SpinBox：仅自身槽写入 → 不涉及。

故真实泄漏仅 `catchServerButton`；另两按钮一并聚合属矩阵单源化卫生（消除双写、防未来泄漏），非缺陷修复。

## 2. 目标

1. `catchServerButton` 使能 = 自身非过渡态 ∧ mock READY ∧ MCP READY（根治泄漏）；
2. 三服务按钮使能统一走 `_pet_service_enabled` 同一份矩阵，主面板/桌宠单源；
3. 单服务路径行为完全不变；按钮**文案仍归各槽自管**，使能改聚合（职责分离）。

## 3. 方案

### 3.1 矩阵函数改名单源化

`_pet_service_enabled` → `_service_enabled(name)`，注释更新：由「复刻主面板矩阵的双写点」改为「跨服务禁用矩阵单源，主面板按钮与桌宠菜单共用」。`_refresh_pet_service_items` 调用点同步改名。

### 3.2 新增聚合刷新

```python
# 主面板三服务按钮可用性聚合：与 _service_enabled 同矩阵（跨服务互斥单源）
def _refresh_service_button_states(self) -> None:
  self.serverButton.setEnabled(self._service_enabled('mock'))
  self.catchServerButton.setEnabled(self._service_enabled('catch'))
  self.mcpServerButton.setEnabled(self._service_enabled('mcp'))
```

置于 `_refresh_work_dir_menu_state` 之后（「状态→控件可用性」聚合 helper 归拢）。

### 3.3 三槽改造

各槽**保留 setText，删除自身/跨服务 setDisabled**，末尾调 `_refresh_service_button_states()`：

| 槽 | 删除 | 保留 |
|---|---|---|
| `server_status_change` | `server_btn_disabled` 变量（删后 ruff F841 未用告警）+ `serverButton.setDisabled` + `catchServerButton.setDisabled` | `serverButton.setText`、SpinBox 三件套、edit_menu |
| `mitmproxy_server_status_change` | `mitmproxy_btn_disabled` 变量 + 三处按钮 setDisabled | `catchServerButton.setText`、`catchServerPortSpinBox`、edit_menu |
| `mcp_server_status_change` | `mcpServerButton.setDisabled` + `catchServerButton.setDisabled` | `mcpServerButton.setText`、`mcpServerPortSpinBox` |

`downloading_change` 无服务按钮写入，不动。

**时序安全**：同上一方案——状态字段赋值先于刷新调用，槽串行于 UI 线程。

**等价性论证**：`_service_enabled(name)` 内部先查自身过渡态（START_WAIT/STOP_WAIT → False），再查跨服务源；各槽状态已先赋值，故聚合结果 = 旧「自身过渡态禁用」∪「跨源禁用」之并集，单源路径逐位等价。

## 4. 边界

- RUNNING 态抓包按钮须保持可点（停止入口）：`_service_enabled('catch')` 自身态非过渡 → 查 mock/MCP READY；抓包运行时 mock/MCP 必为 READY（互斥保证启动时刻全停）→ 可点 ✓。
- 过渡态交叠不可能出现：任何服务进 START_WAIT 的前提是点击时其余源 READY（按钮/桌宠双侧门禁）。
- `downloading_change` 与三服务按钮无写入关系，下载并行不影响服务按钮。
- 退出清理路径 `_cleanup_in_thread` 走 `_stop_*` 同步方法 emit 信号，槽照常执行，无害。

## 5. 影响面

- **改动文件**：`qt_win/app.py` 单文件 —— 3 槽瘦身（各删 1 变量 + 1~3 行 setDisabled）+ 1 方法改名 + 1 新方法 + 2 处注释更新，净增约 1 行。
- **行为差异**：单服务路径无差异；mock+MCP 并存路径 `catchServerButton` 从「先停者解锁」改为「双 READY 才解锁」（缺陷修复级）。
- **副收益**：`_pet_service_enabled` 的双写注释债务消除——主面板/桌宠由「复制矩阵」变「共享矩阵」，后续改互斥规则只改一处。
- **0 改动确认**：桥协议、schema、web-v3、构建产物、桌宠菜单行为（同名函数改名等价）、SpinBox/复选框自管使能。
- **测试现状**：无覆盖，手测为准。

## 6. 验证

- `ruff check qt_win/app.py` 归零（重点确认删变量后无 F841）；
- 手测矩阵：

| # | 场景 | 预期 |
|---|---|---|
| 1 | mock RUNNING → MCP RUNNING → 停 MCP | 抓包按钮仍置灰（修复点） |
| 2 | MCP RUNNING → mock RUNNING → 停 mock | 抓包按钮仍置灰（对称修复） |
| 3 | 抓包单跑：启动 → RUNNING → 停止 | 按钮文案/使能原样回归 |
| 4 | 各服务 START_WAIT/STOP_WAIT | 自身按钮置灰、他服务按矩阵 |
| 5 | 桌宠右键菜单三服务项 | 与主面板使能逐位一致 |
| 6 | 三服务全 READY | 三按钮全可用 |

## 7. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12-13 | `_pet_service_enabled`→`_service_enabled` 改名单源化 + `_refresh_service_button_states` + 三槽瘦身 | `ruff check qt_win/app.py` 0 错，旧标识符/废弃变量无残留 | 未提交 |

## 方案修正

无。
