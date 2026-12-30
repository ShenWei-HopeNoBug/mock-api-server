# devin_acp sink 接入方案（BaseAgentSink 提炼 + pinned 专用会话）

> 来源讨论：2026-12-29 会话（命名 `devin_acp` / `pinned` 模式 / `BaseAgentSink` 提炼 / 后端先行 DB 直插 UI 后置 四项决策锁定）
> 前置方案：[capture-agent-acp-explore-plan](capture-agent-acp-explore-plan.md)（AC spike 已完成，机制结论见 [explore/devin/FINDINGS.md](../../../../explore/devin/FINDINGS.md)）、[capture-agent-dispatch-env-plan](capture-agent-dispatch-env-plan.md)（env 域已落地：`get_agent_dispatch_env` + `resolve_devin_path` + `DEVIN_SINK_TYPES` 预留位全部现成）
> 性质：**纯增量**（新表 `IF NOT EXISTS` 零迁移；`devin_cli` 语义保留不换代）
> 桥契约红线：`AgentSinkRow`/`SinkConfig` 加 `prompt_timeout` 键，Qt 仓与 web-v3 仓**同批发布**

## 1. 背景与定位

`devin_cli`（`devin -r -p` 瞬时注入）之外新增第二执行体：**常驻 `devin acp` 进程 + pinned 专用会话**，作 watch 事件可靠投递主路。

机制事实已探明（FINDINGS.md，基线 `devin 3000.17.27`）：

- `-32015` = 会话被占（锁协议共享 ACP/daemon/Desktop/`-r` 一视同仁）
- `-32016` = 本进程未加载（respawn 后 loaded-set 清空必现，须 `session/load` 补偿）
- `-32000` = 管道死秒级上报；持锁随进程死 ≤10s 释放（崩溃恢复零成本）
- `session/delete`/`session/cancel` 原生可用；v2 协商回落 v1（v1-only）
- 全局 `mcp_config.json` 自动连接——被唤醒 agent 免配置自带 mock 工具面
- 零 `session/request_permission` 请求实测（自动批准策略仍作兜底注册）

语义定位：**push 专用会话**（acp 常驻持有 loaded-set，免疫 Desktop 抢锁）。`devin_cli` 保留为借用户会话的叙事模式（更薄/瞬时持有不霸占用户资产），三路并存非换代。

## 2. 目标形态

```
agent_sink(code, type='devin_acp', enabled)
  └─ agent_sink_devin_acp (1:1 类表继承，code PK + FK CASCADE)
       session_id(空=自建) / workdir / retry_seconds=60 / queue_cap=50 / prompt_timeout=300

DevinAcpSink(BaseAgentSink)                 DevinCliSink(BaseAgentSink)
  └─ 常驻 AcpProcess                         └─ per-事件 spawn devin -r -p
       spawn `devin acp` + initialize
       └─ pinned session_id（new 或 load 后常驻本进程 loaded-set）
```

字段取舍：**不收 `session_mode` 列**（pinned 唯一模式，fresh 立项时再加列，YAGNI）；`session_id` 对 acp **可空**（devin_cli 必填，校验按类型分支）；`retry_seconds` 默认 60（锁窗窄节拍积极，Desktop 抢锁驻留期 ~10min）；`prompt_timeout` 替代 CLI 的 600s 硬杀（超时走 `session/cancel` 优雅取消）。

## 3. 改动清单（按实施顺序）

### Step 1：`BaseAgentSink` 提炼

| 文件 | 改动 |
|---|---|
| `lib/agent_dispatch/base_sink.py`（新） | queue/put/dropped_count/_drain_queue/start/stop/pending_count/`_run` 主循环/pending 聚合渲染全上提；`LockedError`/`DeliveryError` 两异常定义于此 |
| `lib/agent_dispatch/devin_cli.py` | 改造为 `BaseAgentSink` 子类：`_spawn` → `_deliver`（`_is_locked` 命中抛 `LockedError`，rc≠0/timeout 抛 `DeliveryError`）；行为零变化旧测试兜底；常数 `SPAWN_TIMEOUT_SECONDS`/`MAX_ERROR_RETRIES`/`LOCKED_MARKERS`/`SpawnRunner`/`_default_runner` 原位保留 |
| `lib/agent_dispatch/dispatcher.py` | `Dict[str, DevinCliSink]` → `Dict[str, BaseAgentSink]` |
| `lib/agent_dispatch/__init__.py` | 导出 `BaseAgentSink`/`LockedError`/`DeliveryError` |

