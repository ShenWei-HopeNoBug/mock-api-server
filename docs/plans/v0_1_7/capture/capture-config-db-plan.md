# watch 规则/投递配置 DB 化（capture.db）方案

> 来源台账：[CAPTURE_WATCH_AGENT_DISPATCH_GAP_REVIEW](../../../reports/CAPTURE_WATCH_AGENT_DISPATCH_GAP_REVIEW.md)（A 批配置面 + B1 脱敏 + E1/E2 工程债）；上游讨论 [CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md) §6.5 schema 草案/§8.2 落地序
> 前置方案：[capture-watch-trigger-plan](capture-watch-trigger-plan.md)（`BUILTIN_WATCH_RULES` 内置常量，外置为后续迭代）、[capture-agent-sink-plan](capture-agent-sink-plan.md)（`BUILTIN_AGENT_SINKS` 硬编码降级，外置回补项）
> 选型变更：两前置案预留的「外置 JSON 工作文件」（`capture_rules.json`/`agent_sinks.json`）方向**作废**，改定每工作目录独立 SQLite `capture.db`——理由与决策过程见 §2
> 范围定位：台账 A 批（配置面）+ B1（投递脱敏）+ E1/E2（工程债顺手还）一批落地
> 范围收敛：MCP 工具、规则/sink 编辑 UI、`capture_event` 表、成本闸（min_interval/daily_cap）、outbox，均不在本次范围——DAO 基建就位后均为薄封装增量

## 1. 背景与目标

watch 管线与 agent 投递链路已端到端跑通，但规则与 sink 双双硬编码为代码常量：`BUILTIN_WATCH_RULES` 仅一条指向开发者自测端点的演示规则，`BUILTIN_AGENT_SINKS` 把 `session_id`/`workdir`/`devin_path` 三个本机私有值提交进了仓库，`AGENT_DISPATCH_ENABLED=True` 默认开偏离「投递是花钱动作，默认不进场」原则。功能对外实际不可用且不敢开。

本方案把三常量替换为**每工作目录独立的 `capture.db`**：规则、sink、事件类型词表入库，装配链路改「父进程单点读 + 快照下传」。同批顺带：B1 投递脱敏、E1 事件队列上限、E2 子进程零 DB、总闸默认关、本机隐私值出库。

非目标：MCP 工具注册、规则/sink 编辑 GUI、`capture_event` 持久化表、投递成本闸、webhook/outbox sink——均为后续批次的薄封装。

## 2. 选型讨论记录（JSON 工作文件 vs SQLite）

两前置案预留的外置方向均为 JSON 工作文件（`WORK_FILE_DICT`+`ConfigFileManager` 同款）。本次改定 DB，决策过程：

| 议题 | 结论 | 理由 |
|---|---|---|
| 介质 | SQLite `capture.db` | 写入面终态是程序（MCP 规则工具/编辑 UI）而非人手编辑；系统为三进程拓扑（Qt 主进程 / mitmproxy 子进程 / MCP 子进程），JSON 跨进程写是第一例竞态无人管，SQLite WAL+`busy_timeout` 天生适配且 `BaseSQLiteDB`/`MockDBCache` 先例现成；若先 JSON 后 DB 还须写一次性迁移器 |
| 库归属 | 独立 `work_dir/data/capture.db`，不塞 mock.db | mock.db 是录制数据域，清数据/换目录不该带走配置；per-workdir 与现有工作文件语义一致 |
| 子进程取配置 | **父进程开抓包单点读 → `share_dict['capture_rules']` 快照下传** | `share_dict` 随 `Process` 参数 pickle 进子进程——双端一致从「同刻读同一源」升级为「天然同一快照」（台账 A3 顺带解决），子进程零存储接触（E2 本意成立）；此机制与存储介质正交，定先于选型 |
| 范式化粒度 | 实体/关系/标量 → 列与子表；参数列表 → JSON 数组列；枚举词表 → 注册表 | 整棵子树塞 `trigger_json`/`dispatch_json` blob 使 schema 不自描述、字段演进对 `user_version` 不可见；但 `rule_trigger_method` 这类参数列表拆子表亦过度——判据统一为「实体内多值参数用 JSON 数组列，实体间引用用关联表」 |
| sink 标识命名 | `code`（非 `name`） | `name` 语义是展示标签（capture_rule.name 同款用法），标识符应名标识符；与仓内 `BIZ_CODE` 词汇一致 |
| event.type | 词表化 `capture_event_type`，**严格注册模式** | type 是订阅键却无证枚举，规则可乱填；词表 = 写入面 FK 约束 + 将来 UI 下拉数据源 + agent 订阅发现面 |
| `rule_sink` 无 `ord` | 集合语义，`ORDER BY sink_code` 读 | sinks 无顺序语义（扇出非 fallback 链），ord 维护的是幻觉；需要时 `ALTER TABLE` 一条迁移回来 |
| 键形态 | 自然键（rule.id / sink.code / 词表 code）+ 复合 PK 关联表 | name/code 本就是实体标识（`dispatch.sinks=[code]` 是传输契约）；关联表标准形态即复合 PK，代理 id 无引用方；改名走 `ON UPDATE CASCADE` |

