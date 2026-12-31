# 「探测 devin」桥接口与 UI 入口移除

> capture-config-ui-plan 的增量修正：`/agent_sink/probe_devin` 桥接口与 sink tab「探测 devin」按钮整体下线——探测可见化职责已由 env 域 devin_path 全局入口承担，devin 专属接口挂在通用 sink 命名空间下语义错位。
> web 侧配套方案：`mock-api-server-web-v3` 仓 `docs/plans/v0_1_7/capture/sink-probe-devin-removal-changes.md`。

## 1. 变更动机

- **职责重复**：「探测 devin」（capture-config-ui-plan §2「探测链可见化」附加接口）与 env 域 devin_path 全局入口（抓包配置弹窗只读行 + 选择文件/清空，留空=自动探测）覆盖同一需求；
- **命名空间错位**：探测对象是全局环境而非某个 sink，`/agent_sink/*` 下挂 devin 专属接口在 sink 类型扩展（webhook/toast 等非 devin 系）后语义更说不通；
- **残留面**：行级「探测」已随 sink 表单摘除 devin_path 批次删除，表头按钮为漏网残留。

## 2. 变更内容

### Qt 侧

- `qt_win/capture_config_edit_dialog.py`：删 `_handle_sink_probe_devin` + `_REQUEST_HANDLERS` 中 `/agent_sink/probe_devin` 路由 + `resolve_devin_path`/`get_agent_dispatch_env` import（若无其他引用一并摘）；
- `lib/agent_dispatch/__init__.py`：摘除 `resolve_devin_path` 再导出——该导出为 probe handler 所加（ui-plan §3.4），外部消费者随本变更清零；本体留 `config.py` 供装配链自用；
- `CHANGELOG.md`：v0.1.7 条目摘除 `probe_devin` 表述（功能未发布即下线，对外无感知）。

### web 侧（同批）

- `views/captureSink/index.vue`：删「探测 devin」按钮 + `probing` 状态 + `onProbe` + `PROBE_SOURCE_LABEL`；
- `hooks/useCaptureSinkApi.ts`：删 `probeDevin` 方法与返回导出；
- `types/qt/captureConfig.d.ts`：删 `ProbeDevinParams`/`ProbeDevinResult`。

### 保留

- `lib/agent_dispatch/config.py::resolve_devin_path` 本体 + `tests/lib/agent_dispatch/test_config.py` 探测链用例（装配在用）；
- `/system/pick_directory|pick_file`（通用命名空间，sink workdir 等字段在用）。

## 3. 影响面

| 面 | 影响 |
|---|---|
| 桥契约 | 删 `/agent_sink/probe_devin`：破坏性契约变更——v0.1.7 未发布窗口 + web 产物随 Qt 同批打包，无存量消费方 |
| 装配链 | 零影响：`resolve_devin_path` 本体与 `create_agent_dispatcher` 探测调用不动 |
| env 域 | 零影响：devin_path 配置/探测入口在 `mitmproxy_config_dialog`，Qt 原生直连不过桥 |
| MCP | 无 capture 工具面，不涉及 |

## 4. 验证

- `uv run pytest`（`resolve_devin_path` 单测保持绿）、`uv run ruff check .` 归零；
- web `npm run lint:changed` / `format:changed` / `build`；
- 手测：sink tab 无探测按钮，新建/编辑/启停/删除正常。

## 5. 实施步骤（逐 commit 暂停确认）

1. `refactor(catch)`：Qt 侧 handler/路由/导出/CHANGELOG → 暂停确认；
2. `refactor(configEdit)`：web 侧按钮/hook/类型 → 暂停确认（同批发布）；
3. 实施记录回填 + README 状态更新。

## 6. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-31 | `ccee2f6` | `refactor(catch)`：删 `_handle_sink_probe_devin` + `/agent_sink/probe_devin` 路由 + dialog 两处 import；`__init__.py` 摘 `resolve_devin_path` 再导出；CHANGELOG 摘除 `probe_devin` 表述 |
| 2026-12-31 | `8fbe441`（web 仓） | `refactor(configEdit)`：按钮/`probeDevin`/`ProbeDevin*` 类型移除 |

## 7. 方案修正

| 日期 | 修正 |
|---|---|
| - | - |