基类模板契约：

```python
def _deliver(self, message: str) -> Optional[str]:
    """投递原语（子类实现）：成功返回详情串（日志尾缀，可 None）；
    锁占抛 LockedError（驻留 retry_seconds 节奏重试）；其余失败抛 DeliveryError（strike 计数）"""
def _describe_target(self) -> str: ...   # 成功日志的目标标签（devin_cli/acp 均回 session_id）
def _teardown(self) -> None: ...          # stop() 收尾钩，默认空实现（acp 关进程放锁）
```

`_run` 分流语义沿用现状：`LockedError` → 驻留退避（无硬超时）→ 恢复后聚合 digest；`DeliveryError` → strike ≥ `MAX_ERROR_RETRIES` 丢弃计 dropped。`stop()` = 置位 → join(3s) → 残余计数 → `_teardown()`。

### Step 2：ACP 客户端入库（promote）

| 文件 | 改动 |
|---|---|
| `lib/agent_dispatch/acp_client.py`（新） | promote `explore/devin/acp_client.py` 全件：`AcpProcess`/`AcpError`/`auto_approve_permission`/`make_fs_read/write_handler`（jail 到 workdir）；`stderr_lines` 保留（死进程日志用）；`transcript_path` 参数保留但装配不启用 |
| 同文件追加 | `initialize(acp, client_name='mock-api-server')`——`protocolVersion:1`，`clientCapabilities={fs:{readTextFile,writeTextFile}, terminal:false}`（fs 声明即 jail 应答；terminal 不声明防反向请求）；`PromptCollector`（`session/update` → text 增量拼接/tool_call/update_kinds 计数，`probe_common.py` 提炼入库） |
| `explore/devin/*.py` | import 改指 lib 路径（`from lib.agent_dispatch.acp_client import ...`），探针保持可跑 |

### Step 3：schema + DAO + 类型

```sql
CREATE TABLE IF NOT EXISTS agent_sink_devin_acp (
  code           TEXT PRIMARY KEY REFERENCES agent_sink(code) ON DELETE CASCADE ON UPDATE CASCADE,
  session_id     TEXT NOT NULL DEFAULT '',   -- 空=首事件自建专用会话；非空=领养既有
  workdir        TEXT NOT NULL DEFAULT '',   -- session/new·load 的 cwd = agent 作业目录
  retry_seconds  REAL NOT NULL DEFAULT 60,   -- -32015 驻留退避（节奏比 CLI 积极）
  queue_cap      INTEGER NOT NULL DEFAULT 50,
  prompt_timeout REAL NOT NULL DEFAULT 300   -- 单回合超时 → session/cancel
);
```

| 文件 | 改动 |
|---|---|
| `schema/capture/v1.sql` | 加上表（就地，未发布窗口） |
| `lib/db/capture_db.py` | `SUPPORTED_SINK_TYPES = {'devin_cli','devin_acp'}`；`validate_agent_sink` 加 acp 分支（workdir 必填、`session_id` **可空**、retry/queue_cap/`prompt_timeout` 正数）；SELECT×3 双 LEFT JOIN（`agent_sink_devin_cli d` + `agent_sink_devin_acp a` 互斥命中），共享列 `COALESCE(d.x, a.x)`，acp 行多带 `a.prompt_timeout`；`_sink_row` 按 type 分支；`upsert_sink` 加 acp 子表写（`INSERT ... ON CONFLICT` 同构）；**新 `update_sink_session_id(code, session_id)`** 单列 UPDATE `agent_sink_devin_acp`（回写钩，rowcount=0 → `BIZ_DATA_NOT_FOUND`） |
| `app_types/agent_dispatch_types.py` | `DevinAcpSinkConfig(TypedDict, total=False)`（+`prompt_timeout`）+ `AgentSinkConfig = Union[...]`；`list_sinks`/`_sink_row`/`upsert_sink`/`config.py`/`app.py` 的 `DevinCliSinkConfig` 注解放宽为 `AgentSinkConfig` |

delete/rename 靠既有 FK CASCADE 免费（子表行随父表走）。

### Step 4：`DevinAcpSink`

```python
DevinAcpSink(
    code, session_id='', workdir, devin_path,
    retry_seconds=60.0, queue_cap=50, prompt_timeout=300.0,
    acp_factory=None,            # 测试注入假 ACP（生产默认 _default_acp_factory）
    on_session_created=None)     # session_id 回写钩 Callable[[code, sid], OperationResult]
```