## 3. 核心决策

| 决策 | 结论 | 理由 |
|---|---|---|
| 表结构 | 五表范式化（§4） | 契约显式、演进走 `vN.sql` 显式迁移、`rule↔sink` 硬 FK 引用完整性（写时拒绝 > 运行期 warn-skip） |
| `response_status` | `'Nxx'` 通配形态下线，收窄 `int\|List[int]`（set 语义，命中其一即触发） | 库存 JSON int 数组列；'Nxx' 无人使用（演示规则亦精确 200），为死形态留判别列不值 |
| 总闸 | `mitmproxy_config.json.agent_dispatch`，严格 bool、缺失/非法回落 **false** + warn | 与 `capture_watch` 同级会话开关、弹窗编辑位现成；sink.enabled 默认开、总闸默认关（总闸=知情门） |
| 事件类型 | 必须先注册后引用（`event_type` NOT NULL+FK）；词表 description=类型规范释义，规则级 `event_description`=语境化提示（进 payload，空回落词表释义） | 严格模式才有词表意义（typo 不进词表），尤在 MCP 自助注册开放前 |
| 快照语义 | 运行中改库不影响进行中会话，重启抓包生效 | 与 mock 数据 CRUD `requires_restart` 先例同构 |
| 传输契约 | `CaptureRule`/`DevinCliSinkConfig` TypedDict 不变（DB↔dict 转换收在 DAO 层） | 存储契约与传输契约解耦，子进程/装配侧零感知 |
| 种子数据 | 不预置任何种子（演示规则/私有 sink 值彻底出库） | 隐私值入库红线；开发者本机配置在新库重建一次 |
| FK 生效 | `CaptureDB` 初始化 `PRAGMA foreign_keys=ON` | SQLite 默认 OFF；**只加子类不进基类**——避免 MockDB 存量声明 FK 突启动 enforcement |

## 4. 存储设计

### 4.1 库文件与常量

`config/work_file.py`：`CAPTURE_DB_FILE_NAME='capture.db'` + `CAPTURE_DB_PATH=f'{DATA_DIR}/capture.db'`（`DB_FILE_NAME`/`DB_DATA_PATH` 同款；**不进** `WORK_FILE_DICT`——DB 由 `CaptureDB` 首连自建，不靠 JSON 播种；`DATA_DIR` 目录由 `create_work_files` 既有逻辑保证存在）。

`CaptureDB(BaseSQLiteDB)`：`_schema_version=1`、`_schema_package='schema.capture'`，白吃 WAL/`busy_timeout=5000`/`user_version` 迁移/checkpoint/线程锁 + `PRAGMA foreign_keys=ON`。

### 4.2 `schema/capture/v1.sql`（五表）

