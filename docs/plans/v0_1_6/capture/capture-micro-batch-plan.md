# 抓包录制 Micro-batch 增量入库 + 会话溯源方案

> 来源讨论：[CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION §7.2](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md)（"治 done() 崩溃全丢"为最硬立项理由）
> 前置方案：[capture-consumer-seam-plan](capture-consumer-seam-plan.md)（三步走第 1 步，已落地）
> 范围定位：三步走第 2 步——micro-batch 增量入库 + `capture_session_id` 会话溯源列
> 范围收敛：规则消费者 + 投递层、`batch_id` 列（批次边界走日志）、跨会话 UPSERT 不在本次范围

## 1. 背景与目标

第 1 步重构后录制管线已是「addon 壳 + FlowDispatcher + 双消费者」结构，但写入模型未变：全会话数据攒消费者内存 dict，`done()` 一次性 `batch_insert` 入库。三个短板：

| 短板 | 场景 | 后果 |
|---|---|---|
| 崩溃全丢 | 子进程崩溃 / 父进程被杀陪葬 / 孤儿路径 `terminate()`（`qt_win/app.py` 退出清理直接强杀不经 `done()`） | 整会话数据归零 |
| `done()` 长尾 | 大会话一次 `executemany` 几千条 | 吃 30s 优雅窗口（`_stop_catch_server` join 超时），关闭延迟可感 |
| 无会话标识 | 跨会话重复行堆里无法区分「哪些行是同一次抓的」 | 无法溯源 / 无法按会话清理 |

目标：

1. 录制数据攒批边抓边存，进程任何时刻被杀的损失从「全部」降为「最后一个未刷批」（≤19 个 unique key）；
2. 抓包来源行携带 `capture_session_id`，支持「同一次抓包的数据」圈选、溯源与按会话清理；
3. 批次边界以日志 `batch #N` 呈现，不落列。

非目标：

- 跨会话 UPSERT / `dedup_key` 列（语义变更 + schema 索引，另行决策）；
- `batch_id` 列（批次边界日志已覆盖，边际信息量小）；
- UI「按会话筛选」界面（本次只通 DB 层能力）；
- 动 mock 匹配、dataManager、MCP 对外契约。

## 2. 核心决策

| 决策 | 结论 | 理由 |
|---|---|---|
| 并发模型 | **同步 flush**，写库不出事件循环 | `response()` 为同步 addon 钩子，被事件循环天然串行化——「INSERT 在途时被同 key 命中」的 TOCTOU 竞态结构性不存在；纪律：`response()` 不改 `async def`、写库不 `create_task`/`run_in_executor` |
| UPDATE 字段 | 只写 `response` + `updated_at` | record 其余五字段（type/url/method/request_content_type/params）皆是去重 key 成分，同 key 重复命中唯一变量是响应体；顺带保住用户对已落库行的 enabled/timeout/operator/变体绑定 |
| pending 上限 | 2000 unique key | flush 持续失败时的内存保险丝（最坏 ≈ 百 MB）；触顶仅丢新 key（已 pending 的 key 覆盖更新不占名额） |
| 攒批阈值 | `flush_batch_size` 可配置，默认 20 | 损失窗口 ≤19 unique key（pending 按 key 去重，轮询接口只占一个名额）；大响应体场景可调 |
| `session_id` 生成 | **父进程铸**，`MitmproxyRunConfig` 传入 | 父进程持有便于日志/UI 引用；子进程缺省自铸兜底（测试/直跑路径） |
| `session_id` 形态 | `capture-YYYYMMDD-HHMMSS-xxxxxxxx` | 可读可排序；8 位尾缀防同秒重启撞名 |
| 行被删语义 | UPDATE missing → dead_keys → 后续命中丢弃 | 尊重显式删除意图；静态资源侧 static_index skip 天然兼容 |
| flush 失败 | pending 整体保留下轮重试，不丢 | INSERT 提交即回填 key_index，重试时老 key 走 UPDATE，幂等不重复插 |