`_ensure_ready()`（懒建，`_deliver` 入口调用）：

```
acp 死/未建 → close 旧实例 + _ready=False → spawn(devin acp, cwd=workdir)
            → initialize + 注册 session/request_permission=自动批准
            + fs read/write jail(workdir) 应答 + PromptCollector 挂 session/update
未 ready → session_id 非空: session/load{sessionId,cwd,mcpServers:[]}
                          -32015 → 抛 LockedError（进程留活，下轮重试 load）
                          其余 AcpError → DeliveryError
         → session_id 空: session/new{cwd,mcpServers:[]} → 回填 self.session_id
                          + on_session_created(code, sid)（回写 DB）
         → _ready=True
```

`_deliver` 错误分流：

| 情形 | 处置 |
|---|---|
| `session/prompt` 成功 | 返回 collector 回复末段摘要（~80 字单行，成功日志尾缀） |
| `AcpError -32015`（prompt/load 阶段） | `LockedError` → 基类驻留退避 |
| `AcpError -32016`（未加载） | `_ready=False` → re-ensure（load 补偿）→ prompt 重试一次；仍败 → `DeliveryError` |
| `AcpError -32000` / `RuntimeError`（管道）/ 进程死 | close + `_acp=None` → re-ensure（respawn+init+load/new）→ prompt 重试一次；仍灭 → `DeliveryError` |
| `TimeoutError` | `notify session/cancel`（实测 ~2.5s 生效）→ `DeliveryError` |
| 其余 `AcpError` | `DeliveryError` |

`_teardown()` = `acp.close()`（terminate→kill 兜底）→ 持锁 ≤10s 全释，专用会话归还 Desktop 可围观。**不做 `session/delete`**——pinned 会话是跨重启连续性资产；sink 删除后残留会话 `devin rm` 手工清（记档）。

### Step 5：装配 + 调用点 + 回写

| 文件 | 改动 |
|---|---|
| `lib/agent_dispatch/config.py` | `DEFAULT_ACP_RETRY_SECONDS=60`/`DEFAULT_PROMPT_TIMEOUT=300` 常量；`_build_sink` 拆 `devin_cli`→`_build_devin_cli` + `devin_acp`→`_build_devin_acp`（devin_path=None 跳过同款；session_id 可空校验放宽；workdir `isdir` 校验同款）；`create_agent_dispatcher(..., on_session_created=None)` 透传进 acp sink 构造 |
| `qt_win/app.py` | 调用补 `on_session_created=CaptureDBCache.get(self.work_dir).update_sink_session_id`——装配期主线程取缓存连接（`BaseSQLiteDB` 线程锁 + `check_same_thread=False`，sink worker 线程直调安全），快照 `CaptureDB` 开-读-关形态不受牵连 |

**回写语义**：sink 自建成功 → 回调 `update_sink_session_id(code, sid)` 单列 UPDATE → 下次启动 `session/load` 直接领养——孤儿零产生、专用会话身份跨重启稳定、UI 列表可见回填 id。领养用户会话（session_id 预填非空）不会触发回写（不 new 即不回调），持锁是显式配置的知情后果。

### Step 6：web 最小动（同批）

| 文件 | 改动 |
|---|---|
| `apps/configEdit` sink 域 enum | `SINK_TYPE_ENUM` 加 `devin_acp` label（列表类型列/筛选正常显示） |
| `types/qt/captureConfig.d.ts` | `AgentSinkRow`/`SinkConfig` 加 `prompt_timeout?: number` |

表单本批**不补**——编辑 acp 行会丢 `prompt_timeout` 回默认 300 + session_id 可空语义无法在 cli 形态表单表达，属可接受 wart（记 §8 UI 批待办）。

## 4. 测试面

| 层 | 用例 |
|---|---|
| `test_devin_cli`（既有） | 基类提炼后行为零变化（即兜底回归）；`_teardown` 默认空调用 |
| `test_devin_acp`（新，假 ACP 注入） | 首事件 `session/new` 自建 + `on_session_created` 回调一次；session_id 预填走 `load` 分支；prompt 成功返回摘要进日志；`-32015`→驻留（pending 保留无二次 prompt）；`-32016`→load 补偿重试成功；超时→`session/cancel` notify + DeliveryError strike；`-32000`/进程死→respawn+re-load 重试；load 撞 `-32015`→驻留；`stop()` 关 acp 幂等 |
| `test_capture_db` | acp 类型 roundtrip（含 prompt_timeout）；session_id 空合法校验矩阵；`update_sink_session_id` 单列写 + 不存在 code 返 `DATA_NOT_FOUND` |
| `test_config` | acp 分支装配（注入 devin_path + on_session_created 透传）；混合 devin_cli+acp 时 `needs_devin` 解析一次；acp session_id 空仍建 sink（devin_cli 空则跳过差异面） |