```sql
-- 事件类型词表：注册先行（将来 UI 下拉数据源 / agent 订阅发现面）
CREATE TABLE IF NOT EXISTS capture_event_type (
  code        TEXT PRIMARY KEY,                   -- 'order.paid' 订阅/分发键
  name        TEXT NOT NULL DEFAULT '',           -- 展示名
  description TEXT NOT NULL DEFAULT '',           -- 类型规范释义（文档位）
  enabled     INTEGER NOT NULL DEFAULT 1,         -- 预留：停用某类事件的语义位
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS capture_rule (
  id                        TEXT PRIMARY KEY,     -- 规则稳定身份（dedupe/cooldown 成分；改名不动）
  name                      TEXT NOT NULL DEFAULT '',  -- 展示名
  enabled                   INTEGER NOT NULL DEFAULT 1,
  -- trigger_*：触发谓词参数组
  trigger_source            TEXT NOT NULL DEFAULT 'capture',
  trigger_url_pattern       TEXT NOT NULL DEFAULT '',   -- 必填谓词
  trigger_method            TEXT NOT NULL DEFAULT '[]', -- JSON str 数组，空=任意方法
  trigger_response_status   TEXT NOT NULL DEFAULT '[]', -- JSON int 数组，空=任意状态，命中其一即触发
  -- event_*：事件语义封装
  event_type                TEXT NOT NULL REFERENCES capture_event_type(code) ON UPDATE CASCADE,
                                                    -- 删除 RESTRICT：被引用类型删不掉
  event_description         TEXT NOT NULL DEFAULT '',   -- 规则级提示；空→回落词表 description
  -- dispatch_*：投递策略标量
  dispatch_cooldown_seconds REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- rule ↔ sink 绑定：实体引用唯一保留的关联表（复合 PK 即集合语义，无 ord）
CREATE TABLE IF NOT EXISTS rule_sink (
  rule_id   TEXT NOT NULL REFERENCES capture_rule(id) ON DELETE CASCADE ON UPDATE CASCADE,
  sink_code TEXT NOT NULL REFERENCES agent_sink(code) ON DELETE CASCADE ON UPDATE CASCADE,
  PRIMARY KEY(rule_id, sink_code)
);

CREATE TABLE IF NOT EXISTS agent_sink (
  code       TEXT PRIMARY KEY,                 -- 稳定标识：绑定/MCP/用户引用句柄
  type       TEXT NOT NULL,                    -- 'devin_cli'，将来 webhook/toast 等
  enabled    INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- sink 类型参数表（类表继承：父表判别列 type + 各类型各表，按 code 1:1 join）
CREATE TABLE IF NOT EXISTS agent_sink_devin_cli (
  code          TEXT PRIMARY KEY REFERENCES agent_sink(code) ON DELETE CASCADE ON UPDATE CASCADE,
  session_id    TEXT NOT NULL DEFAULT '',      -- 目标 Devin 本地会话 id（Desktop 亲生）
  workdir       TEXT NOT NULL DEFAULT '',      -- spawn cwd = 会话工作目录 = agent 作业目录
  devin_path    TEXT NOT NULL DEFAULT '',      -- 空 = 自动探测（PATH → 常见安装位）
  retry_seconds REAL NOT NULL DEFAULT 120,
  queue_cap     INTEGER NOT NULL DEFAULT 50
);
```

**级联语义**：删规则/删 sink → `rule_sink` 关联行随删（规则保留侧 sinks 空=合法不投递态）；删事件类型 → RESTRICT（被引用即拒删，先解引用）；改 rule.id / sink.code / type.code → 引用级联（`ON UPDATE CASCADE`）。

### 4.3 行 ↔ `CaptureRule` dict 映射（DAO 内收敛）

```python
# 读（行 → dict；DAO 多表组装，调用方拿到的仍是 CaptureRule TypedDict）
trigger  = {source, url_pattern,
            method: json.loads(trigger_method),            # 空数组=任意
            response_status: json.loads(trigger_response_status)}
event    = {type: event_type,
            description: event_description or 词表 description}   # 空描述回落类型释义
dispatch = {cooldown_seconds: dispatch_cooldown_seconds,
            sinks: rule_sink WHERE rule_id ORDER BY sink_code 的 code 列表}  # 集合语义按名排序

# 写（dict → 行；事务包住多表写）
method/status 非 list 输入归一（int → [i]）→ json.dumps 存列；
sinks → rule_sink 整组重建（DELETE WHERE rule_id + 逐条 INSERT）；
event_type / sinks code 名单先查存在性翻友好错（「绑定的 sink X 不存在」「事件类型 Y 未注册」），FK 兜底；
重复绑定由 (rule_id, sink_code) PK 天然拒掉。
```