## 3. Schema 迁移（v6 → v7）

`schema/v7.sql` 全量重出（惯例），两表各加一列：

```sql
capture_session_id TEXT NOT NULL DEFAULT ''   -- api_data + static_data 同步
```

- `lib/db/constants.py` `CURRENT_SCHEMA_VERSION = 7`；
- `_migrate_api` / `_migrate_static` 各加 `from_version < 7 <= to_version` 分支，`_column_exists` 守卫幂等 ALTER；
- 存量行默认 `''` = 前会话追踪时代；USER/MCP/TEST_GROUP 新行亦走默认——**空串天然成为「非抓包来源」信号**；
- 不加索引：按会话删/查在本表量级下全表扫足够，后续高频再补。

## 4. 类型定义（`app_types/` 按域归置）

`app_types/db_types.py`：

```python
class ApiRecord(TypedDict, total=False):
  ...
  capture_session_id: str   # 抓包会话 id，仅 MITMPROXY 行有值；创建后不可变，缺省 ''

class ApiData(TypedDict):              # 追加 capture_session_id 字段返回
class ApiQuery(TypedDict, total=False):
  ...
  capture_session_id: Optional[str]    # 抓包会话 id 精确匹配

class ApiResponseUpdate(TypedDict):    # 新增：batch_update_api_response 入参项
  id: str
  response: str

class BatchOperationResult(OperationResult):
  affected_count: int
  ids: NotRequired[List[str]]          # 成功插入的行 id，顺序与入参一致
  missing_ids: NotRequired[List[str]]  # UPDATE 未命中 id（行已被删）
```

`app_types/mitmproxy_types.py`：

```python
class MitmproxyConfig(TypedDict, total=False):
  ...
  flush_batch_size: int                # 攒批阈值（unique key 数），默认 20

class MitmproxyRunConfig(TypedDict, total=False):
  ...
  session_id: str                      # 抓包会话 id（父进程铸）

KeyIndexDict = Dict[str, Dict[str, str]]        # {search_key: {md5_key: api_id}}
StaticIndexDict = Dict[str, str]                # {md5(url): static_row_id}
DeadKeySet = Set[Tuple[str, str]]               # {(search_key, md5_key)}
```

`StaticRecord` / `StaticData` 同步加 `capture_session_id`。

## 5. session_id 链路

```
qt_win/app.py _start_catch_server
  session_id = generate_capture_session_id()      # lib/utils_lib 新增
  mitmproxy_config['session_id'] = session_id     # 存 self.mitmproxy_session_id 备用
    ↓ share_dict（MitmproxyRunConfig）
module/asyncio_mitmproxy_server.py mitmproxy_task
  RequestRecorder(..., session_id=cfg.get('session_id') or generate_capture_session_id())
    ↓ 构造注入
ApiRecordConsumer / StaticAssetConsumer
```

- `lib/utils_lib.py` 新增 `generate_capture_session_id()`：`capture-` + 本地时间戳 + 8 位随机尾缀；
- 消费者在 `handle()` 组 record 时戳 `capture_session_id`——常量字段一次赋值全程生效，UPDATE 路径不触碰（创建后不可变）。

## 6. DB 层改动（`lib/db/`）

