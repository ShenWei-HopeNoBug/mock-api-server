# 触发规则 response_status 收窄 int[]（空 = 任意）

> capture-config-db-plan 的增量修正：`trigger.response_status` 契约由 `int | List[int]`（缺省=任意）收窄为 `List[int]`（缺省/空 = 任意），修复「启用/禁用回写被校验拒绝」与「任意状态规则永不命中」双 bug；web 侧表单恒发数组，同批发布。
> web 侧配套方案：`mock-api-server-web-v3` 仓 `docs/plans/v0_1_7/capture/rule-status-list-changes.md`。

## 1. 变更动机

`response_status` 的「任意」语义在链路各层表示不一致，端到端是断的：

| 层 | 「任意」表示 | 位置 |
|---|---|---|
| 存储 | `'[]'`（NOT NULL DEFAULT '[]'，注释「空=任意状态」） | `schema/capture/v1.sql` |
| DAO 读 | `[]`（`_json_list` 解码） | `lib/db/capture_db.py::_rule_rows` |
| DAO 写校验 | 只认 `None`/缺省，`[]` 拒写 | `lib/db/capture_db.py::_validate_response_status` |
| 匹配器 | `None`=任意；`[]`=**永不命中**（`status_code in []`→False） | `lib/capture/rules.py::match_capture_rule` |
| web 表单提交 | `undefined`（`normalizeStatus` 空→undefined，单值退化标量 int） | web 仓 `RuleFormModal` |
| web 启停切换 | 整行回传读出的 `[]` | web 仓 `captureRule/index.vue::onToggleEnabled` |

暴露的两个 bug：

1. **启用/禁用报错**：`onToggleEnabled` 整行回传 `response_status: []` → 写校验拒 `[]`（「须为 int 或非空 int 数组」）。编辑保存不报是因为走表单 `normalizeStatus` 归一为 `undefined`——仅 toggle 这条绕过归一化的路径踩雷。
2. **任意状态规则永不命中**（latent）：存量 `[]` 规则在真实抓包（`list_rules` 快照 → `RuleMatchConsumer`）与 `/capture_rule/test_match` 中均不命中——`[]` 被当作空枚举集而非「不约束」。

## 2. 方案选型

| 方案 | 做法 | 结论 |
|---|---|---|
| A | DAO 读边界 `[]`→`None`，传输面只留「缺省/非空 list」两态 | 否决：传输契约保留 `[]`/缺省双形态，且 `[]` 本就是存储层的合法「任意」形态，读出来再藏起来反而割裂 |
| B（采纳） | 收窄为 `List[int]`：**`[]` = 任意**唯一合法形态——写校验放行 `[]`、拒绝标量 int/其他形态；匹配器 `[]`/缺省均按任意；web 表单恒发数组 | 存储 `'[]'` ⇄ 传输 `[]` ⇄ 写入 `[]` 三处统一单形态，零迁移；收窄掉标量 int 消除「int 还是数组」的双态输入面 |

不取「标量 int 兼容保留」的原因：调用方仅前端表单一处，收窄后输入形态唯一；`int|[i]` 双态曾正是本 bug 的滋生面（validator 只认一种、读面产另一种）。

## 3. 变更内容

### 契约（`app_types/mitmproxy_types.py`）

- `RuleTrigger.response_status`：`Union[int, List[int]]` → `List[int]`，注释「缺省/空数组 = 任意响应」。

### 写校验（`lib/db/capture_db.py`）

- `_validate_response_status`：`None`（缺省）与 `[]`（任意）放行；非 list 拒写（标量 int/'2xx'/bool/str 一并挡住）；list 元素仍须 100–599 int 非 bool。
- `upsert_rule` 谓词落列：`status_list = trigger.get('response_status') or []`，删 int→`[i]` 归一死分支。

### 匹配（`lib/capture/rules.py`）

- `match_capture_rule`：`status_cond is not None` → `status_cond` truthy 判空（空 list 按任意，与 `method` 空列表=任意写法同构）。
- `_match_status` 收窄 list-only：`isinstance(cond, list) and status_code in cond`；非 list 形态维持「永不命中」防御语义。

### web 仓（`mock-api-server-web-v3`，同批）

- `RuleFormModal::normalizeStatus`：删「单值退化 int」分支，恒返回 `number[]`（空 tags→`[]`，合法任意形态）。
- `captureRule/index.vue`：`statusList`/`statusToTags` 去标量兼容分支；`types/qt/captureConfig.d.ts` `number | number[]` → `number[]`。

### 测试

- `tests/lib/db/test_capture_db.py`：`_rule()` 基准 `200`→`[200]`；`test_rule_status_normalizes_to_list` 改「标量拒写 + 数组往返」；`test_validate_rule_trigger` 坏例加标量 `200`；新增 `[]` 写入 + 整行回写幂等用例（锁死启停回写路径回归）。
- `tests/lib/capture/test_rules.py`：标量 `200` 用例改 `[200]`；`test_status_default_allows_any` 补 `[]`→任意；标量 dict 永不命中的防御用例。
- `tests/module/test_capture_consumers.py` / `tests/module/test_request_catch.py`：构造的 `'response_status': 200` → `[200]`。

## 4. 影响面

| 面 | 影响 |
|---|---|
| 存储 | 零迁移：库存本就是 `'[]'`/`'[...]'` JSON 数组（写入端一直归一为 list 落库），无标量存量行 |
| 行为修复 | 启停回写不再报错；存量「任意状态」规则启用后真正开始命中（此前静默失效，含试匹配与真实抓包） |
| 行为破坏 | 标量 int 写入由「归一 `[i]`」变拒写：桥 `response_status` 值域收窄属契约变更，**web 产物与 Qt 须同批发布**（本就随 Qt 打包）；旧 webview 缓存发标量会被拒 |
| 桥/信封 | 字段名与层级不变，仅值域收窄 |
| 消费方 | `RuleMatchConsumer`/`test_match`/app.py 快照共用 `list_rules()`，自动受益；`agent_dispatch` 不消费此字段；无 MCP 写入路径 |
| 风险 | 存量 `[]` 规则从「静默不命中」变「真命中」：若 `capture_watch`/`agent_dispatch` 已开，会感知事件/投递变多——修复性变更，CHANGELOG 注明 |

## 5. 验证

- `uv run pytest tests/lib/db/test_capture_db.py tests/lib/capture/test_rules.py tests/module/test_capture_consumers.py tests/module/test_request_catch.py`、`uv run ruff check .` 归零。
- web 仓 `npm run lint:changed` / `npm run format:changed`。
- 手测：「任意」规则启用无报错 → 试匹配命中 → 重启抓包真实触发；`[200]` 规则对 500 不命中。

## 6. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-28 | `a3d411d` | `fix(catch)`：`_validate_response_status`/`_match_status` 收窄 `List[int]`（空=任意）；`match_capture_rule` 空条件不约束；`upsert_rule` 删 int→[i] 归一；`mitmproxy_types` 契约同步；测试 4 文件对齐 + 新增 `[]` 回写幂等/标量拒写/标量不命中用例；CHANGELOG `Fixed` 补录 |

## 7. 方案修正

| 日期 | 修正 |
|---|---|
| - | - |