将来扩展位：`trigger_source` 非 capture 源 → 照 sink 同款「父表判别列 + 每源参数表」；`response_json_assert` DSL 若保持点路径平铺子句 → `rule_assert` 子表，长成逻辑树才回 JSON；新 sink 类型 → 各加类型参数表。

## 5. schema 包按库分目录（前置重构）

```
schema/{__init__.py}
schema/mock/{__init__.py, v1.sql…v7.sql}   # git mv 平移（mock.db 历史版本）
schema/capture/{__init__.py, v1.sql}       # 本方案
```

- `lib/db/mock_db.py`：`_schema_package = 'schema.mock'`；`lib/db/base.py` 基类默认值去掉、子类必覆盖；
- `tests/lib/db/test_api_data.py` 两处 `read_text('schema', 'vN.sql')` → `read_text('schema.mock', 'vN.sql')`；
- `build.py:105` `--add-data "schema;schema/"` 整目录递归拷贝不动，打包验证项确认 `schema/mock|capture` 进产物；
- 纯重构零行为变化，独立 commit 可验。

## 6. DAO 与校验层（CRUD 基建）

`lib/db/capture_db.py`（新增）+ `lib/db/cache.py` `CaptureDBCache`（照 `MockDBCache` 同款，MCP 进程将来直接用）+ `lib/db/__init__.py` 导出。

**DAO 方法**（返回契约对齐现有 `OperationResult` dict 模式，将来 MCP 工具=薄封装）：

- 词表：`list_event_types` / `get_event_type` / `upsert_event_type` / `delete_event_type`（RESTRICT 违例翻「被 N 条规则引用，先解引用」）；
- 规则：`list_rules(enabled_only=False)` / `get_rule` / `upsert_rule` / `delete_rule`；
- sink：`list_sinks(enabled_only=False)` / `get_sink` / `upsert_sink` / `delete_sink` / `rename`（改 code 单事务 UPDATE 走级联）。

**校验前置到写入边界**（拒写即错 > 读时跳过）：

- `validate_capture_rule`（`lib/capture/rules.py`）：id 非空；enabled 严格 bool；`trigger.url_pattern` 必填且正则可编译；method `List[str]`；`response_status` `int|List[int]`（int 归一 `'Nxx'` 拒写报「请列具体状态码」）；`event.type` 非空；`dispatch.cooldown_seconds` 非负数值；`dispatch.sinks` `List[str]`；
- `validate_event_type`：code 非空 + 格式校验（点分枚举形态，如 `^[a-zA-Z][\w.]*$`）；
- `validate_agent_sink`（`lib/agent_dispatch/config.py`）：code 非空；type 枚举 `{'devin_cli'}`；`session_id` 非空；`retry_seconds>0`、`queue_cap>0`；`workdir` **存在性不在写时校验**（机器相关，保持装配期 warn 语义）；
- 读侧防御：`json.loads` 坏行 warn-skip（防手改 DB/降级运行）。

## 7. 装配链路

### 7.1 总闸与开关

`mitmproxy_config.json` + `agent_dispatch` 键（`WORK_FILE_DICT` default 补 `false`）：`lib/capture/rules.py` 新增 `is_agent_dispatch_enabled(work_dir)`——照抄 `is_capture_watch_enabled` 严格 bool 校验 + 非法值 warn 回落 False。

语义：闸只门控 dispatcher 装配；`capture_watch` 仍独立控制事件管线（事件照常产生/计数/进缓冲，不投递）。

### 7.2 快照链路（A3 解决形态）

