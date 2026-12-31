# capture.db 配置管理面板（Qt/DAO/桥）方案

> 前置方案：[capture-config-db-plan](capture-config-db-plan.md)（三实体入库 + 快照链路，「编辑 UI」后置项收口）
> 关联文档：web 侧实施方案见 `mock-api-server-web-v3` 仓 `docs/plans/v0_1_7/capture/capture-config-web-plan.md`；桥协议分层见 [QT_BRIDGE](../../../reference/QT_BRIDGE.md)
> 范围定位：UI 消费所需的 DAO 读面扩展 + Qt webview 弹窗与桥方法；web 侧实现以关联文档为准

## 1. 背景与目标

`capture.db` 三实体（`capture_event_type` 词表 / `capture_rule` 规则 / `agent_sink` 投递 sink）已入库并被装配链路消费，但无编辑面——用户只能手改 SQLite。本方案给三实体一套 GUI CRUD：Qt 新增 webview 弹窗 `CaptureConfigEditDialog`（`configEdit` 子应用 `/capture` 路由组，三 tab 平铺），经 `BridgeDispatcher` 薄封装 DAO。

非目标：词表 `enabled` 消费语义（字段存库、UI 不开放）、sink code 改名（`rename` DAO 留程序化通道）、批量操作、导入导出、`capture_event` 表、MCP 工具注册。

## 2. 核心决策记录（讨论定案）

| 决策 | 结论 | 理由 |
|---|---|---|
| 页面形态 | `/capture` 嵌套路由挂独立 `CaptureLayout`，三 tab 平铺（`BasicLayout` 同款 nav-menu）；`downloadProxy` 原位不动不进组 | 三实体地位对等，tab 语义直白；独立 layout 隔离不需要 `meta.hidden` |
| 标识符 | `rule.id`/`sink.code`/`event_type.code` 编辑态统一只读，改名走复制/新建+删旧 | 标识符是身份不是属性（dedupe/cooldown/FK 全以它为锚）；DAO `rename` 不暴露 UI |
| `event.type` 选择 | 下拉数据源 = 词表，强制先注册；空态给「前往注册 →」跳转（丢弃草稿 + 确认） | 严格注册模式在 UI 的落点；内联新建会让词表形同虚设 |
| 路径字段 | `devin_path`/`workdir` 配 Qt 侧 pick 辅助（`/system/pick_file|pick_directory` 通用命名空间） | 绝对路径手输易错；`/system/*` 留给将来面板复用 |
| 词表 `enabled` | UI 不开放（列/表单均无） | 字段当前无消费语义（快照走规则快照不读词表），开放是半真语义；下拉仍按 `enabled=0` 防御过滤 |
| 分页 | 服务端分页：page/count 方法对 + Query TypedDict（`ApiQuery` 先例）；全量 `list_*` 保留供快照 | 复杂筛选与分页是同一条契约的两半；规则量随 MCP 注册增长不可假设小 |
| 排序 | `created_at DESC, id/code ASC` 次级稳定序 | 最近创建的在前、同秒稳定（`updated_at` 排序会随编辑漂移） |
| 引用可视化 | 词表/sink 行 `ref_count` 走 SQL COUNT 子查询；规则表 sinks 列悬空/停用标色（前端 join 全量 sink 字典） | 分页后前端 join 不可行；sink 字典小表全量可取 |
| `type_description` | 读侧拆列：`event.description`（原始值）+ `event.type_description`（词表值）；回落从 SQL 移到 `_build_payload` | 修「编辑回填固化词表描述」的读回污染；回落本就是装配时语义 |
| upsert 防重 | 新建态前端本地判重；DAO upsert 幂等语义不改（程序化写入需要） | `ON CONFLICT DO UPDATE` 静默覆盖，新建撞 id 无提示会误改存量 |
| 附加接口 | `/agent_sink/probe_devin`（探测链可见化）+ `/capture_rule/test_match`（后端真 `match_capture_rule` 语义） | 试匹配不做 JS 方言版——Python `re` 与 JS `RegExp` 方言差异会给假答案 |
| 弹窗形态 | `WindowModal + show()` 非模态（`MitmproxyDataEditDialog` 同款），入口按钮挂抓包配置弹窗底行 | 与现有弹窗系一致；watch 关也允许打开（预备配置合法） |