## 5. 影响面

| 面 | 评估 |
|---|---|
| Qt 仓 | ~10 源文件改动 + 3 新文件（base_sink/acp_client/devin_acp）+ tests |
| web 仓 | enum + d.ts 小 diff（同批） |
| 存量数据 | `IF NOT EXISTS` 自动加表零迁移；`agent_sink`/`agent_sink_devin_cli` 不动 |
| 常驻成本 | acp 进程 per-sink 常驻内存/句柄 + loaded-set 会话持锁（探针期 OK，长驻待观察） |
| 协议风险 | devin 版本漂移（基线 3000.17.27）：`initialize` 失败 → sink 装不起来 + warn 可观测；方法名/字段演进集中 `acp_client.py` 单点 |
| 安全面 | fs 能力 jail 在 workdir 子树（读写均拦出界）；terminal 不声明（agent 反向请求回 -32601）；权限自动批准 + 零批准摩擦实测——prompt 契约须写清边界（agent 会真干活） |
| 行为变化 | `devin_cli` 零变化；新类型 sink 仅 DB 直插生效（web 表单语义不全属已知 wart） |
| 风险 | 中：新常驻进程模型 + 双 LEFT JOIN DAO 复杂度 + 回写钩跨线程——但每步有假 ACP 测试兜底 |

## 6. 实施步骤

1. `BaseAgentSink` 提炼 + `DevinCliSink` 子类化 + dispatcher 注解 → 旧测试兜底（行为零变化）
2. `acp_client` promote + `initialize`/`PromptCollector` 入库 + explore 探针 import 改指
3. schema 加表 + DAO 分支/`update_sink_session_id` + `app_types` 并集
4. `DevinAcpSink` + `config.py` 分支/常量 + `app.py` 回调注入
5. tests 三层（假 ACP 行为矩阵全覆盖 §4）
6. web enum+d.ts → `pytest`/`ruff`/lint 归零
7. DB 直插 acp sink + 规则绑定 → 实战：事件投递 → `devin list` 见专用会话 → 重启抓包领养验证 → Desktop 撞锁观测（"already open"）

## 7. 会话生命周期决策（定稿记录）

| 决策 | 取值 | 依据 |
|---|---|---|
| 命名 | `devin_acp` | 与 `devin_cli` 对称，子命令语义直读 |
| 模式 | `pinned` 唯一 | 上下文连续是资产；fresh 模式立项时加 `session_mode` 列 |
| `session_id` 回写 | **做** | `update_sink_session_id` 单列 UPDATE + `on_session_created` 钩；孤儿零产生 |
| `retry_seconds`/`prompt_timeout` | 60 / 300 | Desktop 驻留 ~10min 的节拍 + cancel 优雅取消替代 600s 硬杀 |
| `stop()` 会话处置 | 不 `session/delete` | 跨重启领养（回写保证）；孤儿只在 sink 删除时产生，手工 `devin rm` |
| `session/request_permission` | 自动批准策略（探针同款） | 零权限请求实测；注册兜底防版本漂移突现请求 |
| web 表单 | 只加 enum label，表单不补 | 后端先行；`prompt_timeout` 丢失回默认属可接受 wart |

## 8. 后续衔接（记档不实施）

- sink 表单 `devin_acp` 参数区（session_id 可空/workdir/prompt_timeout）+ 类型说明文案（UI 批）
- `session_mode='fresh'` + `session_keep` GC 轮换（隔离需求立项时，需加列）
- `session/update` 流接 UI 直播（sink 面板进度视图；collector 数据面已就绪）
- env 域扩展位消费：`default_model`/`permission_mode`/`daily_cap`
- 未验证项跟进：`session/unload` 显式放锁语义、`--permission-mode` 生效路径、auth 过期无人值守恢复、daemon 长驻稳定性（FINDINGS.md 台账）

## 9. 实施记录