```
app.py _start_catch_server（capture_watch 开时）
  → CaptureDB(work_dir).list_rules(enabled_only=True) + list_sinks()（try/finally close）
  ├→ create_agent_dispatcher(rules, sinks, is_agent_dispatch_enabled(work_dir))   # 主进程投递
  └→ mitmproxy_config['capture_rules'] = rules                                    # share_dict pickle 下传
       → RequestRecorder(capture_rules=...) → RuleMatchConsumer(rules=快照)       # 子进程零存储接触
```

### 7.3 改动点

- `module/asyncio_mitmproxy_server.py`：`RequestRecorder(...)` 透传 `capture_rules=mitmproxy_config.get('capture_rules')`；
- `module/request_catch.py`：`__init__` +`capture_rules` 参数喂 `RuleMatchConsumer`；**E2**：`self.mock_db` 改 Optional、`capture_record` 开才建、`done()` close 加守卫；`create_work_files` 保留无条件（管 JSON/目录非 DB，`load_mitmproxy_config` 依赖其播种）；
- `qt_win/app.py`：`Queue(maxsize=WATCH_EVENT_QUEUE_CAP=1000)`（E1，激活 `queue.Full` 满丢保险丝）；装配按 §7.2；
- `qt_ui/mitmproxy_config_win/win_ui.ui` +`agentDispatchCheckBox` → `pyside6-uic` 重新生成 `win_ui.py`（红线流程）；`qt_win/mitmproxy_config_dialog.py` 照 `captureWatchCheckBox` 模式 load/save 各补两行；
- `lib/agent_dispatch/config.py`：删 `BUILTIN_AGENT_SINKS`/`AGENT_DISPATCH_ENABLED`，`create_agent_dispatcher(rules, sinks, enabled)` 改签（逻辑不变源换参数）；`DevinCliSink` 构造参数 `name`→`code` 纯命名对齐；
- `lib/capture/rules.py`：删 `BUILTIN_WATCH_RULES`；`RuleTrigger.response_status` 收窄 `int|List[int]`、`_match_status` 删 str 分支；
- `app_types/mitmproxy_types.py`：`MitmproxyRunConfig`+`capture_rules`；`RuleDispatch.sinks` docstring 改「投递目标 code 列表（`agent_sink.code`）」；`agent_dispatch_types.py` 来源注记同步。

## 8. B1 投递脱敏

落点 `lib/capture/rule_match.py::_build_payload`（进 queue 前源头脱敏——将来 `capture_event` 落库/webhook sink 复用同一份干净载荷）：

- `params`/`resp_excerpt` 进 payload 前过 `mask_sensitive()`：JSON 形态解析 → 递归 dict/list 键名黑名单（`password|passwd|pwd|token|access_token|refresh_token|secret|cookie|authorization|session`，大小写不敏感，值→`***`）→ 序列化 → 截 `PAYLOAD_TRUNC_LIMIT`；非 JSON 按 `k=v&…` 形态对黑名单键正则掩码；
- 掩码保留键结构（键在值脱），agent 仍知字段存在；dedupe_key 计算在脱敏前（掩码不干扰命中指纹）。

## 9. 并发与时序

- 三进程拓扑：Qt 主进程（GUI+装配读）/ mitmproxy 子进程（快照消费，零存储）/ MCP 子进程（将来写面，`CaptureDBCache` 按 work_dir 取实例）；
- 跨进程写：WAL + `busy_timeout` 现成，低频配置写无争用面；
- 会话级快照：配置改动重启抓包生效（`requires_restart` 同款语义，后续文档面说明）；
- work_dir 运行期切换：MCP 进程 work_dir 固定（切换已锁先例）；Qt 侧抓包启动时即用即建即关，无缓存一致性面。

## 10. 测试计划