## 3. DAO 读面扩展

### 3.1 `type_description` 拆列

- `capture_db.py::_rule_rows`：SELECT 去 `COALESCE(NULLIF(r.event_description,''), t.description)`，改取 `r.event_description`（原始）与 `t.description AS type_description` 两列；规则 dict `event` → `{type, description, type_description}`；
- `app_types/mitmproxy_types.py::RuleEvent`：`+type_description: str`（词表释义回落值，DAO 读侧附加字段，写侧忽略）；
- `rule_match.py::_build_payload`：`description = event.get('description') or event.get('type_description', '')`；
- 收益：编辑回填拿真原始值（不再把词表描述固化进规则行）；`type_description` 随快照 dict 下传，子进程回落零新依赖。

### 3.2 Query TypedDict（`app_types/mitmproxy_types.py`，`ApiQuery` 先例）

```python
class CaptureRuleQuery(TypedDict, total=False):
  id_like: str;  name_like: str;  event_type: str
  sink_code: str              # EXISTS(SELECT 1 FROM rule_sink WHERE rule_id AND sink_code)
  enabled: bool
  url_like: str               # url_pattern 文本模糊
  method: str                 # json_each(trigger_method) 值包含
  create_start_time: str;  create_end_time: str

class AgentSinkQuery(TypedDict, total=False):
  code_like: str;  type: str;  enabled: bool

class CaptureEventTypeQuery(TypedDict, total=False):
  code_like: str;  name_like: str;  enabled: bool
```

### 3.3 page/count 方法对（`get_api_list_page`+`get_api_count` 同款）

- `list_rules_page(query, page_num, page_size) -> List[CaptureRule]` / `get_rule_count(query) -> int`
- `list_event_types_page(...) -> List[{code,name,description,enabled,ref_count,created_at,updated_at}]` / `get_event_type_count(...)`
- `list_sinks_page(...) -> List[{code, **DevinCliSinkConfig 字段, ref_count, created_at, updated_at}]` / `get_sink_count(...)`
  - 注意与全量版 `list_sinks`（code→config dict）返回形态不同：page 版返回行列表，面向 UI 表格
- `ref_count`：`SELECT (SELECT COUNT(*) FROM capture_rule r WHERE r.event_type=t.code)` / `(SELECT COUNT(*) FROM rule_sink rs WHERE rs.sink_code=s.code)`
- 排序：`ORDER BY created_at DESC, id ASC`（规则）/ `code ASC`（词表/sink）
- `method` 过滤用 `EXISTS(SELECT 1 FROM json_each(r.trigger_method) j WHERE j.value=?)`，不用 `instr`（`'POST'` 会误中 `'POSTS'`）
- **不建索引**：配置表量级用不到，保持 v1 schema 不动

### 3.4 `resolve_devin_path` 提取

`DevinCliSink._resolve_devin_path(configured)` 实例方法 → `lib/agent_dispatch/devin_cli.py` 模块级 `resolve_devin_path(configured, code='') -> Optional[str]`；ctor 改调，日志带 code。probe handler 复用同链，返回值包 `{path, source}`（`configured|path_env|candidate|null`）。

### 3.5 `test_match`

零 DAO 增量：handler 内 `list_rules()` + `match_capture_rule(rule, method, url, status_code)` 循环取命中 id 列表。

## 4. 桥协议契约（新命名空间，不动既有 `/mock_data`、`/download_proxy`）

channel 对象名 `captureConfig`（`web_channel.registerObject('captureConfig', interact_obj)`）。

