# devin_acp 会话语义收窄为「轮次级」（拆 session_id 回写领养）

> 上游方案：[capture-agent-acp-sink-plan](capture-agent-acp-sink-plan.md)。增量点：`session_id`
> 空值语义由「首事件 `session/new` 自建并回写 DB 永久领养」改为「每抓包轮次自建、仅内存
> 持有」；非空语义不变（用户钉住每轮 `session/load` 领养）。随之拆除 `on_session_created`
> 回写钩链路与 DAO `update_sink_session_id`。

## 1. 变更动机

pinned 会话按「自建即回写领养」落地后，devin 会话跨抓包轮次无限复用，暴露三个问题：

- **上下文无界增长**：每事件一回合累积在同一 devin 会话，多轮抓包后每发
  `session/prompt` 都背着全量历史 token 成本；devin 侧长会话压缩/截断行为未探明
  （FINDINGS.md 未验证台账），无人值守长跑是成本与可靠性的双重斜坡。
- **跨轮状态串味**：上轮 agent 的结论与上下文带进新轮次——对「一轮抓包 = 一件独立
  任务」的用法是污染；抓包会话本身就是天然任务边界。
- **无重置出口**：会话「聊废」后只能手改 DB 或 `devin rm`，没有轮替机制。

使用直觉修正：**一个抓包 session 生命周期内只创建维护一个 devin acp 会话**
（轮内 pinned、跨轮必新）比「无限复用」更贴任务感。且进程模型本来就「轮内常驻、
停抓包销毁」——轮替边际成本≈0：`session/new` 与 `session/load` 开销同级。

## 2. 方案选型

| 方案 | 做法 | 结论 |
|---|---|---|
| A（采纳） | `session_id` 语义划分：**空 = 每轮自建仅内存；非空 = 用户钉住每轮领养**；拆回写链路 | 零 schema/配置新增；「空即轮转」直觉语义；`session_id` 回归纯用户输入 |
| B | 加 `session_mode: pinned|per_round` 列（schema v2） | 否决：只多表达「自建但永久钉住」一个无真实需求的态，却引入 schema 迁移 + DAO/校验/UI 全链改动 |

轮内一致性无损：`session/new` 成功后 `self.session_id` 内存置位——轮内 acp 崩溃
respawn 走 `_ensure_ready` 的 `session/load` 分支领养**本轮同会话**，现有代码路径
天然支持，要拆的只有「回写」一件事。

## 3. 变更内容

### sink 层（`lib/agent_dispatch/devin_acp.py`）

- 删 `OnSessionCreated` 别名、`__init__` 的 `on_session_created` 形参、
  `self._on_session_created` 成员。
- `_ensure_ready`：`session/new` 成功后删 `on_session_created` 回调块；保留
  `self.session_id` 赋值与 info 日志行（`agent sink {} 自建专用会话 {}` 即新语义下的
  观测面）。
- 文件头 docstring 改述：「自建→回写领养」→「自建→仅内存本轮；session_id 非空 =
  用户钉住每轮领养」。

### 装配层（`lib/agent_dispatch/config.py`）

- 删 `OnSessionCreated` 别名及注释；`create_agent_dispatcher`/`_build_sink`/
  `_build_devin_acp` 删 `on_session_created` 形参与透传；`_build_devin_acp` 注释改述。

### 调用点（`qt_win/app.py`）

- 删 `create_agent_dispatcher(...)` 的
  `on_session_created=CaptureDBCache.get(self.work_dir).update_sink_session_id` 实参
  及其注释；`CaptureDBCache` import 保留（`_on_cleanup` 的 `close_all` 仍用）。

### DAO / 契约 / DDL 注释

- `lib/db/capture_db.py`：删 `update_sink_session_id`（回写撤离后零调用方）；
  `validate_agent_sink` 注释微调（校验逻辑不变）。
- `app_types/agent_dispatch_types.py`：`DevinAcpSinkConfig.session_id` 注释改述
  「空 = 每抓包轮次 `session/new` 自建（仅内存）；非空 = 每轮 `session/load` 领养」。
- `schema/capture/v1.sql`：`agent_sink_devin_acp.session_id` 列注释同步改述
  （纯注释，未发布窗口就地改）。

### 测试

- `tests/lib/agent_dispatch/test_devin_acp.py`：`_make_sink` 去 `on_created`；
  `test_empty_session_id_creates_and_writes_back` 改写为「`session/new` 一次 +
  `self.session_id` 内存置位、无外部回调」；`test_adopted_session_loads_without_write_back`
  删 `created` 断言（领养路径不产生 `session/new`，语义不变）。
- `tests/lib/agent_dispatch/test_config.py`：删 `test_on_session_created_hook_injected`。
- `tests/lib/db/test_capture_db.py`：删 `test_update_sink_session_id`。

## 4. 影响面

| 面 | 评估 |
|---|---|
| 行为变化 | `session_id` 空的 acp sink：跨轮复用 → 每轮新会话（任务边界）。`session/new` 响应丢失重试产生孤儿的暴露面与现状相同，无回归 |
| 观测面收窄 | UI sink 列表不再见回填 id（原方案「UI 列表可见回填 id」收益作废）；剩余观测 = APP_LOGGER 自建日志行 + `devin list`/Desktop 会话列表（首 prompt 自动命名，逐轮积累可作台账） |
| devin list | 每轮每 sink 新增一会话——长期积累；GC 属二期（`session/delete` 对未加载会话有效性未探明，`devin rm --force` 已实证兜底） |
| 存量数据 | `server/data/capture.db` 已回写的 id 被当「用户钉住」每轮领养；未发版零迁移，手动 `UPDATE agent_sink_devin_acp SET session_id=''` 切新语义 |
| 逃生口 | 手动配 `session_id` 非空 = 恢复跨轮复用语义（DB 直插即达，无新配置项） |
| 原方案作条目 | §5「回写钩跨线程」风险、`update_sink_session_id` DAO 面、`on_session_created` 装配面随之消除；§7 决策表「`session_id` 回写 = 做」「pinned 跨重启复用」被本文反转 |
| 不动面 | `base_sink`/`dispatcher`/`prompt`/`acp_client` 骨架协议层零改；`captureConfig` 桥命名空间无影响；`lib/capture/*` 产事件侧无关；`explore/devin/*` 探针不动；web-v3 本批不动（acp 表单本即不支持——将来补表单时 `session_id` 改非必填按新语义写文案，连带修 `prompt_timeout` 编辑/启停重置 300 的既有 wart） |

## 5. 验证

- `uv run pytest tests/lib/agent_dispatch tests/lib/db/test_capture_db.py`、
  `uv run ruff check .` 归零。
- 手测：空 `session_id` 连抓两轮 → `devin list` 出现两个会话、
  `agent_sink_devin_acp.session_id` 恒空；预填非空 id → 两轮均 `session/load`
  领养同一会话；轮内杀 acp 进程 → respawn 后 load 领养本轮同会话。
- 实施后按仓规补记：`FINDINGS.md` 立项结论 pinned 描述加注；`CHANGELOG.md` 行为变更条目。

## 6. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-30 | `d912ed6` | `devin_acp.py` 拆 `on_session_created` 钩与回写块；`config.py` 删 `OnSessionCreated` 别名与三处透传；`app.py` 去注入实参；`capture_db.py` 删 `update_sink_session_id`；`agent_dispatch_types`/`v1.sql` 注释语义同步；测试 3 文件同步（`pytest` 全绿、`ruff` 归零）；`CHANGELOG.md`/`FINDINGS.md` 补记 |

## 7. 方案修正

| 日期 | 修正 |
|---|---|
| - | - |