按计划 §6 全部落位（v0.1.7 分支）：

- **`BaseAgentSink` 提炼**：`base_sink.py` 承载 queue/put/dropped_count/_drain_queue/start/stop/pending_count/`_run` 主循环 + `LockedError`/`DeliveryError` 契约；`DevinCliSink` 子类化（`_spawn`→`_deliver`，locked 判定/`MAX_ERROR_RETRIES` 再导出保持测试面稳定）——既有 31 用例全绿即行为零变化兜底；`stop()` 末尾调 `_teardown()` 钩
- **`acp_client` 入库**：`explore/devin/acp_client.py` promote 至 `lib/agent_dispatch/acp_client.py`（+`ACP_ERR_*` 错误码常量、`initialize()`、`PromptCollector` 自 `probe_common` 提炼，均加 `CREATE_NO_WINDOW`）；explore 旧副本删除，9 探针 import 改指 `lib.agent_dispatch.acp_client` + sys.path 加仓根；`probe_common` 本地 `PromptCollector`/`do_initialize` 删改为 lib 复用薄封装；FINDINGS.md 索引同步
- **schema/DAO/类型**：`agent_sink_devin_acp` 六列表落 v1.sql（session_id 可空 + prompt_timeout=300）；`SUPPORTED_SINK_TYPES` 双类型；validate 共享段（workdir/retry/queue_cap）+ per-type 分支；SELECT×3 收敛 `_SINK_COLUMNS`/`_SINK_FROM`/`_SINK_SELECT` 常量双 JOIN COALESCE；`_sink_row` acp 分支；`upsert_sink` acp 子表写；`update_sink_session_id` 单列回写；`AgentSinkConfig` 并集注解放宽到 config/app/dialog 三处
- **`DevinAcpSink`**：`_ensure_ready` 懒建（spawn+initialize+权限自动批准+fs jail+collector → load 领养 / new 自建+回写）；`_deliver` 错误分流全矩阵（-32015 LockedError/-32016 load 补偿/-32000·RuntimeError·进程死重建重试/TimeoutError→cancel）；`_teardown` 关进程放锁
- **装配/调用点**：`config.py` 加 `DEFAULT_ACP_RETRY_SECONDS=60`/`DEFAULT_PROMPT_TIMEOUT=300`；`_build_sink` 拆 `_build_devin_cli`/`_build_devin_acp` + `_opt_positive` 共享校验；`create_agent_dispatcher(..., on_session_created=None)` 透传；`app.py` 注入 `CaptureDBCache.get(self.work_dir).update_sink_session_id`
- **web-v3**：`SINK_TYPE_ENUM` 加 `devin_acp`；`AgentSinkRow`/`SinkConfig` 加 `prompt_timeout`；SinkFormModal type 提示文案更新为「devin_acp 请经 DB 直插」（type select 本即 disabled，enum 不漏进表单）
- **本地实例**：`server/data/capture.db` 开库自动建 `agent_sink_devin_acp` 表；直插停用态 `devin_acp_inbox`（enabled=0，workdir=`mock-server-workspace`）供手验
- **验证**：`pytest` 552 全绿（新增 `test_devin_acp.py` 16 例假 ACP 行为矩阵 + `test_config.py` 装配 8 例 + `test_capture_db.py` DAO 6 例）；`ruff check` 归零；web `lint:changed`/`format:changed` 归零

方案修正：实施期 `_SINK_SELECT` 拆 `_SINK_COLUMNS`/`_SINK_FROM` 两常量（page 查询需往 SELECT 列表追加 created_at/ref_count 列——单列常量会把附加列错插进 FROM 子句）；`agent_sink_devin_acp` 不带时间戳列（与 `agent_sink_devin_cli` 参数子表同构，时间戳语义在父表），`update_sink_session_id` 相应不落 `updated_at`。

方案修正：2026-12-30 立项增量修正——`session_id` 空值语义由「自建回写领养」改为「每抓包轮次自建仅内存」，回写钩链路与 `update_sink_session_id` 随之拆除；§7 决策表「`session_id` 回写 = 做」「pinned 跨重启复用」被反转，详见 [capture-agent-acp-round-session-changes](capture-agent-acp-round-session-changes.md)。

待办（留手验）：启动应用抓包实战——`devin_acp_inbox` 启用 + 规则绑定 → 事件投递 → `devin list` 见专用会话 → 重启抓包 `session/load` 领养验证 → Desktop 撞锁观测。