| 请求名 | 参数 | 返回 | 说明 |
|---|---|---|---|
| `/capture_event_type/list` | `CaptureEventTypeQuery` 平铺 + `page_num`/`page_size` | `{list(含 ref_count), total, page_num, page_size}` | 词表分页 |
| `/capture_event_type/upsert` | `{code, name, description, enabled}` | `OperationResult` | 前端新建态已判重 |
| `/capture_event_type/delete` | `{code}` | `OperationResult` | RESTRICT 错误 message 透出「被 N 条规则引用」 |
| `/capture_rule/list` | `CaptureRuleQuery` 平铺 + `page_num`/`page_size` | `{list, total, page_num, page_size}` | 规则行含 `event.type_description` |
| `/capture_rule/upsert` | `CaptureRule` dict 全量 | `OperationResult` | `trigger.source` 前端固定 `'capture'` |
| `/capture_rule/delete` | `{id}` | `OperationResult` | `rule_sink` 级联随删 |
| `/capture_rule/test_match` | `{method, url, status_code}` | `{matched: [rule_id]}` | 后端 `match_capture_rule` 真语义 |
| `/agent_sink/list` | `AgentSinkQuery` 平铺 + `page_num`/`page_size` | `{list(含 ref_count), total, page_num, page_size}` | 行形态（非 code→dict） |
| `/agent_sink/upsert` | `{code, config}`（`config`=`DevinCliSinkConfig`） | `OperationResult` | |
| `/agent_sink/delete` | `{code}` | `OperationResult` | 引用数警告由前端预读，DAO 不拦 |
| `/agent_sink/probe_devin` | `{devin_path}` | `{path, source}` | `path=null` 表未探测到 |
| `/system/pick_directory` | `{title?, default?}` | `{path}`（null=取消） | `QFileDialog.getExistingDirectory` |
| `/system/pick_file` | `{title?, filter?, default?}` | `{path}`（null=取消） | `getOpenFileName`，devin_path 传 `filter='*.exe'` |

handler 均为薄封装：`CaptureDBCache.get(self.work_dir)` 取 DAO 直转参数/返回；错误统一 `_fail(BIZ_*, message)` 由 `defaultInterceptors` 透出。`/system/*` 放通用命名空间与 capture 解耦。

## 5. Qt 侧改动

| 文件 | 改动 |
|---|---|
| `qt_win/capture_config_edit_dialog.py`（新增） | 照 `MitmproxyDataEditDialog` 骨架：`BridgeDispatcher(tag='captureConfig')` + `_REQUEST_HANDLERS`；`registerObject('captureConfig')`；`resolve_webview_url('/apps/configEdit/index.html', '#/capture/rule', ..., tag='captureConfig')`；标题「监控与投递配置」；`Qt.WindowModal`+`show()` |
| `qt_ui/mitmproxy_config_win/win_ui.ui` | +`captureConfigButton`（y=574 底行「确定」左侧，x≈250 w≈170，文案「监控与投递配置…」）→ `pyside6-uic` 重新生成 `win_ui.py` |
| `qt_win/mitmproxy_config_dialog.py` | `add_events` 挂按钮点击：parent=self 创建 `CaptureConfigEditDialog` 并 show |
| `qt_win/app.py::_on_cleanup_done` | webview 弹窗清扫 isinstance 列表加 `CaptureConfigEditDialog`；补 `CaptureDBCache.close_all()`（`MockDBCache` 同款挂点） |

watch 关时按钮也可点（预备配置合法）；不进 EDIT 菜单；无「确定/取消」按钮（管理器语义）。

## 6. web 侧摘要（详见关联文档）

`apps/configEdit`：`/capture` 嵌套路由组挂 `CaptureLayout`（菜单由组内 children `meta.title` 生成），children `eventType`/`rule`/`sink` 三 view；`hooks/useCaptureConfigBridge.ts`（channel key `captureConfig`）+ 各 view `hooks/useCaptureConfigApi.ts`；协议类型 `types/qt/captureConfig.d.ts`。三实体表格 + Modal 表单 + 搜索行 + 服务端分页。