| 位置 | 改动 |
|---|---|
| `config/enum/DATABASE.py` | `API_INSERT_DEFAULTS` + `'capture_session_id': ''` |
| `api_data.py` `_migrate_api` | v7 幂等 ALTER |
| `api_data.py` `insert_api` / `batch_insert_api` | INSERT 列清单 + `capture_session_id`；`batch_insert_api` 成功返 `ids`（按入参序） |
| **新增** `batch_update_api_response(updates: List[ApiResponseUpdate])` | `executemany UPDATE ... SET response=?, updated_at=now WHERE id=?` → `SELECT id WHERE id IN(...)` 差集求 `missing_ids`；`_transaction` + `_wal_checkpoint_passive` + `_ensure_open` 惯例 |
| `api_data.py` `update_api` | merge 排除集加 `capture_session_id`（与 `id`/`type`/`group_id` 同级：创建后不可变） |
| `_build_api_where` | `capture_session_id = ?` 精确匹配分支 |
| SELECT 列清单 | `get_api_list` / `get_api_list_page` / `get_api_detail` 返回新字段 |
| `static_data.py` | `_migrate_static` v7 ALTER；`batch_insert_static` 列清单 + 新字段 + 返 `ids`；`get_static_list` 返回新字段 |
| `test_group.py` 复制 SQL | **不复制** `capture_session_id`（组内行是另一份数据资产，显式决策） |

按会话清理：`ApiQuery(capture_session_id=x)` 走 `batch_delete_api` 直接可用（非空过滤拒绝规则不受影响）——DB 层能力打通，UI 接入留后续。

## 7. 消费者改造（`module/capture_consumers.py`）

模块顶部常量：

```python
DEFAULT_FLUSH_BATCH_SIZE = 20   # mitmproxy_config.json 缺失/非法时回落值
PENDING_MAX_KEYS = 2000         # flush 持续失败时的内存保险丝
```

### 7.1 ApiRecordConsumer

```python
def __init__(self, mock_db, include_path='', flush_batch_size=DEFAULT_FLUSH_BATCH_SIZE, session_id=''):
  self.pending: ResponseCacheDict = {}    # 脏缓冲（复用 save_response_to_cache 覆盖语义）
  self.key_index: KeyIndexDict = {}       # 已落库索引，会话常驻
  self.dead_keys: DeadKeySet = set()      # 本会话写入后被外部删除的 key
  self.flush_batch_size = flush_batch_size
  self.session_id = session_id
  self.batch_seq = 0                      # 仅日志，成功 flush +1
  self.dropped_count = 0                  # 触顶丢弃计数
```

`handle()`（`RESPONSE` 短路 + 过滤链 + params 提取不变）：

```
组 ApiRecord（含 capture_session_id）
(search_key, md5_key) ∈ dead_keys          → debug 日志丢弃，return
pending unique 数 ≥ 2000 且该 key ∉ pending → dropped_count += 1，节流 warning，return
save_response_to_cache(record, self.pending)
pending unique 数 ≥ flush_batch_size        → self.flush()
```

`flush()`（`handle` 阈值触发与 `done()` 终冲刷共用同一方法，协议签名零改动）：

```
pending 空 → return
分组：key_index 无 → inserts: List[ApiRecord]；有 → updates: List[ApiResponseUpdate]
batch_insert_api(inserts)       → ids 顺序回填 key_index；失败 → error 日志，pending 保留，return
batch_update_api_response(ups)  → missing_ids 对应 key 移入 dead_keys；失败 → 同上
batch_seq += 1；pending = {}
日志：'抓包入库 batch #N：新增 X / 更新 Y / 跳过 dead Z，累计 K 个接口'
  （K = key_index + pending unique 数）
```

重试幂等性：INSERT 提交后立即回填 `key_index`；UPDATE 步骤失败、pending 保留时，下轮分组中已入库 key 走 UPDATE 路径，不重复 INSERT。

### 7.2 StaticAssetConsumer

```python
self.pending_static: StaticCacheDict = {}
self.static_index: StaticIndexDict = {}
```

- `handle()`：`REQUEST` 短路 + `is_file_request` + `is_url_match` 过滤不变；`md5(url) ∈ static_index` → 跳过；否则入 `pending_static`；攒满阈值 → `flush()`
- `flush()`：全 INSERT（含 `capture_session_id`）→ `ids` 回填 `static_index` → 清空；失败保留下轮
- **无 UPDATE 路径**：record 仅 url，重复命中无新数据；行被删时 index 中 id 失效但 skip 语义仍正确——天然尊重删除，无需 dead set