| 文件 | 用例 |
|---|---|
| `tests/lib/db/test_capture_db.py`（新） | 五表 CRUD 全路径；多表事务原子性；词表严格模式（未注册 type 拒写/被引用 RESTRICT 拒删）；FK 级联（删规则/sink 关联随删、改 id/code 引用级联）；重复绑定 PK 拒；enabled 过滤；行↔dict 往返（含描述回落）；首建 `user_version=1`；坏 JSON 行 warn-skip |
| `tests/lib/capture/test_rules.py`（改） | `BUILTIN_WATCH_RULES` 用例删；`validate_capture_rule` 矩阵（必填/类型/正则/status 归一/'Nxx' 拒）；`is_agent_dispatch_enabled` 三组回落 |
| `tests/lib/agent_dispatch/test_config.py`（改） | `create_agent_dispatcher(rules, sinks, enabled)` 新签名：gate 关→None、sinks dict 引用解析沿用 |
| `tests/module/test_request_catch.py`（改） | `capture_rules` 入参路径；watch-only 下 `mock_db is None`（E2）；四态装配保持 |
| B1 脱敏（`test_rule_match.py` 增） | JSON/form 双形态、嵌套 token、大小写键名、掩码后截断、dedupe_key 不受掩码影响 |
| `tests/lib/db/test_api_data.py` | `read_text` 两处改 `'schema.mock'` |

回归：`uv run pytest` + `uv run ruff check .` + 弹窗开关手测 + `build.py` 打包产物查 `schema/capture/v1.sql` 存在。

## 11. 影响面清单

| 文件 | 改动 | 性质 |
|---|---|---|
| `schema/mock/{__init__.py, v1-v7.sql}` | 平移 | 重构 |
| `schema/capture/{__init__.py, v1.sql}` | 新增五表 | 增量 |
| `lib/db/{base,mock_db,cache,__init__}.py` | schema_package 子类化 + CaptureDBCache + 导出 | 增量 |
| `lib/db/capture_db.py` | 新增 DAO ~300 行 | 纯增量 |
| `config/work_file.py` | `CAPTURE_DB_*` 常量 + `agent_dispatch` 默认值 | 增量 |
| `lib/capture/rules.py` | 删 BUILTIN + 闸读取 + 校验函数 + status 收窄 | 改造 |
| `lib/capture/rule_match.py` | B1 掩码 | 增量 |
| `lib/agent_dispatch/config.py` | 删常量 + 改签 + code 重命名 | 改造 |
| `app_types/{mitmproxy,agent_dispatch}_types.py` | `capture_rules` 字段 + 类型收窄 + docstring | 小改 |
| `module/{asyncio_mitmproxy_server,request_catch}.py` | 透传 + 快照消费 + mock_db 惰性化 | 改造 |
| `qt_win/app.py` | 装配读库 + 快照下传 + Queue 上限 | ~40 行 |
| `qt_ui/mitmproxy_config_win/win_ui.{ui,py}` + `qt_win/mitmproxy_config_dialog.py` | +复选框，重生成 | 小改 |
| `tests/` | 新文件 + 既有用例适配 | 测试面 |

**删除**：`BUILTIN_WATCH_RULES`、`BUILTIN_AGENT_SINKS`、`AGENT_DISPATCH_ENABLED` 及全部引用。

**配置兼容**：存量 `mitmproxy_config.json` 无 `agent_dispatch` 键 → 回落 False（安全向默认）；无用户数据迁移负担（BUILTIN 从未是用户数据）；开发者本机规则/sink/词表需在新库重建一次。

**行为变化**：watch 开后规则读库（空库=无规则无事件）；投递三条件 `capture_watch` 开 + `agent_dispatch` 开 + 规则绑定可用 sink；`'Nxx'` 形态不再支持；事件类型必须先注册。

**跨仓/协议**：无（web-v3 不动；快照走 share_dict 进程内传递，不进 Qt Bridge 信封）。

## 12. 风险与开放项

| 风险/开放项 | 对策/说明 |
|---|---|
| `share_dict` 塞 `List[CaptureRule]` | 纯 dict/str/int 可 pickle，无风险 |
| `foreign_keys` 开错库 | 仅 `CaptureDB` 启用；MockDB 存量声明 FK 不受影 |
| 多表写一致性 | DAO 事务包住；FK 违例捕获翻 `OperationResult` 友好错 |
| 词表严格模式摩擦 | 写规则须先登记 type——本批写面仅开发者，摩擦可接受；将来 MCP/UI 暴露 `upsert_event_type` 配套 |
| 开发者本机配置重建 | 私有 sink 值出库后，自测环境需在新库手工重建词表/sink/规则一次 |
| 回滚粒度 | 三 commit 独立 revert；commit 3 回滚即回硬编码态 |
| `devin.exe` 探测依赖本机安装位 | 台账打包兼容项，本批不处理 |

