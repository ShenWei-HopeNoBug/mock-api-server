# 事件语义双字段分投递：event.type_description 入载荷

> capture-config-ui-plan 的增量修正：词表 `description` 以**独立字段** `type_description` 进规则读侧 dict 与 `CaptureEventPayload`，prompt 语义头拆「类型释义/投递备注」两行——部分修正 2026-12-27 「词表不进投递面」结论（修正的是投递形态，非字段语义）；web 侧表单 label 消歧同批。
> web 侧配套方案：`mock-api-server-web-v3` 仓 `docs/plans/v0_1_7/capture/event-desc-dispatch-changes.md`。

## 1. 变更动机

双 description 表象重复（用户反馈）：词表 `description` 与规则 `event_description` 在 UI 同为「描述」label，看似重复字段。实考语义为两层不同受众：

| 字段 | 语义 | 受众/去向 |
|---|---|---|
| `capture_event_type.description` | 类型规范释义（「这类事件是什么」） | 配置人；词表文档位、UI 下拉 tooltip |
| `capture_rule.event_description` | 规则级语境备注（「这次命中要传达什么」） | 消费 agent；进 payload `description` → prompt「说明」行 |

现状两个真实问题：

1. **UI 消歧失败**：两表单 label 均「描述」、placeholder 语义近似，用户无法分辨，易两边填同一段话；
2. **语义底座不送达**：词表释义是类型最规范的释义文本却不进投递面——规则备注一空，agent 收到的 `event_type` 只剩裸 code（如 `LOGOUT_TEST`），零语义上下文。

### 与 2026-12-27 否决案的边界

`capture-config-ui-plan` §13 当时作废的是**回落形态**：`payload.description = event.description or type_description`——单字段、双来源、隐式覆写，「备注是覆写还是兜底」有歧义。本变更为**分字段形态**：两字段各占载荷键位、无覆写路径，各字段仍各自单一来源。否决动机（双源歧义）在新形态下不成立，故不构成回摆。

## 2. 方案选型

| 方案 | 做法 | 结论 |
|---|---|---|
| A | 现状不动，仅 UI 文案消歧 | 否决：agent 语境缺口仍在，词表释义继续空转 |
| B（采纳） | 分字段投递：payload +`type_description`，prompt「类型释义/投递备注」两行；UI label 消歧同批 | 各字段单一来源无覆写；释义作底座、备注作语境，agent 拿全上下文 |
| C | 恢复回落（`description or type_description`） | 否决：即 12-27 已否决形态，覆写歧义未消 |
| D | 删 `event_description`，投递只留词表释义 | 否决：丢每规则语境（同类型多规则无法区分投递意图） |

## 3. 变更内容

### 契约（`app_types/mitmproxy_types.py`）

- `RuleEvent` +`type_description: str`——词表释义，**DAO 读侧附加、写侧忽略**（口径同 `created_at`/`updated_at` 读侧字段）；
- `CaptureEventPayload` +`type_description: str`——词表释义。

### DAO（`lib/db/capture_db.py::_rule_rows`）

- SELECT +`t.description`；`FROM capture_rule r LEFT JOIN capture_event_type t ON r.event_type = t.code`；
- **LEFT JOIN 而非 INNER**：`type_description` 为附加信息，词表行非常规缺失（FK 失效）时规则不该从所有读面消失；FK 正常时两者等价；
- dict `event` → `{type, description, type_description}`（`t.description or ''` 兜底 NULL）；行索引顺移；
- 生效面：`list_rules`/`list_rules_page`/`get_rule` 共用 `_rule_rows` 自动携带；`_rule_where`/`get_rule_count` 只涉 `r.*` 无影响；
- 写侧零改动：`upsert_rule` 列清单固定、`_validate_rule` 不拒未知键（`type_description` 即便回传也安全忽略）；
- 原「单一来源」注释改写为两列各源说明。

### 载荷（`lib/capture/rule_match.py::_build_payload`）

- +`'type_description': event.get('type_description', '')`——快照 dict 透传，子进程装配零新依赖。

### prompt（`lib/agent_dispatch/prompt.py::render_prompt`）

- 语义头：「事件」行不变；`type_description` 非空时插一行 `类型释义：{}`；`说明：` 改 `投递备注：`（与表单 label 对齐）；
- `render_digest` 摘要行不含描述字段，不动。

### 测试

- `tests/lib/db/test_capture_db.py`：`type_description` 读值断言 + 词表空释义 → `''` 用例；
- `tests/lib/capture/test_rule_match.py::TestBuildPayloadDescription`：扩为双字段各自独立断言（`description` 空不吞 `type_description`）；类 docstring「不回落」措辞更新为「分字段各源」；
- `tests/lib/agent_dispatch/test_prompt.py`：fixture +`type_description`；断言「类型释义」「投递备注」行渲染 + 缺省时无「类型释义」行；
- 其余 fixture 不动（`total=False` + `.get` 兜底）。

## 4. 影响面

| 面 | 影响 |
|---|---|
| schema/迁移 | 零变更：纯读侧 JOIN + dict/payload 加键，无 ALTER |
| 写路径 | 零影响：校验不拒未知键，upsert 列清单固定 |
| 快照链路 | `list_rules` → `app.py` 装配 → `RuleMatchConsumer` dict 透传自动携带 |
| 桥契约 | `/capture_rule/list` 行 `event` +`type_description`，**纯增量**；handler JSON 透传不改代码；按红线与 web 侧同批发布 |
| 兼容性 | `RuleEvent`/`CaptureEventPayload` 均 `total=False`：新后端+旧 web 多键被忽略；新 web+旧后端字段缺省——双向兼容 |
| 消费方 | dispatcher 不读新字段；prompt 渲染同步改方可见 |
| MCP | 无 capture 工具面，不涉及 |
| 性能 | 词表小表 + PK JOIN，可忽略 |

## 5. 验证

- `uv run pytest` 全量、`uv run ruff check .` 归零；
- 手测：面板两表单 label/placeholder 确认；触发一条事件检查 agent 消息「事件/类型释义/投递备注」语义行。

## 6. 实施步骤（逐 commit 暂停确认）

1. `feat(catch)`：DAO JOIN + 契约 + payload + prompt + 测试 → 暂停确认；
2. `feat(web)`（web-v3 仓）：d.ts 补字段 + label 消歧 → 暂停确认（与 1 同批发布）；
3. 实施落地后回填本文档「实施记录」与 README 状态。

## 7. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-31 | `ce94e66` | `feat(catch)`：`_rule_rows` LEFT JOIN 词表带 `t.description`（`event` 三键）；`RuleEvent`/`CaptureEventPayload` +`type_description`；`_build_payload` 载荷新键；`render_prompt` 拆「类型释义/投递备注」行（释义非空才出）；测试 3 文件断言更新 + 3 新用例 |
| 2026-12-31 | `10f7783`（web 仓） | `feat(configEdit)`：d.ts 补 `type_description`；词表/规则表单「描述」→「类型释义」/「投递备注」；`eventTypeTooltip` 取随行值并删 `eventTypeMap` |

## 8. 方案修正

| 日期 | 修正 |
|---|---|
| - | - |