## 8. 配置与壳改动（`module/request_catch.py` / `asyncio_mitmproxy_server.py`）

- `load_mitmproxy_config()` 增读 `flush_batch_size`：`int > 0` 校验，缺失/非法 → 回落 20 + warn；
- `RequestRecorder.__init__` 增 `session_id` 形参（缺省 `''` → `init()` 内自铸 `generate_capture_session_id()`）；
- `init()` 注入两消费者构造参（`flush_batch_size` + `session_id`）；
- `mitmproxy_task` 从 `MitmproxyRunConfig` 取 `session_id` 透传；
- 壳其余钩子（`running`/`request`/`response`/`done`/`__check_stop_signal`）零改动。

## 9. 关闭链路兼容论证

- `done()` → `flush_all()` 同步排空残余：无 pending task 销毁问题（同步 flush 不存在「已派发未执行」写任务）；
- `stop_event` 门控只管 `request`/`response` ingest，`flush()` 不被门控——停抓不停存；
- `done()` 残余 ≤ 一批 + 尾巴，秒级完成，远小于 30s 优雅窗口；
- 已 commit 批次靠 WAL 落盘 durable：`terminate()` 硬杀 / 父进程崩溃 / 孤儿 `terminate()` 路径下已入库数据全部幸存——**本方案核心收益兑现点**；
- 跨进程写竞争由 WAL + `busy_timeout=5000` 既有配置兜底。

## 10. 边界场景决策表

| 场景 | 行为 | 理由 |
|---|---|---|
| 同 key 批内重复命中 | pending 覆盖合并，一批至多一次写 | 语义同现状 |
| 同 key 跨批重复命中 | UPDATE 已知 api_id | 最新覆盖，零重复行 |
| 用户抓包中编辑该行 response | 后续命中 UPDATE 覆盖 | 新抓取真实响应优先，同现状语义 |
| 用户抓包中删除该行 | UPDATE missing → dead_keys → 后续命中丢弃 | 尊重显式删除意图 |
| flush 异常 | pending 保留下轮重试；增至 2000 上限丢新 key | 不丢数据 + 内存保险丝 |
| 跨会话同接口 | 照旧 append 新行 | 跨会话语义不变 |
| session_id 缺省 | 子进程自铸 | 测试/直跑路径兜底 |

## 11. 日志口径

| 时机 | 文案 |
|---|---|
| 每次 flush | `抓包入库 batch #N：新增 X / 更新 Y / 跳过 dead Z，累计 K 个接口` |
| 触顶丢弃（节流） | `抓包缓冲已达上限 2000，丢弃新接口数据` |
| 会话启动 | `抓包会话开始：session_id=xxx`（壳 init 打） |
| `done()` | `抓包会话 xxx 收尾完成，累计 K 个接口（含丢弃 N）` |

## 12. 测试计划

`tests/module/test_capture_consumers.py` 扩展：

| 用例组 | 覆盖点 |
|---|---|
| `handle` | 同 key 两次 → pending 一条且最新；dead key 丢弃；2000 上限新 key 丢 / 老 key 仍覆盖；phase 短路 / 过滤矩阵不变；`capture_session_id` 戳记进 record |
| `flush` | 新 key → INSERT + key_index 回填 + session_id 落库；老 key → UPDATE 且 enabled/timeout/operator/created_at/capture_session_id 不动；missing → dead_keys |
| 阈值 | 构造注入小阈值（3），验证自动触发入库 |
| 失败重试 | 首次 flush 异常 → pending 保留 → 二次成功；INSERT 成 UPDATE 败的混合失败 → 重试不重复 INSERT |
| `done()` | < 阈值残余终冲刷入库 |
| Static | 重复命中零写入；行被删后重复命中仍跳过 |

`tests/lib/db/` 扩展：

