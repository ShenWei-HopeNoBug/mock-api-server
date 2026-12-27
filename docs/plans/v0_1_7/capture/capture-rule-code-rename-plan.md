# capture_rule 标识符 id → code 更名方案

> 前置方案：[capture-config-ui-plan](capture-config-ui-plan.md)（GUI 面板，更名动因由其实施暴露）/ [capture-config-db-plan](capture-config-db-plan.md)（`id` 命名源头）
> 状态：已实施
> 范围定位：`capture.db` schema 字段名 + 全链 dict/payload 键名统一；web 侧机械跟随（web-v3 仓 `apps/configEdit` + `types/qt/captureConfig.d.ts`）

## 1. 背景与动因

`capture_rule` 主键名 `id` 与仓内惯例冲突：mock.db 侧 `id` = 服务端 `generate_uuid` 发的无意义主键，`id` 命名天然引导「数据库自己生成」的错误预期；而 capture.db 三实体里 `capture_event_type.code`/`agent_sink.code` 已是「用户手填语义标识（`CODE_PATTERN`）」口径——`capture_rule.id` 干的是同一件事却用了会误导的字段名。更名为 `code` 使三实体标识符词汇统一，「id 为什么不自动生成」的问题从心智模型层消解（`code` 语义自带手填预期）。

**窗口期事实**：`capture.db` v1 schema 尚在 v0.1.7 未发布批内——直接改 `v1.sql` 无迁移包袱；dev 机 `data/capture.db` 删除重建（`CREATE TABLE IF NOT EXISTS` 不 ALTER 旧表）。

**非目标**：留空自动生成功能（`code` 口径下手填与兄弟 tab 一致，之前讨论的生成方案搁置，将来属正交优化）；`capture_event_type.code`/`agent_sink.code` 不动（本就同口径）。

## 2. 更名映射

| 旧 | 新 | 说明 |
|---|---|---|
| `capture_rule.id`（列/PK） | `code` | schema 层 |
| `rule_sink.rule_id`（FK 列） | `rule_code` | 与 `sink_code` 对称 |
| `CaptureRule['id']`（dict 键） | `code` | DAO 行形态/upsert/装配快照 dict 同步 |
| `CaptureRuleQuery.id_like` | `code_like` | 桥参数 `id`→`code` |
| `CaptureEventPayload.rule_id` | `rule_code` | 载荷字段（未发布窗口一并改） |
| `test_match` 返回 `{matched:[id]}` | `[code]` | 语义不变 |
| 方法形参/局部变量 `rule_id` | `rule_code` | `get_rule`/`delete_rule`/`_json_list`/`config.py`/`prompt.py` 等 |
| `dedupe_key` 成分 | 不变 | 成分值仍是标识本身，md5 内部键无感知；注释改述 |
| `capture_event_type.code`/`agent_sink.code` | 不动 | 本即同口径 |

## 3. Qt 仓影响面（`refactor`）

| 文件 | 点 |
|---|---|
| `schema/capture/v1.sql` | `id TEXT PRIMARY KEY`→`code`；`rule_sink.rule_id`→`rule_code`；注释行同步（顺带修 `event_description` 已作废的「回落词表」注释） |
| `lib/db/capture_db.py` | 全部 SQL（SELECT/WHERE/INSERT/DELETE/ON CONFLICT/EXISTS/ORDER BY）+ dict 键 `'id'`→`'code'` + `_validate_rule` 文案 + `id_like` 过滤字段 |
| `app_types/mitmproxy_types.py` | `CaptureRule.id`→`code`、`CaptureEventPayload.rule_id`→`rule_code`、`id_like`→`code_like` |
| `lib/capture/rule_match.py` | `rule.get('id')`、`payload['rule_code']`、cooldown 键变量、dedupe/cooldown 注释 |
| `lib/agent_dispatch/config.py` | `rule.get('id')` → rule_sink_map 键 + 注释 |
| `lib/agent_dispatch/dispatcher.py` | `payload.get('rule_id')` ×3（查名单+日志）+ 注释 |
| `lib/agent_dispatch/prompt.py` | `payload.get('rule_id')` ×2 |
| `qt_win/capture_config_edit_dialog.py` | `params.get('id')`→`'code'`、`'id_like'`→`'code_like'`、`r.get('id')`→`r.get('code')`、delete 参数 |
| 测试 | `test_capture_db.py`（fixture `'id'` 键、page/filter 断言、raw SQL 字符串）、`test_config.py`/`test_dispatcher.py`/`test_prompt.py`/`test_devin_cli.py`（`rule_id`/`'id'` 键）、`test_capture_consumers.py`/`test_request_catch.py`（`item['rule_id']` 断言） |