## 13. 冒烟矩阵（验收）

| 场景 | 预期 |
|---|---|
| 默认态（watch 关） | 零进场：`capture.db` 可不建库、无读取 |
| watch 开 + 空库 | 无规则无事件，徽章「监控中」，无投递 |
| 库中启用规则 + `agent_dispatch=false` | 事件产生/计数/缓冲，dispatcher 不建不投递 |
| 三条件齐 | 命中→事件→devin 投递（同现状链路） |
| 改库中规则 | 进行中会话不变，重启抓包生效 |
| 引用未注册 type/不存在 sink | upsert 拒写返回错误，不进库 |
| `mitmproxy_config.json` `agent_dispatch` 非法值 | warn + 回落 False |
| 子进程 | 无 `capture.db` 文件句柄（watch-only 全程零 DB） |

## 14. 实施步骤

1. `refactor(db)`：schema 包按库分目录（§5），单 commit，零行为变化；
2. `feat(db)`：`CAPTURE_DB_*` 常量 + `schema/capture/v1.sql` + `CaptureDB` DAO + `CaptureDBCache` + 校验函数 + `test_capture_db.py`；
3. `feat(catch)`：装配链路切库 + `agent_dispatch` 总闸 + 弹窗复选框 + B1 脱敏 + E1/E2 + BUILTIN_* 清理；
4. `docs`：本方案实施记录回填 + 两前置案方案修正引用 + CHANGELOG。

## 15. 实施记录

> 增量追加，不改正文。

### 2026-12-27 实施落地（commit 1~3）

- commit 1 `refactor(db)`：`schema/` 按库分目录——`v1~v7.sql` 移入 `schema/mock/`，`base.py` `_schema_package` 改类级默认 `'schema'`、`mock_db.py` 覆为 `'schema.mock'`；`test_api_data.py` 两处 `read_text` 同步；`build.py --add-data "schema;schema/"` 为整目录递归，无需改动。
- commit 2 `feat(db)`：`CAPTURE_DB_FILE_NAME/CAPTURE_DB_PATH` 入 `config/work_file.py`；`schema/capture/v1.sql` 五表落稿（`capture_event_type` 词表 + `capture_rule` + `rule_sink` 复合 PK 无 ord + `agent_sink` + `agent_sink_devin_cli`，`event_type` FK 引用词表、`ON UPDATE CASCADE` 改名级联、删词表 RESTRICT）；`CaptureDB`（`_schema_version=1`，`PRAGMA foreign_keys=ON` 仅本类开启）+ `CaptureDBCache`；校验收敛为 DAO 层内 `_validate_*_dict`（见 §16-1）；`tests/lib/db/test_capture_db.py` 59 用例。
- commit 3 `feat(catch)`：`BUILTIN_WATCH_RULES`/`BUILTIN_AGENT_SINKS`/`AGENT_DISPATCH_ENABLED` 全删；`create_agent_dispatcher(rules, sinks, enabled)` 三参改签、停用 sink 装配期跳过、`DevinCliSink` 参数 `name→code`（局部退出码变量顺改 `exit_code` 消歧）；`is_agent_dispatch_enabled` 严格 bool 读取（缺省/非法回落 False）；`MitmproxyRunConfig.capture_rules` 快照字段（watch 类型块上移以满足定义序）；`RequestRecorder.capture_rules` 入参喂 `RuleMatchConsumer`，`mock_db` 改 Optional 仅 `capture_record` 开时懒建（E2）；`app.py` `_load_capture_snapshot()` 读库快照 + `Queue(maxsize=WATCH_EVENT_QUEUE_CAP=1000)`（E1）；`agentDispatchCheckBox` 经 `.ui`→`pyside6-uic` 重生成，监控关闭时置灰；B1 `mask_sensitive` 脱敏接入 `params_trunc`/`resp_excerpt`；`'Nxx'`/数字字符串形态随 `_match_status` str 分支下线（回归用例改断言 str 输入永不命中）。
- 回归：`pytest` 504 通过 1 skip；`ruff check .` 归零；`win_ui.py` 重生成 diff 仅新增控件。