| 用例组 | 覆盖点 |
|---|---|
| 迁移 | v6 库升 v7 列存在且存量行 `''`；新库 v7 全列；幂等重跑不炸 |
| `batch_insert_api`/`batch_insert_static` | 返 `ids` 与入参序一致；`capture_session_id` 落库 |
| `batch_update_api_response` | 正常更新 response+updated_at；missing_ids 检出；其余字段不动 |
| `update_api` | `capture_session_id` 不被 merge 覆盖 |
| `ApiQuery` | `capture_session_id` 过滤命中；`batch_delete_api` 按会话删 |

`tests/module/test_request_catch.py`：现有用例保持通过（行为兼容）+ `session_id` 缺省自铸兜底用例；`flush_batch_size` 缺失/0/负/非 int → 回落 20 + warn。

## 13. 影响面清单

| 文件 | 改动量 | 说明 |
|---|---|---|
| `schema/v7.sql` + `lib/db/constants.py` | 新增 + 1 行 | schema v7 + 版本号 |
| `app_types/db_types.py` | ~25 行 | `ApiResponseUpdate` + `BatchOperationResult` 字段 + ApiRecord/ApiData/ApiQuery 新字段 |
| `app_types/mitmproxy_types.py` | ~15 行 | 3 个别名 + `MitmproxyConfig`/`MitmproxyRunConfig` 字段 + `StaticRecord` |
| `config/enum/DATABASE.py` | 1 行 | `API_INSERT_DEFAULTS` 默认值 |
| `lib/utils_lib.py` | ~10 行 | `generate_capture_session_id` |
| `lib/db/api_data.py` | ~70 行 | v7 迁移 + INSERT 列 + `batch_update_api_response` + where + SELECT 列 |
| `lib/db/static_data.py` | ~25 行 | v7 迁移 + 列 + 返 ids |
| `module/request_catch.py` | ~20 行 | `session_id` 形参 + 配置读取校验 + 注入 |
| `module/asyncio_mitmproxy_server.py` | ~5 行 | `session_id` 透传 |
| `module/capture_consumers.py` | ~180 行 | 两消费者主体改造 |
| `qt_win/app.py` | ~10 行 | 铸 session_id 入 share_dict + 留存引用 |
| `tests/` | 镜像扩展 | §12 用例 |

## 14. 实施步骤

1. `app_types/db_types.py` + `app_types/mitmproxy_types.py` 类型 + `config/enum/DATABASE.py` 默认值 + `lib/utils_lib.py` id 生成；
2. `schema/v7.sql` + `lib/db/constants.py` + `lib/db/api_data.py` + `lib/db/static_data.py` DB 层 + 单测；
3. `lib/utils_lib` → `qt_win/app.py` → `module/asyncio_mitmproxy_server.py` → `module/request_catch.py` session_id 链路；
4. `module/capture_consumers.py` 两消费者改造 + 单测；
5. `uv run ruff check .` 归零 + `uv run pytest` 全绿；
6. 真机冒烟：开抓包刷接口 → **抓包进行中** dataManager 见增量数据（行为变化点）；`SELECT capture_session_id, COUNT(*) FROM api_data GROUP BY 1` 圈选验证；中途强杀子进程 → 重启验证已提交批次幸存；关 app 走正常清理验证 `done()` 收尾日志。

## 15. 风险与开放项

| 项 | 评估 |
|---|---|
| 事件循环停顿 | 每批 ~ms 级；实测可感再升级 key 级单飞或 `dedup_key` UPSERT，key_index 结构已留演进路 |
| 抓包中数据提前可见 | dataManager 抓到半成品数据——判定为特性（实时预览原材料），非 bug |
| `batch_seq` 列 | 暂不落，日志 `batch #N` 覆盖；实操发现需要再补迁移 |
| 跨会话 UPSERT | 二期独立决策项；`capture_session_id` 恰好是其前置（`dedup_key` 会话域同形） |
| 重复命中写放大 | 轮询接口每批一次 UPDATE——可接受；真在意可配大阈值 |