## 7. 影响面

| 位置 | 改动 |
|---|---|
| `lib/db/capture_db.py` | `_rule_rows` 拆列 + 三 Query 过滤构建 + 三对 page/count + `ref_count` 子查询 |
| `app_types/mitmproxy_types.py` | `RuleEvent.type_description` + `CaptureRuleQuery`/`AgentSinkQuery`/`CaptureEventTypeQuery` |
| `lib/capture/rule_match.py` | `_build_payload` description 回落改两字段 |
| `lib/agent_dispatch/devin_cli.py` | `_resolve_devin_path` → 模块级 `resolve_devin_path` |
| `qt_win/capture_config_edit_dialog.py` | 新增弹窗 + handlers |
| `qt_ui/mitmproxy_config_win/win_ui.ui`+`win_ui.py` | 入口按钮 + 重生成 |
| `qt_win/mitmproxy_config_dialog.py` / `qt_win/app.py` | 打开接线 + cleanup 挂点 |
| `tests/` | `test_capture_db.py` 扩（page/ref_count/type_description）；`resolve_devin_path` 单测 |

**零影响**：`schema/capture/v1.sql`（无迁移、无索引）；`list_*` 全量版与装配快照链路；既有桥命名空间；`module/`、`lib/capture` 其余文件。

**跨仓**：桥协议为新增命名空间，web 侧同批配套（本仓先行 handler 就位，web 侧随即实现）。

## 8. 测试与验证

- `pytest`：page/count 各过滤字段（含 `sink_code` EXISTS、`method` json_each、`url_like`）、`ref_count`、`type_description` 读值、创建时间倒序次级稳定序、`resolve_devin_path` 提取后探测链不变；
- `ruff check .` 归零；`.ui` 重生成 diff 仅新增按钮；
- 手测（web 侧落地后联调）：三 tab CRUD、新建判重、词表引用>0 禁删、sink 删除引用警告、规则复制、前往注册丢草稿确认、pick 路径回填、试匹配命中清单、probe_devin 来源展示、inline switch 生效、写操作 toast「重启抓包后生效」、弹窗退出清理。

## 9. 风险与回滚

- `type_description` 拆列与 `_build_payload` 同批改动，无窗口期不一致；若回滚需同批回；
- 弹窗双层 webview 资源占用——单面板单开可接受；
- 三 commit 独立 revert；web 侧独立 commit 便于只回滚前端。

## 10. 实施步骤（逐 commit 暂停确认）

1. `feat(db)`：`type_description` 拆列 + 三 Query + page/count/ref_count + `resolve_devin_path` 提取 + 测试 → **暂停确认**；
2. `feat(qt)`：`CaptureConfigEditDialog` + `_REQUEST_HANDLERS` + 入口按钮 + `.ui` 重生成 + cleanup 挂点 → **暂停确认**；
3. `feat(web)`（web-v3 仓）：`configEdit` 路由/CaptureLayout/三视图/表单/hooks/types → **暂停确认**；
4. `docs`：本方案「实施记录」回填 + README 状态 + CHANGELOG。

## 11. 明确不做

- 词表 `enabled` UI 开放（等真语义批次一并）；
- `agent_sink.code`/`event_type.code` 改名快捷通道；
- 批量操作、导入导出、`capture_event` 浏览页；
- MCP 工具面（DAO 就绪后为薄封装增量）；
- `/system/pick_*` 之外的通用系统能力（剪贴板/通知等后续按需）。

## 12. 实施记录

> 增量追加，不改正文。

### 2026-12-27 实施落地（commit 1~3，逐 commit 暂停确认节奏）