## 16. 方案修正

> 增量追加，不改正文。

### 16-1 校验函数落点：DAO 层内而非 `lib/capture/rules.py`

正文 §6 commit2 把 `validate_capture_rule`/`validate_agent_sink` 写在 `lib/capture/rules.py` 侧。实施时收敛进 `lib/db/capture_db.py`（`_validate_rule_dict`/`_validate_sink_dict`/`_validate_event_type_dict` 私有函数）：`lib.db` 不反向依赖 `lib.capture`/`lib.agent_dispatch` 域，校验与 DAO 同层就近维护。对外语义不变（拒写即错）。

### 16-2 B1 form 兜底正则扩展

正文 §8 兜底按 `k=v&…` 形态掩码。实施扩展为兼容 `k=v` 与 `"k":v` 两种形态、键名容忍引号/点/连字符：非良构 JSON（如半截 JSON 文本）中的 `"token": "abc"` 碎片也能掩到，纯 JSON 仍走解析路径不受影响。

### 16-3 `capture_rule` 标识符字段名：`id` → `code`

正文 schema 以 `id` 命名规则主键。实施期（GUI 面板落地后）发现 `id` 与仓内 mock.db「服务端 `generate_uuid` 生成的无意义主键」惯例语义冲突——`id` 命名引导「数据库自己发」的错误预期，而该字段实为手填语义标识（`CODE_PATTERN`）。更名为 `code`（`rule_sink.rule_id`→`rule_code`、`CaptureEventPayload.rule_id`→`rule_code`），与 `capture_event_type.code`/`agent_sink.code` 同口径。直接改 `v1.sql`（v0.1.7 未发布窗口，dev 机 `data/capture.db` 删重建，无迁移包袱）。详见 [capture-rule-code-rename-plan](capture-rule-code-rename-plan.md)。

### 16-4 `upsert_rule` 的 `enabled` 缺省语义：传了采用 / INSERT 默认 false / UPDATE 保留

正文 upsert 为整行覆盖（`enabled=excluded.enabled`，缺省按 True 落）。实施期表单不再携带 `enabled`（出表单走表格启停），语义修正为「缺省=不更新」：`VALUES COALESCE(?,0)`（INSERT 没传→默认停用，对齐 `CopyFromBaseDialog` 默认禁用惯例）+ `UPDATE SET enabled=COALESCE(?, capture_rule.enabled)`（判 bind 参数非 excluded——VALUES 侧 COALESCE 后 excluded 恒有值）。仅 `enabled` 享 PATCH 语义（表单不管、行操作管）；其余字段维持整行覆盖，清空靠显式空值而非缺省。绑定 `rule_sink` 逻辑不变。详见 web 仓 [rule-form-baseform-changes](../../../../mock-api-server-web-v3/docs/plans/v0_1_7/capture/rule-form-baseform-changes.md)。

### 16-5 `upsert_sink`/`upsert_event_type` 的 `enabled` 缺省语义对齐 + 桥透传修正

16-4 同款修正推广至另两实体：`upsert_sink`/`upsert_event_type` 原为 `get('enabled', True)` 兜底（缺省按启用落，UPDATE 不带会静默重启用停用行），改 `VALUES COALESCE(?,0)` + `UPDATE SET enabled=COALESCE(?, agent_sink.enabled)`/`COALESCE(?, capture_event_type.enabled)`；桥 `_handle_event_type_upsert` 的 `params.get('enabled', True)` 同步改透传（否则缺省语义到不了 DAO）。web 侧 sink 表单 enabled 出表单改操作列启停（新建 sink 默认停用）；词表 GUI 本即显式传值不受影响。`agent_sink_devin_cli` 子表写入逻辑不变。详见 web 仓 [type-sink-baseform-changes](../../../../mock-api-server-web-v3/docs/plans/v0_1_7/capture/type-sink-baseform-changes.md)。