## 16. 实施记录

> 增量追加，不改正文。

### 2026-01-20 主体实施完成（§14 步骤 1–5）

- **类型层**：`app_types/db_types.py`（`ApiResponseUpdate`、`BatchOperationResult` + `ids`/`missing_ids`、`capture_session_id` 入 `ApiRecord`/`ApiData`/`ApiQuery`）；`app_types/mitmproxy_types.py`（`KeyIndexDict`/`StaticIndexDict`/`DeadKeySet`、`MitmproxyConfig.flush_batch_size`、`MitmproxyRunConfig.session_id`）；`config/enum/DATABASE.py` `API_INSERT_DEFAULTS` + `capture_session_id: ''`；`config/work_file.py` 配置模板 + `flush_batch_size`；`lib/utils_lib.py` `generate_capture_session_id`
- **DB 层**：`schema/v7.sql` 新建；`constants.py` `CURRENT_SCHEMA_VERSION=7`；`api_data.py` v7 迁移分支 + INSERT 列 + `batch_update_api_response` + where 分支 + SELECT 列/映射；`static_data.py` 迁移 + `batch_insert_static` 返 ids（带 `capture_session_id` kwarg）+ `get_static_list`
- **session_id 链路**：`qt_win/app.py` 铸 id 入 share_dict（两清理点重置）→ `asyncio_mitmproxy_server.py` 透传 → `request_catch.py`（`session_id`/`flush_batch_size` 成员 + 缺省自铸兜底 + 配置读取校验 + 消费者注入）
- **消费者**：`mitmproxy_lib.py` 抽出 `build_response_cache_keys`（handle 写入前需 key 做 dead/上限检查）；`capture_consumers.py` 两消费者三结构改造（pending/key_index/dead_keys、pending_static/static_index）、阈值触发 flush、INSERT 回填/UPDATE 只写 response/missing→dead、2000 上限丢新 key、批次日志
- **测试**：`test_capture_consumers.py` 重写（去重/dead/触顶/阈值/失败重试幂等/UPDATE 保字段/静态资源对称）；`test_request_catch.py` 重写（装配/stop_event/done 冲刷/session_id 注入与自铸/配置回落/增量可见）；`test_api_data.py` + v7 迁移/ids/capture_session_id 过滤与不可变/`batch_update_api_response`；`test_static_data.py` 新建；`test_utils_lib.py` + id 格式用例
- **验证**：`ruff check .` 归零；`pytest` 244 过 1 跳过全绿
- **遗留**：真机冒烟（§14 步骤 6）待执行

### 2026-01-21 `incremental_save` 开关实施完成（§17 修正条目落地）

- **类型/模板**：`mitmproxy_types.py` `MitmproxyConfig` + `incremental_save`；`work_file.py` 模板 default + `false`
- **消费者**：两消费者 `incremental_save` 构造参；`handle()` 内 dead 检查/2000 上限/阈值 flush 均包 `if self.incremental_save:` 门控；`flush()` 本体零改动
- **壳层**：`request_catch.py` `incremental_save` 成员 + 严格 `isinstance(bool)` 校验（非法回落 `False` + warn）；`flush_batch_size` 校验挪进开态块（关态不读不校验）；会话开始日志补模式位
- **UI**：`win_ui.ui` 弹窗加高 470→520 + 新增 `incrementalSaveCheckBox`/`flushBatchSizeLabel`/`flushBatchSizeSpinBox`（1~2000）；`pyside6-uic` 重生成 `win_ui.py`；`mitmproxy_config_dialog.py` 回填 + confirm 写回
- **测试**：`test_capture_consumers.py` 既有用例显式 `incremental_save=True` + 新增关态用例组（>阈值不写库/上限不生效/done() 全量入库/关态静态对称）；`test_request_catch.py` + 回落矩阵/关态静默忽略阈值/关态端到端
- **验证**：`ruff check .` 归零；`pytest` 264 过 1 跳过全绿