- commit 1 `feat(db)`（`38b004f`）：三 Query TypedDict（`CaptureRuleQuery`/`AgentSinkQuery`/`CaptureEventTypeQuery`）+ 三 `_where` 构建器 + 三对 page/count 方法（`list_rules_page`/`get_rule_count`、`list_event_types_page`/`get_event_type_count`、`list_sinks_page`/`get_sink_count`）；词表/sink page 行附 `ref_count` COUNT 子查询，`ORDER BY created_at DESC, id/code ASC` 稳定序，`sink_code` 走 `rule_sink` EXISTS、`method` 走 `json_each` 值包含；`_rule_rows` 参数化 order/limit/offset + 随行 `created_at`/`updated_at`（`CaptureRule` 类型补两读侧字段）；`DevinCliSink._resolve_devin_path` 提取为模块级 `resolve_devin_path` 并经 `lib/agent_dispatch/__init__.py` 导出；`test_capture_db.py` +8 用例、`test_rule_match.py` +`TestBuildPayloadDescription`。
- commit 2 `feat(qt)`（`6b8c300`）：`qt_win/capture_config_edit_dialog.py` 新增（`BridgeDispatcher(tag='captureConfig')` + 13 个 `_REQUEST_HANDLERS` + `QFileDialog` pick 封装 + `test_match` 参数校验）；`.ui` +`captureConfigPushButton` 后 `pyside6-uic` 重生成（diff 仅新增控件）；`mitmproxy_config_dialog` ctor 加 `app_sever_running_data` 透传 + 按钮接线；`app.py::_on_cleanup_done` 加 `CaptureDBCache.close_all()` 与弹窗清扫挂点。
- commit 3 `feat(web)`（web-v3 仓 `3dc96e2`）：`configEdit` `/capture` 路由组 + `CaptureLayout` + 三视图落地（详见 web 侧方案文档实施记录）。
- 回归：全量 `pytest` exit 0（1 既有 skip）、`ruff check .` 归零、web 侧 `eslint` 0 error / `vite build` 通过；Qt 弹窗 + webview 实机联调 smoke 待人工执行。

## 13. 方案修正

### 2026-12-27 —— `type_description` 拆列方案整体作废（§2 决策表行 / §3.1 / §7 影响面行 / §8 验证点 / §9 风险项）

- 修正点：`event_description` 定稿为**规则自身备注、单一来源**——`list_rules`/`list_rules_page` 读回规则行原值（空即空），payload `description` 不再回落词表释义；`_rule_rows` 的 `capture_event_type` JOIN 一并移除（它仅为 `COALESCE` 存在）；`RuleEvent.type_description` 未落地；`_build_payload` 净零改动。词表 `description` 仅作规范释义文档用途（前端经候选列表 join 取 tooltip），不进投递面；
- 动机：用户拍板「description 本意就是 rule 备注」——消除排查时的双源歧义，数据/存储/投递三层同一来源。

### 2026-12-27 —— `resolve_devin_path` 返回形态（§3.4）

- 修正点：提取后的模块级函数返回 `Tuple[Optional[str], Optional[str]]` = `(path, source)`（`source ∈ 'configured'|'path_env'|None`），而非 §3.4 写的 `Optional[str]`——probe handler 的 `{path, source}` 返回值需要同源，单链返回元组避免探测逻辑写两遍；`DevinCliSink` ctor 取 `[0]`。

### 2026-12-27 —— list handler 参数口径（§4 契约表「Query 平铺」）

- 修正点：前端 list 请求参数为友好短名 `id`/`name`/`code`/`url`/`event_type`/`sink_code`/`method`/`type`/`enabled`/`create_start_time`/`create_end_time`，handler 内部映射到 `*_like` Query 字段（对齐 `/mock_data/list` 先例的短名契约），并非 Query 字段直铺；`enabled` 仅 `bool` 生效（非 bool 不筛选）。

### 2026-12-27 —— `.ui` 控件名与弹窗构造参数（§5 文件表）

