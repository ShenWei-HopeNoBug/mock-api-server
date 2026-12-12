# MCP 运行期锁定「更换工作目录」+ 菜单禁用态聚合

> 主面板启动 MCP 服务后，文件菜单「更换工作目录」应像抓包/Mock/下载一样禁用。
> 顺带修复既有缺陷：多源并存时单源退出会把菜单误解锁（使能泄漏）。

## 1. 背景与问题

### 1.1 MCP 缺口

`qt_win/app.py` 四个状态切换槽中，三个都会在非 READY 态锁定 `FILE.CHANGE_WORK_DIR`，唯独 `mcp_server_status_change`（~L514-536）只刷新按钮文案、端口输入框与抓包按钮，未触碰任何菜单项。

必要性：MCP 子进程启动时 `work_dir` 烧进 `McpServerRunConfig`，全部工具经 `MockDBCache.get(self.work_dir)` 定位 `mock.db`（`module/mcp_server.py`）。运行中允许更换工作目录 → 主面板指向新目录、MCP 仍读写旧目录的库 → 数据分裂，且 agent 侧无任何感知。

### 1.2 既有缺陷：使能泄漏

各槽用**自身状态的 `disabled` 布尔绝对覆写**菜单使能，不看其他占用源。而共存矩阵允许：

- mock 与 MCP 共存（抓包才互斥，见 `_pet_service_enabled` ~L1230-1243 双写注释）
- 下载与一切服务并行

泄漏序列示例：MCP RUNNING → mock RUNNING → 停 mock → `server_status_change('READY')` 把菜单重新启用，MCP 还在跑即可换工作目录。mock+下载、抓包+下载等组合同理（既有 bug，非本次引入）。

## 2. 目标

1. MCP 运行态与 START_WAIT/STOP_WAIT 过渡态均锁定「更换工作目录」；
2. 菜单禁用态改为**多占用源并集**，根治使能泄漏；
3. 单源（单一服务/任务）路径行为完全不变。

## 3. 方案

### 3.1 新增聚合刷新方法

置于 `_refresh_work_dir_display`（~L352）之后，同为工作目录相关 helper：

```python
# 「更换工作目录」锁定聚合：任一服务/任务占用 work_dir 即禁用，并集口径防并存时误解锁
def _refresh_work_dir_menu_state(self) -> None:
  locked = (
    self.server_status != 'READY'
    or self.mitmproxy_server_status != 'READY'
    or self.mcp_server_status != 'READY'
    or self.download_status != 'READY'
  )
  set_menu_item_disabled(self.file_menu, [
    {"action_name": FILE.CHANGE_WORK_DIR, "disabled": locked},
  ])
```

### 3.2 四个槽改调聚合方法

| 槽函数 | 现状 | 改为 |
|---|---|---|
| `server_status_change` | ~L414-416 `set_menu_item_disabled(file_menu, CHANGE_WORK_DIR…)` | `self._refresh_work_dir_menu_state()`；edit_menu 块保留不动 |
| `downloading_change` | ~L451-453 同上 | 同上 |
| `mitmproxy_server_status_change` | ~L490-492 同上 | 同上 |
| `mcp_server_status_change` | 无 | 末尾追加 `self._refresh_work_dir_menu_state()` |

**时序安全**：各槽均先 `self.*_status = text` 赋值再调刷新（server L406、download L446、mitmproxy L483、mcp L531 → 新调用在其后），且状态字段只在主线程槽内被改写（worker 线程经 signal emit 进入），读到的一定是最新快照。

**无并发竞态**：四个 signal 槽在 UI 线程串行执行，聚合读四个字段不会出现中间撕裂。

## 4. 边界与决策

- **中间态语义不变**：START_WAIT/STOP_WAIT 均非 READY → 锁定，与现状一致。
- **编辑菜单不动**：MCP 无专属编辑项。MCP 工具写 `mock.db` 与「编辑Mock数据」webview（`MITMPROXY_DATA_EDIT`）确有并发改库面，但 mock 服务运行时也从未禁该项（SQLite 并发安全，生效语义本就是「改完重启 mock 命中」），对齐宽松策略不禁；如需收紧属另一决策，不在本方案。
- **`select_work_dir` 不加防御**：菜单项是其唯一入口，禁用即闸门。
- **OPEN_WORK_DIR 不动**：打开目录浏览为只读查看，无一致性风险。
- **初始化无需调用**：四状态字段初值 READY，QAction 默认启用。

## 5. 影响面

- **改动文件**：`qt_win/app.py` 单文件 —— 4 个槽改写 + 1 个新私有方法，净增约 6 行（新方法 ~10 行 − 删除 3 块各 3 行）。
- **行为差异**：
  - 单源运行/停止路径：无差异；
  - 多源并存路径：菜单从「任一源退出即解锁」改为「全部 READY 才解锁」（缺陷修复级变化）。
- **0 改动确认**：桌宠/托盘（`_pet_service_enabled` 已有 mcp 项、托盘无工作目录项）、退出清理（`_cleanup_in_thread` ~L1005 已覆盖 MCP）、跨服务互斥矩阵、桥协议、schema、web-v3 侧、构建产物。
- **测试现状**：`tests/` 无菜单禁用状态机覆盖，验证以手测为准（可补 Qt 单测，本方案不含）。
- **已知残留（同模式，不在本方案）**：`catchServerButton` 同样被 `server_status_change`/`mcp_server_status_change` 单源覆写——mock 与 MCP 可共存，序列「mock RUNNING → MCP RUNNING → 停 MCP」会误启用抓包按钮，可绕过抓包↔mock 互斥（既有 bug）。如需收口可仿本方案给跨服务按钮做聚合刷新，另案处理。

## 6. 验证

- `uv run ruff check .` 归零；
- 手测矩阵：

| # | 场景 | 预期 |
|---|---|---|
| 1 | 启动 MCP → RUNNING | 「更换工作目录」置灰 |
| 2 | 停止 MCP → READY | 恢复可用 |
| 3 | MCP START_WAIT / STOP_WAIT | 置灰（中间态） |
| 4 | MCP+mock 并存，停 mock | 仍置灰（B 方案修复点，A 方案会泄漏） |
| 5 | MCP+下载并存，停其一 | 仍置灰 |
| 6 | 抓包/Mock/下载单源回归 | 与原行为一致 |
| 7 | 抓包↔MCP 互斥按钮、MCP+mock 共存 | 不变 |

## 7. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12-13 | 新增 `_refresh_work_dir_menu_state` + 四槽改调聚合 | `ruff check qt_win/app.py` 0 错 | 未提交 |

## 方案修正

无。