### 2026-01-21 弹窗新控件样式修复

- 问题：新增 QCheckBox/QSpinBox 吃 Qt 默认 Windows 样式，与暖调主题脱节——`mitmproxy_config_win_style.py` 只拼了 `DIALOG_BASE + button_group`，未挂共享控件片段
- 修复：`window` 追加 `SPIN_BOX + CHECK_BOX`（`common_style` 既有共享片段，与主面板数字框/复选框同 token 同源），单行改动零风险
- 尺寸对齐主面板：控件行高 22/24→32（主面板 QSpinBox 固定 80×32、QCheckBox 高 32 的既有规格）；checkbox 加 PointingHandCursor、阈值 label 垂直居中
- 验证：导入检查两片段已注入 `window`；`ruff check` 归零；`pytest` 264 过全绿

### 2026-12-09 `capture_session_id` 桥接参数映射实施完成（§17 第二条落地）

- `app_types/app_gui_types.py`：`GetMockDataPageParams`/`BatchDeleteMockDataParams` + `capture_session_id` 字段
- `qt_win/mitmproxy_data_edit_dialog.py`：list/batch_delete 两 handler 的 query dict 各 +1 行映射
- 验证：`ruff check` 归零；`pytest` 264 过全绿；web 侧同批见 `mock-api-server-web-v3` 仓 `docs/plans/v0_1_6/data-manager/capture-session-column-plan.md`

## 17. 方案修正

> 增量追加，不改正文。

### 2026-01-21 增补：`incremental_save` 总开关（默认关 = 严格旧语义）+ 配置弹窗补控件

**动机**：micro-batch 是行为变更，为稳定性起见给一条回到旧语义的开关退路；同时 `flush_batch_size` 此前仅 config 文件可配、无 UI 入口，一并补齐。

#### 决策定稿

| 项 | 结论 |
|---|---|
| 开关 | `incremental_save: bool`，默认 `false`；存量配置无此键 → 关 → 零行为变化 |
| 关态 2000 上限 | **不生效**（关 = 从前，不设保险丝；dead 检查亦跳过） |
| `flush_batch_size` | 仅开态读取校验；关态不读不校验不打 warn |
| `capture_session_id` | **两态都落列**——溯源能力与开关正交 |
| UI | `MitmproxyConfigDialog` 加「边抓边存」QCheckBox +「攒批阈值」QSpinBox |

#### 关态等价性论证

不新写旧路径，只跳门控：`handle()` 命中后 `save_response_to_cache(record, pending)` 与旧版逐点等价；`done()` → `flush_all()` → `flush()` 时 pending 全量、`key_index` 空 → 全部走 INSERT 分组一把 `batch_insert_api`，语义与旧版 `done()` 一次性入库完全一致。dead_keys/2000 上限在关态本就不可达（没有任何东西先落库），门控仅为语义显式。

#### 改动点

| 文件 | 改动 |
|---|---|
| `app_types/mitmproxy_types.py` | `MitmproxyConfig` + `incremental_save: bool` |
| `config/work_file.py` | 配置模板 default + `"incremental_save": false` |
| `module/capture_consumers.py` | 两消费者 `__init__` + `incremental_save: bool = False`；`handle()` 内 dead/上限/阈值 flush 包 `if self.incremental_save:` 门控；`flush()` 本体零改动（done() 两态共用） |
| `module/request_catch.py` | `incremental_save` 成员 + `load_mitmproxy_config` 严格 `isinstance(bool)` 校验（缺失/非法 → `False` + warn）；`flush_batch_size` 校验挪进开态块；会话开始日志补模式位 |
| `qt_ui/mitmproxy_config_win/win_ui.ui` | 弹窗高度 470→~520，confirm 上方加 QCheckBox + QLabel + QSpinBox（1~2000） |
| `qt_ui/mitmproxy_config_win/win_ui.py` | `uv run pyside6-uic qt_ui/mitmproxy_config_win/win_ui.ui -o qt_ui/mitmproxy_config_win/win_ui.py` 重生成，不手改 |
| `qt_win/mitmproxy_config_dialog.py` | `init_ui` 回填两控件（阈值缺失回落 20）；`confirm` 增 `set('incremental_save')` / `set('flush_batch_size')` |
| 测试 | 关态用例组（>阈值不写库、>2000 不丢、done() 全量入库、session_id 照常落列）+ 配置回落矩阵；开态既有用例显式 `incremental_save=True` 保持覆盖 |