- 修正点：入口按钮控件名为 `captureConfigPushButton`（非 `captureConfigButton`）；`MitmproxyConfigEditDialog` ctor 增加 `app_sever_running_data` 透传参数（`resolve_webview_url` 的 `{port}` 模板解析需要），`app.py::open_mitmproxy_config_dialog` 同步补传。

### 2026-12-27 —— `capture_rule.id` → `code` 更名（§3/§4 契约表全部 `id` 口径）

- 修正点：规则标识符字段统一更名为 `code`（`rule_sink.rule_id`→`rule_code`、`CaptureEventPayload.rule_id`→`rule_code`、`CaptureRuleQuery.id_like`→`code_like`，桥参数 `id`→`code`）——与 `event_type.code`/`agent_sink.code` 同口径的手填语义标识，消除与 mock.db「服务端 generate_uuid」`id` 惯例的语义冲突。破坏性桥契约变更，Qt/web 同批发布；schema 直接改 `v1.sql`（未发布窗口，dev 库删重建）。详见 [capture-rule-code-rename-plan](capture-rule-code-rename-plan.md)。

### 2026-12-27 —— `upsert_rule` enabled 缺省语义下沉服务端（§3/§4 契约 upsert 语义行）

- 修正点：`enabled` 出表单（表格操作列启停按钮），upsert 缺省语义改「缺省=不更新」：没传→INSERT 默认 `false`（新建默认停用）/ UPDATE 保留原值——编辑表单不带 enabled 不再误启用。SQL 实现 `COALESCE(?,0)` + `COALESCE(?, capture_rule.enabled)`，详见 [capture-config-db-plan §16-4](capture-config-db-plan.md) 与 web 仓 `rule-form-baseform-changes`。

### 2026-12-31 —— `type_description` 分字段进投递面（上条「词表不进投递面」部分修正）

- 修正点：`event.type_description`（词表释义）以**独立字段**进规则读侧 dict 与 `CaptureEventPayload`，prompt 拆「类型释义/投递备注」两行——与已否决的回落案（单字段 `description` 双来源覆写）形态不同，各字段仍各自单一来源；`_rule_rows` 恢复 `capture_event_type` JOIN 但用 LEFT JOIN（词表行缺失不吞规则）；规则 `event.description` 语义不变（规则级备注）；
- 动机：词表释义是类型稳定语义底座，不投递导致规则备注空时 agent 零上下文；UI 双「描述」label 消歧同批。详见 [capture-event-desc-dispatch-changes](capture-event-desc-dispatch-changes.md)。

### 2026-12-31 —— `/agent_sink/probe_devin` 桥接口下线（§2「附加接口」行 / §4 契约表行 / §8 手测项）

- 修正点：`/agent_sink/probe_devin` 与 sink tab「探测 devin」按钮整体移除——探测可见化职责已由 env 域 devin_path 全局入口承担，devin 专属接口挂通用 sink 命名空间语义错位（sink 类型将扩至非 devin 系）；`resolve_devin_path` 本体保留（装配链在用），`__init__.py` 再导出摘除。破坏性桥契约变更，v0.1.7 未发布窗口 + Qt/web 同批。详见 [capture-probe-devin-removal-changes](capture-probe-devin-removal-changes.md)。

### 2026-12-31 —— code 分实体风格硬约束（写入校验收紧）

- 修正点：`CODE_PATTERN`（`^[a-zA-Z][a-zA-Z0-9_.\-]*$`）拆为 `EVENT_TYPE_CODE_PATTERN`（小写蛇形分段点分层级）+ `ENTITY_CODE_PATTERN`（全大写蛇形）两常量，三校验器分用，`-` 移出字符集——事件类型是订阅分发键值得层级形态约束，规则/sink 实体身份用 `UPPER_SNAKE` 常量感；web 表单 `extraRules` 同纹镜像（新建态注入）。破坏性校验收紧，v0.1.7 未发布窗口内。详见 [capture-code-format-changes](capture-code-format-changes.md)。
