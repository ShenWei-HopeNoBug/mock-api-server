# code 分实体风格硬约束（写入校验收紧）

> capture-config-ui-plan 的增量修正：`capture_db.CODE_PATTERN`（`^[a-zA-Z][a-zA-Z0-9_.\-]*$` 全集放行）按实体拆分为两条正则收紧——事件类型小写蛇形分段点分层级，规则/sink 全大写蛇形，`-` 移出字符集。web 侧表单镜像同纹校验（新建态），同批发布。
> web 侧配套方案：`mock-api-server-web-v3` 仓 `docs/plans/v0_1_7/capture/code-format-validation-changes.md`。

## 1. 变更动机

- 三实体 code 手填无章法：词表 `LOGOUT_TEST`（扁平大写）与范本 `order.paid`（点分层级）混存，规则/sink 大小写形态不一；
- 事件类型是**订阅分发键**（schema 注释定位），分层级语义值得形态约束；规则/sink 是实体身份，`UPPER_SNAKE` 常量感匹配「创建后不可改」语义；
- 字符集收紧 `-`：点分层级 + 段内下划线复合词（Stripe 词表惯例）两种分隔符已够，第三种只添乱。

## 2. 变更内容

### `lib/db/capture_db.py`

```python
# 分实体 code 形态：事件类型=小写蛇形分段点分层级（'order.paid'/'a_b.action'）；
# 规则/sink=全大写蛇形实体身份（'LOGIN_RULE'/'DEVIN_ACP_INBOX'）
EVENT_TYPE_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$')
ENTITY_CODE_PATTERN = re.compile(r'^[A-Z][A-Z0-9_]*$')
```

- `CODE_PATTERN` 拆为两常量：`validate_event_type` 用 `EVENT_TYPE_CODE_PATTERN`，`validate_capture_rule`/`validate_agent_sink` 用 `ENTITY_CODE_PATTERN`；
- 三条错误文案同步为新口径；
- `event.type` 仍走「须已注册类型」存在性校验，不叠 pattern。

### 测试

- `test_capture_db.py` 夹具批量改写：rule/sink 码全升 `UPPER_SNAKE`（`rule.demo→RULE_DEMO`、`devin_inbox→DEVIN_INBOX` 等），内嵌 SQL 字面值同步；
- 补拒例：类型 `Session.Login`/`order.paidBy`/`LOGOUT_TEST`，规则 `rule.demo`/`rule_demo`，sink `devin_inbox` 各判 `BIZ_PARAM_INVALID`。

### web 侧（同批）

- `apps/configEdit/constants/index.ts`：两正则 + 文案 + 三范本单源；
- 三 `useFormColumns` code 字段 `extraRules` 按 `!isEdit.value` 条件注入（antd 对 disabled 字段仍跑校验，编辑态存量行可能被老 code 卡死，仅新建拦）；placeholder 换分实体范本。

## 3. 影响面

| 面 | 影响 |
|---|---|
| 契约 | 写入校验收紧，破坏性——v0.1.7 未发布 + 唯一写入口是 webview 表单 + Qt/web 同批 |
| 存量数据 | 校验只管写入：违例行可读不可再写（编辑保存被校验拦），改名经 `ON UPDATE CASCADE` 一条 UPDATE 迁移；`server/` 用户数据不自动动 |
| 读路径 | 快照/匹配/投递零影响（pattern 只在 upsert 边界） |
| MCP | 无 capture 工具面，不涉及 |

## 4. 验证

- `uv run pytest`（夹具改写后全绿 + 新拒例）、`uv run ruff check .` 归零；
- web `npm run lint:changed` / `format:changed` / `build`；
- 手测：三表单新建非法 code 内联报错，合法提交正常；存量行编辑非 code 字段可保存。

## 5. 实施步骤（逐 commit 暂停确认）

1. `feat(catch)`：Qt 双正则 + 文案 + 夹具改写 + 拒例 + 本文档 → 暂停确认；
2. `feat(configEdit)`：web constants + extraRules + placeholder + 文档 → 同批；
3. 实施记录回填 + README 状态更新。

## 6. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-31 | `de0cc34` | `feat(catch)`：`CODE_PATTERN` 拆 `EVENT_TYPE_CODE_PATTERN`/`ENTITY_CODE_PATTERN` + 三校验器分用 + `rename_sink` 同纹 + 文案同步；测试夹具 rule/sink 码批量升 UPPER_SNAKE（~50 处）+ 新增分实体拒例；pytest 553 全绿、ruff 归零 |
| 2026-12-31 | `818a874`（web 仓） | `feat(configEdit)`：`configEdit/constants` 双正则单源 + 三表单 `extraRules` 新建态注入 + placeholder 范本 |

## 7. 方案修正

| 日期 | 修正 |
|---|---|
| - | - |