#### 两态行为对照

| 场景 | 关（默认） | 开 |
|---|---|---|
| 抓包中写库 | 无 | 攒满阈值即写 |
| `done()` | 一次性 INSERT | 残余终冲刷 |
| 内存驻留 | 全量（同旧版） | pending + key_index |
| 2000 上限 | 不生效 | 生效丢新 key |
| `flush_batch_size` | 不读不校验 | 生效，非法回落 20 |
| 崩溃损失 | 全会话 | ≤最后一批 |
| `capture_session_id` | 落列 | 落列 |
| dead_keys/UPDATE 路径 | 永不可达 | 正常生效 |

#### 风险点

- `.ui` 重生成 diff 全量重出，样式在外挂 `mitmproxy_config_win_style.py` 不受影响，diff 人工比对一轮；
- 弹窗固定高度需同步调，否则新控件被裁；
- 关态 `flush_batch_size` 非法值静默忽略——符合「关态阈值无意义」语义。

### 2026-12-09 增补：`capture_session_id` dataManager 展示/筛选打通（跨仓联动）

**动机**：列与 `ApiQuery` 过滤已就绪但 UI 不可见不可筛；桥接 params→query 映射未透传该字段。打通后「按会话圈选 + 批量删除一次烂抓包」UI 化兑现。

**Qt 侧改动**（`qt_win/mitmproxy_data_edit_dialog.py`）：`_handle_get_mock_data_page` 与 `_handle_batch_delete_mock_data` 两个 query dict 各 +1 行 `'capture_session_id': params.get('capture_session_id') or None`（精确匹配，对齐既有 `or None` 风格）。DB/协议层零改动。

**web 侧**（`mock-api-server-web-v3` 仓，方案文档 `docs/plans/v0_1_6/data-manager/capture-session-column-plan.md`）：`ApiData`/两个 Params 类型补字段、表格加「抓包会话」列（含 CopyIcon）、搜索表单加精确匹配筛选项、批量删除天然联动。同版本打包发布，无版本错位。

**边界**：会话 id 创建后不可变，列只读、编辑表单不含该字段；空串行（非抓包/存量）显示「-」。

### 2026-12-09 增补：`session_id` 随机尾缀 4 位 → 8 位

**动机**：4 位 hex（65,536 空间）对「同秒重启抓包」撞名兜底偏弱，用户提出尾缀加长。

**改动**：

- `lib/utils_lib.py` `generate_capture_session_id()`：`uuid.uuid4().hex[:4]` → `[:8]`，形态 `capture-YYYYMMDD-HHMMSS-xxxxxxxx`（30 字符）；
- `tests/lib/test_utils_lib.py` 形态断言正则 `[0-9a-f]{4}` → `{8}`；
- 本文 §4 决策表/§5 形态描述同步更新（历史实施记录不涂改）。

**影响面**：DB `TEXT` 列无长度约束；旧 4 位存量 id 与新 8 位共存，精确匹配筛选对长度无感，无迁移。web 侧「抓包会话」列宽 220px 下 30 字符经 `word-break` 折两行，与 40 字符 ID 列同表现，无代码改动。防撞空间 65,536 → ~42.9 亿。