**零影响**：装配快照链路结构（dict 键随 DAO）；`MockDBCache`/`mock.db`；`module/`（只传 dict 不读 `id`）；MCP 工具面与文档集（无 rule 触点）。

## 4. web 仓影响面（`refactor`）

`types/qt/captureConfig.d.ts`（`CaptureRule.code`/`GetRulePageParams.code`/`DeleteRuleParams.code`）+ `views/captureRule`（type.d.ts `RuleForm.code`/`SearchForm.code`、config.ts 列 `'ID'`→`'Code'`、index.vue `row-key`/bodyCell/`togglingCode`/`ruleToForm`/`onCopy`/判重/搜索 label、RuleFormModal `formState.code`+rules+label、TestMatchModal 变量名文案）。

## 5. 验证与注意

- `pytest` 全量 + `ruff`；web `eslint`/`prettier`/`vite build`；
- **破坏性桥契约**：`/capture_rule/*` 参数与行 dict 键同改，Qt/web 同批发布；
- dedupe/cooldown 语义零变化（成分值仍是标识本身）；
- dev 机 `data/capture.db` 删除重建；
- 文档回填：本方案 README 登记；`capture-config-db-plan`/`capture-config-ui-plan`（Qt 仓）+ `capture-config-web-plan`（web 仓）各 +1 条方案修正；CHANGELOG 不动（同批内部更名对外无感知）。

## 6. 实施步骤

1. `refactor(catch)`：schema + DAO + 消费链 + handler + 测试 → 暂停确认；
2. `refactor(configEdit)`：类型 + 视图机械改名 → 暂停确认；
3. `docs`：三处方案修正回填（可并 2）。

## 7. 实施记录

### 2026-12-27 实施落地（commit 1~2 + docs）

- commit 1 `refactor(catch)`（`07c3c88`，18 文件）：`v1.sql` `capture_rule.id`→`code` PK、`rule_sink.rule_id`→`rule_code`（REFERENCES/复合 PK/注释同步，`event_description` 作废「回落」注释顺修为「规则级备注，单一来源」）；`capture_db.py` 全链 SQL/dict 键/`id_like`→`code_like`/形参 `rule_id`→`rule_code`（upsert sink 循环变量改 `sink` 消歧）；`mitmproxy_types` `CaptureRule.code`/`CaptureEventPayload.rule_code`/`code_like`；消费链 `rule_match`（cooldown 键/载荷）/`config`（rule_sink_map 键）/`dispatcher`/`prompt`/`app.py` 日志行；桥 `capture_config_edit_dialog` `params.get('code')`/`code_like`/test_match；测试 7 文件同步。
- commit 2 `refactor(configEdit)`（web-v3 仓 `094e515`，7 文件）：协议类型 `id`→`code`；captureRule 视图列 `ID`→`Code`、搜索/表单 label「规则 Code」、`row-key`/`togglingCode`/复制清空/判重 `item.code===code`/`deleteRule({code})`；TestMatchModal `matchedCodes`。
- docs：本方案 + `capture-config-ui-plan` §13 / `capture-config-db-plan` §16-3 / web `capture-config-web-plan` §11 各 +1 条方案修正。
- 回归：Qt 全量 `pytest` exit 0、`ruff` 归零；web `eslint` 0 error、`vite build` 通过。

## 8. 方案修正

（无——方案一次落准）
