# 方案文档地图

> 本目录为项目方案与实施文档存档，按 版本目录（`v0_x_x/`）与 功能域 两级归置。
> 上层总地图见 [docs/README.md](../README.md)。
> 约定：每篇为唯一权威方案，偏离修正以增量章节追加、不改正文；
> 跨方案的后续变更单开增量文档（`*-changes.md`）。
>
## v0_1_7/

新版本迭代目录，按功能域分设子目录。

### capture/

抓包触发订阅管线：录制/触发归位为 flow 事件源的两个正交消费者开关（record 本质是特殊消费者），内置规则 + 纯内存事件 + mp.Queue 跨进程投递，为后续推送 sinks 前置基建。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [capture-watch-trigger-plan](v0_1_7/capture/capture-watch-trigger-plan.md) | `lib/capture_rule_lib.py`（新增）/ `module/{capture_consumers,request_catch,asyncio_mitmproxy_server}.py` / `qt_win/{app,mitmproxy_config_dialog}.py` / `qt_ui` 两处重生成 / `app_types` / `config/work_file.py` / `tests` | `capture_record`/`capture_watch` 双开关 + `RuleMatchConsumer`（内置规则/cooldown）+ 事件 queue → 主进程 sink（log+徽章）；规则外置/事件表/推送 sinks 后置 | 已实施 |
| [capture-consumers-package-refactor-plan](v0_1_7/capture/capture-consumers-package-refactor-plan.md) | `module/capture_consumers.py`（删）/ `lib/capture/` 包（新增六文件）/ `module/request_catch.py` / 两测试文件 import | 462 行单文件拆为 `lib/capture/` 包：dispatcher/constants 分层 + 三消费者各占一文件，`__init__` re-export 公共面；纯结构重构行为零变化 | 已实施 |
| [capture-rule-lib-merge-plan](v0_1_7/capture/capture-rule-lib-merge-plan.md) | `lib/capture_rule_lib.py`（删）/ `lib/capture/rules.py`（增）/ `lib/capture/{__init__,rule_match}.py` / `module/request_catch.py` / `qt_win/app.py` / `app_types` / 测试归位 | 规则库迁入 `lib/capture/rules.py` 并入公共面，watch 域全部归拢；纯结构重构行为零变化 | 已实施 |
| [capture-agent-sink-plan](v0_1_7/capture/capture-agent-sink-plan.md) | `lib/agent_dispatch/`（新增）/ `app_types` / `config/work_file.py` / `lib/capture/rules.py` / `qt_win/app.py` / `tests` | 首个投递 sink `devin_cli`：`devin -r -p` 注入 Desktop 本地会话（显式 sinks 名单 + per-sink 队列 + session_locked 驻留重试 + 解锁聚合）；webhook/outbox/持久化/GUI 后置 | 待实施 |
| [capture-config-db-plan](v0_1_7/capture/capture-config-db-plan.md) | `schema/{mock,capture}/`（分目录）/ `lib/db/capture_db.py`（新增）/ `lib/{capture,agent_dispatch}/` / `module` / `qt_win` / `qt_ui` / `app_types` / `config/work_file.py` / `tests` | 规则/sink/事件类型词表外置为 `capture.db`（五表范式化 + 严格注册词表 + 硬 FK 引用完整性）+ 规则快照经 share_dict 下传子进程 + `agent_dispatch` 总闸默认关 + 投递脱敏；MCP 工具/编辑 UI/事件表/成本闸后置 | 已落地 |
| [capture-config-ui-plan](v0_1_7/capture/capture-config-ui-plan.md) | `lib/db/capture_db.py`（Query+分页）/ `app_types` / `lib/{capture,agent_dispatch}/` / `qt_win/capture_config_edit_dialog.py`（新增）/ `qt_ui` / `tests` | capture.db 三实体 GUI CRUD：DAO 服务端分页/查询面 + `ref_count` 引用计数 + `resolve_devin_path` 提取 + webview 弹窗 `captureConfig` 桥命名空间（web 侧方案见 web-v3 仓对应目录） | 已实施 |
| [capture-rule-code-rename-plan](v0_1_7/capture/capture-rule-code-rename-plan.md) | `schema/capture/v1.sql` / `lib/db/capture_db.py` / `app_types` / `lib/{capture,agent_dispatch}/` / `qt_win/capture_config_edit_dialog.py` / `tests` / web 仓 `views/captureRule`+协议类型 | `capture_rule.id`→`code`、`rule_sink.rule_id`→`rule_code`、`CaptureEventPayload.rule_id`→`rule_code`：三实体标识符词汇统一（`CODE_PATTERN` 手填语义），消除与 mock.db `generate_uuid` id 惯例的语义冲突；直接改 v1 schema（未发布窗口），破坏性桥契约同批发布 | 已实施 |
| [capture-config-dialog-teardown-plan](v0_1_7/capture/capture-config-dialog-teardown-plan.md) | `qt_win/capture_config_edit_dialog.py` / `qt_win/mitmproxy_config_dialog.py` / `qt_win/app.py` | webview 弹窗假死修复：关 webview 再关配置弹窗主窗口假死——会话中途销毁 `QWebEngineView` 的 GPU/IPC teardown 挂 GUI 线程 → 宿主锚定主窗口 + 隐藏复用（对齐兄弟弹窗生命周期）+ pick_* 回 GUI 线程 + devtools 孤儿窗收编 | 已实施 |
| [capture-config-dialog-modality-changes](v0_1_7/capture/capture-config-dialog-modality-changes.md) | `qt_win/mitmproxy_config_dialog.py` | webview 弹窗 `WindowModal`→`ApplicationModal`：打开期间抓包配置弹窗不可操作（父子锁死等效），弃真父子挂靠（父 exec() 返回即 GC 连坐析构 webview 假死链） | 已实施 |
| [capture-rule-status-list-changes](v0_1_7/capture/capture-rule-status-list-changes.md) | `lib/db/capture_db.py` / `lib/capture/rules.py` / `app_types` / `tests` / web 仓 `captureRule` | `trigger.response_status` 收窄 `List[int]`（空=任意）：修启停回写 `[]` 拒写 + 存量「任意」规则永不命中双 bug（web 同批） | 已实施 |
| [capture-agent-acp-explore-plan](v0_1_7/capture/capture-agent-acp-explore-plan.md) | `explore/devin/`（新增七探针脚本）/ `.gitignore` | `devin acp`（ACP 协议通道）作 watch 投递换代执行体的可行性 spike：锁语义/隔离性/load 续接/权限应答/挂 mock MCP/process-model 八问验证，transcript-first；既有代码零改动，产出结论矩阵再立项 | 已完成 |
| [capture-agent-dispatch-env-plan](v0_1_7/capture/capture-agent-dispatch-env-plan.md) | `config/work_file.py` / `lib/capture/rules.py` / `qt_win/{mitmproxy_config_dialog,app}.py` / `schema/capture/v1.sql` / `lib/db/capture_db.py` / `app_types` / `lib/agent_dispatch/{config,devin_cli}.py` / `tests` + web 仓 `captureSink` | `agent_dispatch` bool→对象域（`enabled`+`devin_path` 全局化）：sink 删 devin_path 列、解析收敛全局→PATH→捆绑位、装配一次注入；未发布窗口破坏性改造零迁移 | 已实施 |
| [capture-devin-path-ui-plan](v0_1_7/capture/capture-devin-path-ui-plan.md) | `qt_ui/mitmproxy_config_win/{win_ui.ui,win_ui.py,mitmproxy_config_win_style.py}` / `qt_win/mitmproxy_config_dialog.py` | env 域 UI 批收口：抓包配置弹窗补 `devin_path` 输入行（label+QLineEdit+选择文件），插行 40px + 按钮行/窗高下移；.ui 编辑→uic 再生成 | 已实施 |
| [capture-devin-path-readonly-changes](v0_1_7/capture/capture-devin-path-readonly-changes.md) | `qt_ui/mitmproxy_config_win/{win_ui.ui,win_ui.py,mitmproxy_config_win_style.py}` / `qt_win/mitmproxy_config_dialog.py` | `devin_path` 输入框只读化：对齐主面板 workdir 范式（禁用态+elide+tooltip 全文），member 存真值，补「清空」按钮回退自动探测 | 已实施 |
| [capture-agent-acp-sink-plan](v0_1_7/capture/capture-agent-acp-sink-plan.md) | `lib/agent_dispatch/{base_sink,acp_client,devin_acp}.py`（新增）/ `lib/agent_dispatch/{devin_cli,config,dispatcher,__init__}.py` / `schema/capture/v1.sql` / `lib/db/capture_db.py` / `app_types` / `qt_win/app.py` / `tests` + web 仓 `captureSink` enum/d.ts | 第二执行体 `devin_acp`：`BaseAgentSink` 提炼（devin_cli 子类化行为零变化）+ acp_client promote + 常驻 `devin acp` 进程 pinned 专用会话（session_id 回写领养）+ acp 子表双 JOIN DAO；后端先行 DB 直插，表单 UI 批后置 | 待实施 |
| [capture-agent-acp-round-session-changes](v0_1_7/capture/capture-agent-acp-round-session-changes.md) | `lib/agent_dispatch/{devin_acp,config}.py` / `qt_win/app.py` / `lib/db/capture_db.py` / `app_types` / `schema/capture/v1.sql` 注释 / `tests` | `devin_acp` 会话语义收窄「轮次级」：`session_id` 空=每抓包轮次自建仅内存（拆 `on_session_created` 回写钩 + `update_sink_session_id`），非空=用户钉住每轮领养；零 schema 迁移 | 待实施 |
| [capture-event-desc-dispatch-changes](v0_1_7/capture/capture-event-desc-dispatch-changes.md) | `lib/db/capture_db.py` / `app_types` / `lib/capture/rule_match.py` / `lib/agent_dispatch/prompt.py` / `tests` + web 仓 `captureConfig.d.ts`/`captureEventType`/`captureRule` | 词表释义以独立字段 `type_description` 进读侧 dict/payload（分字段非回落，各源独立），prompt 拆「类型释义/投递备注」两行；web 双「描述」label 消歧同批 | 已实施 |
| [capture-probe-devin-removal-changes](v0_1_7/capture/capture-probe-devin-removal-changes.md) | `qt_win/capture_config_edit_dialog.py` / `lib/agent_dispatch/__init__.py` / `CHANGELOG.md` + web 仓 `captureSink`/`useCaptureSinkApi`/`captureConfig.d.ts` | `/agent_sink/probe_devin` 桥接口与 sink tab「探测 devin」按钮整体下线：探测可见化已由 env 域 devin_path 全局入口承担，devin 专属接口挂 sink 命名空间错位；`resolve_devin_path` 本体保留 | 已实施 |
| [capture-code-format-changes](v0_1_7/capture/capture-code-format-changes.md) | `lib/db/capture_db.py` / `tests/lib/db/test_capture_db.py` + web 仓 `configEdit` 三表单 | code 分实体风格硬约束：事件类型小写蛇形分段点分层级、规则/sink 全大写蛇形（`CODE_PATTERN` 拆双正则收紧，`-` 移出）；web 表单同纹校验同批 | 已实施 |

### ui/

Qt 控件置灰态可视化与弹窗禁态可达性（共享 QSS 片段 disabled 补齐）。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [ui-disabled-state-plan](v0_1_7/ui/ui-disabled-state-plan.md) | `qt_ui/common_style.py`（7 片段）/ `config/theme.py` / `qt_ui/{mitmproxy_config_win,main_win}` 样式 / `qt_win/mitmproxy_config_dialog.py` | 「投递到 agent」置灰不可辨修复：`CHECK_BOX` 补 disabled 三态（含 `checked:disabled` 调淡橙 `ACCENT_DIM`）+ 禁态原因常驻 hint + SPIN_BOX/COMBO_BOX/TEXT_EDIT/LINE_EDIT/LIST_WIDGET/QLabel 同批补齐；`.ui` 零改动 | 待实施 |

## v0_1_6/

新版本迭代目录，按功能域分设子目录。

### capture/

抓包系统演进：录制管线「传感层 + 消费者」重构（事件溯源式传感器三步走）+ 入口扩展（托管浏览器发射器），上游讨论 `docs/discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md` §2/§3/§7。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [capture-consumer-seam-plan](v0_1_6/capture/capture-consumer-seam-plan.md) | `module/request_catch.py` / `module/capture_consumers.py` / `tests/module/` | 消费者缝抽离（纯重构零行为变化，保留 done() 统一写库）+ 消费者单测，单 commit | 已实施 |
| [capture-micro-batch-plan](v0_1_6/capture/capture-micro-batch-plan.md) | `schema/v7.sql` / `lib/db/*` / `module/capture_consumers.py` / `module/request_catch.py` / `qt_win/app.py` / `app_types` / `tests` | 攒批边抓边存（key_index 会话级去重 + pending 2000 上限 + 同步 flush）+ `capture_session_id` 溯源列，治 done() 崩溃全丢 | 已实施 |
| [capture-managed-browser-plan](v0_1_6/capture/capture-managed-browser-plan.md) | `lib/managed_browser_lib.py`（新增）/ `qt_win/app.py` / `qt_win/mitmproxy_config_dialog.py` / `qt_ui` 两处重生成 / `app_types` / `config/work_file.py` / `tests/lib/` | 托管浏览器发射器：Chrome→Edge 探测 + SPKI pin 免证书 + Job Object 父死陪葬 + 可拆卸重开 + profile 重置；`managed_browser` 开关默认关，数据面零侵入 | 已实施 |
| [capture-managed-browser-kind-changes](v0_1_6/capture/capture-managed-browser-kind-changes.md) | `lib/managed_browser_lib.py` / `qt_win/{app,mitmproxy_config_dialog}.py` / `qt_ui/mitmproxy_config_win` / `app_types` / `config/work_file.py` / `tests/lib/` | 探测档位：`managed_browser_kind`（auto/chrome/edge 严格语义）+ 配置弹窗下拉 + 状态文案显示实际浏览器名，单 commit | 已实施 |

### test-group/

测试组（测试任务）：第 4 优先级层 mock 数据分组 + 一键启用/停用遮蔽。本仓为总体方案与 Qt 侧实施；web 侧见 `mock-api-server-web-v3` 仓对应目录。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [test-group-plan](v0_1_6/test-group/test-group-plan.md) | `schema/v6.sql` / `lib/db/*` / `module/mock_server.py` / `lib/server_lib.py` / `qt_win` / `app_types` | 组 CRUD + 原子启用 + 拷入组 + 双层遮蔽匹配 + 过滤修正，三步确认制 | 已实施 |
| [test-group-page-query-plan](v0_1_6/test-group/test-group-page-query-plan.md) | `lib/db/test_group.py` / `app_types` / `qt_win` / `QT_BRIDGE.md` / `tests` | `/test_group/page` 分页筛选 + `/test_group/enabled` 启用组摘要，纯增量桥方法 | 已实施 |
| [test-group-detail-order-changes](v0_1_6/test-group/test-group-detail-order-changes.md) | `lib/db/mock_db.py` / `tests` | 组详情 items 改 `created_at/id` 倒序（匹配语义不变），单 commit | 已实施 |
| [test-group-create-api-changes](v0_1_6/test-group/test-group-create-api-changes.md) | `app_types` / `qt_win` / `QT_BRIDGE.md` / `tests` | 新增 `/test_group/create_api` 手工创建组内 api 条目 + `/mock_data/create` 注入收紧，单 commit | 已实施 |

### webview/

内嵌 webview 弹窗（dataManager / configEdit）页面加载与调试链路。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [webview-base-url-plan](v0_1_6/webview/webview-base-url-plan.md) | `app_env.py` / `lib/webview_lib.py` / `qt_win` 两弹窗 / `QT_BRIDGE.md` / `tests` | base url 模板常量（`{port}` 占位）+ `resolve_webview_url` 单点解析，dev server 联调改单行常量，单 commit | 已实施 |

### data-manager/

dataManager webview 弹窗配套桥接/查询演进：列表筛选能力向 DB 查询层的协议化扩展。web 侧 UI 方案见 `mock-api-server-web-v3` 仓对应目录。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [data-manager-id-query-plan](v0_1_6/data-manager/data-manager-id-query-plan.md) | `lib/db/{api_data,test_group}.py` / `app_types` / `qt_win` / `QT_BRIDGE.md` / `tests` | `/mock_data/list`、`/mock_data/batch_delete`、`/test_group/page` 三协议增量 `id` 精确匹配参数（web 侧同批发布） | 已实施 |

### mcp/

MCP 服务的 agent 引导体系：入库文档集（`appServer/static/docs/mcp/`，APP_SERVER 静态路由可达）+ instructions/docstring/`get_mock_guide` 三层引导，治「agent 不懂命中机制乱造数据甚至逆向 exe」。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [mcp-agent-guide-plan](v0_1_6/mcp/mcp-agent-guide-plan.md) | `appServer/static/docs/mcp/`（新增）/ `module/mcp_server.py` / `app_env.py` / `app_types` / `qt_win/app.py` / `.gitignore` / `tests` | 5 篇机制/配方文档 + `get_mock_guide`（url/file_path/content 三通道）+ instructions 注入 + docstring 机制摘要 + `requires_restart`，防篡改走提示词约束 | 已实施 |
| [mcp-test-group-tools-plan](v0_1_6/mcp/mcp-test-group-tools-plan.md) | `module/mcp_server.py` / `app_types/db_types.py` / `appServer/static/docs/mcp/` / `tests` | 测试组 MCP 工具面：组管理 9 工具 + `create_mock_api`/`list_mock_apis` 各 1 参数扩展 + `TEST_GROUPS.md` 文档（收口 test-group-plan §11 缓办项），单 commit | 已实施 |
| [mcp-mock-assets-plan](v0_1_6/mcp/mcp-mock-assets-plan.md) | `module/mcp_server.py` / `appServer/static/docs/mcp/` / `tests` | 静态资源造数 grounding：只读工具 `list_mock_assets`（work_dir/static 清单 + 127.0.0.1/LAN 双口径 URL）+ instructions/docstring/docs 引导，治 agent 编造不可达图/视频外链，单 commit | 已实施 |
| [mcp-workdir-lock-plan](v0_1_6/mcp/mcp-workdir-lock-plan.md) | `qt_win/app.py` | MCP 运行期锁「更换工作目录」+ 四槽禁用态并集聚合（修多源并存使能泄漏），单 commit | 已实施 |
| [mcp-empty-db-grounding-plan](v0_1_6/mcp/mcp-empty-db-grounding-plan.md) | `appServer/static/docs/mcp/` / `module/mcp_server.py` / `tests` | 空库 grounding：透传语义硬声明（无信封）+ CRUD_GUIDE §10 契约来源 SOP + instructions/docstring 同步，治 agent 空库无参考逆向 exe，单 commit | 已实施 |

### main-win/

主面板服务按钮跨服务禁用矩阵：mock/抓包/MCP 三服务启停按钮的互斥与使能聚合。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [main-win-service-button-lock-plan](v0_1_6/main-win/main-win-service-button-lock-plan.md) | `qt_win/app.py` | 三服务按钮使能聚合到 `_service_enabled` 单源矩阵（修 mock+MCP 并存时 catchServerButton 使能泄漏），单 commit | 已实施 |
| [main-win-menu-item-key-plan](v0_1_6/main-win/main-win-menu-item-key-plan.md) | `app_types` / `config/menu/*` / `lib/app_lib.py` / `qt_win/app.py` | 菜单项 label/key 分离：`MenuItem` 常量 + action 回调直挂（去文本反查分发）+ `setData` 承载禁用匹配 key，单 commit | 已实施 |

## v0_1_5/

当前版本工作目录，按功能域分设子目录。

### bugfix/

评审「§8 明确的 bug」逐项修复方案存档。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [download-log-success-flag-plan](v0_1_5/bugfix/download-log-success-flag-plan.md) | `lib/download_lib.py` | 下载失败日志 `success:True` 修正 + 日志块收敛 + `.part` 原子写 + compress 拆 try，单 commit | 已实施 |
| [schema-migration-transaction-plan](v0_1_5/bugfix/schema-migration-transaction-plan.md) | `lib/db/*` | 迁移包事务 + ALTER 幂等化（`_column_exists` 守卫），含 v≤2 老库预建表撞列修复，单 commit | 已实施 |
| [mitmproxy-start-failure-running-plan](v0_1_5/bugfix/mitmproxy-start-failure-running-plan.md) | `qt_win/app.py` / `module/asyncio_mitmproxy_server.py` | ready/死亡双通道轮询 + 失败 terminate 清理 + 异常兜底防 START_WAIT 卡死，单 commit | 已实施 |
| [process-daemon-true-plan](v0_1_5/bugfix/process-daemon-true-plan.md) | `qt_win/app.py` / `module/*` 三处 Process / `CODE_RULES.md` | 三处子进程补 `daemon=True` 落实规则 + daemon 禁孙进程约束写清，单 commit | 已实施 |
| [port-dual-address-check-plan](v0_1_5/bugfix/port-dual-address-check-plan.md) | `lib/utils_lib.py` / `qt_win/app.py` 三处 / `module/app_server.py` | 端口探测精确匹配漏 127.0.0.1 占坑（回环静默劫持）→ `is_local_port_occupied` 通配+回环双地址族单扫描，app_server 顺手统一，单 commit | 已实施 |

### cleanup/

死代码清理：backup_lib/file_lib/hash_lib 删除、`BACKUP_DIR` 摘除、`white_` 命名修正与散件清理。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [dead-code-cleanup-plan](v0_1_5/cleanup/dead-code-cleanup-plan.md) | `lib/` 死代码 / `config/work_file.py` / 命名修正 | 三文件删除 + BACKUP_DIR 摘除 + 命名与散件，单 commit | 已实施 |

### dependency/

依赖管理整改：`requirements.txt` 单源化 → uv 迁移两步走。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [dependency-management-plan](v0_1_5/dependency/dependency-management-plan.md) | 全项目依赖配置 | Step 1 requirements.txt 单源化（`5b4dc12`）；Step 2 uv + pyproject.toml 迁移（`fc26535`） | 已完成 |

### engineering/

工程文件补齐：`.gitignore` 重写、LICENSE、CHANGELOG、ruff 配置、editorconfig 等。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [engineering-files-plan](v0_1_5/engineering/engineering-files-plan.md) | 仓库工程文件 | 9 项改动 + lint 基线清理，两 commit 拆分 | 已完成 |
| [pytest-baseline-plan](v0_1_5/engineering/pytest-baseline-plan.md) | 新增 `tests/`（镜像源码结构）/ `pyproject.toml` / `AGENTS.md` | 测试基线：基建 + 首批 ~90 例（T1 纯逻辑/T2 DB/T3 边界），不含 CI，两 commit 拆分 | 已实施 |

### logging/

日志统一：分域 logger、error_catch 堆栈、print 迁移、-w 打包态防御。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [logging-unification-plan](v0_1_5/logging/logging-unification-plan.md) | `lib/logger_lib` / `decorate` / 运行时 print | 基建加固 + 全量迁移，两 commit 拆分 | 已完成 |
| [multiprocess-logging-queue-plan](v0_1_5/logging/multiprocess-logging-queue-plan.md) | `lib/logger_lib` 重构 / 四 spawn 点 + 子进程入口 / `main.py` / `_cleanup_in_thread` | 多进程共写 app.log 轮转死锁 → QueueHandler + QueueListener 单写进程，格式加 processName，单 commit | 已实施 |

### pyside6/

Qt 客户端升级：PyQt5（QtWebEngine 5.15.2 / Chromium 83）→ PySide6（Qt 6.10 / Chromium 134）。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [pyside6-migration-plan](v0_1_5/pyside6/pyside6-migration-plan.md) | Qt 客户端全量 | 依赖换绑 + 17 文件手改 + 8 个 win_ui.py 重生成，含回归矩阵与回滚策略 | 已实施 |

### qt-bridge/

Qt Bridge 协议信封与分发层统一：信封 `status_code` 单层收敛（DB 删 `success`、MCP 边界派生）、`BridgeDispatcher` 分发器抽离、`BizError` 业务异常；修复前端失败弹成功 bug。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [qt-bridge-refactor-plan](v0_1_5/qt-bridge/qt-bridge-refactor-plan.md) | `lib/bridge_lib.py` / `lib/db/*` / `module/mcp_server` / `qt_win` 两弹窗 / 前端两文件 | 两阶段实施（信封收敛 → 分发层抽离），含风险与验收 | 已实施 |
| [bridge-dispatcher-worker-queue-plan](v0_1_5/qt-bridge/bridge-dispatcher-worker-queue-plan.md) | `lib/bridge_lib.py` / `qt_win` 两弹窗 / `QT_BRIDGE.md` | 无界 thread-per-message → 单 worker FIFO 队列（有界 512、shutdown 排空、回包守卫），refactor §5.5 TODO 收口，单 commit | 已实施 |

### refactor/

结构重构：在不改变外部行为的前提下收敛内部组织。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [static-asset-downloader-plan](v0_1_5/refactor/static-asset-downloader-plan.md) | `lib/download_lib.py` | 下载执行簇封装 `StaticAssetDownloader`（实例化类、session 注入留点），薄入口兼容 + 单 commit | 已实施 |
| [mock-api-load-plan](v0_1_5/refactor/mock-api-load-plan.md) | `lib/app_lib.py` / `lib/db/*` / `app_types/db_types.py` / `config/enum/SERVER.py` / `module/mock_server.py` | 三次类型查询合一（`api_types` IN 白名单 + 稳定排序）+ `create_api_map` 变体 N+1 消除（批量轻量元数据 + 降级），单 commit | 已实施 |

### security/

安全面收敛：app_server 收 `127.0.0.1`、`/system/shutdown` POST + 回环校验、LAN 暴露面文档。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [security-hardening-plan](v0_1_5/security/security-hardening-plan.md) | `module/app_server` / `module/mock_server` / `lib/server_lib` / `qt_win/app.py` / `README.md` | 绑定收敛最小集 + shutdown 加固，单 commit | 已实施 |

### desktop-pet/

桌宠模式：主面板点 X 切换桌面悬浮小球，双击恢复，右键菜单承载快捷操作与退出。

| 文档 | 范围 | 说明 | 状态 |
|---|---|---|---|
| [desktop-pet-basic-plan](v0_1_5/desktop-pet/desktop-pet-basic-plan.md) | `main.py` / `qt_win/app.py` / `config/menu/FILE.py` / 新增 `qt_win/desktop_pet.py` | 最小闭环：X 切桌宠 ↔ 右键菜单恢复 + 文件菜单/桌宠菜单双退出入口 + 透明区点穿验证，单 commit | 已实施 |
| [desktop-pet-live2d-plan](v0_1_5/desktop-pet/desktop-pet-live2d-plan.md) | `qt_win/pet_shell.py` / `qt_win/live2d_pet.py` 新增 + `app.py`/`app_env.py`/`build.py`/`assets` 改动 | Live2D 渲染层接入：两阶段（spike 四验证 → mixin 交互层 + 双渲染窗口 + 降级球），单 commit | 已实施 |
| [desktop-pet-service-menu-plan](v0_1_5/desktop-pet/desktop-pet-service-menu-plan.md) | `qt_win/pet_shell.py` / `qt_win/app.py` | 桌宠右键菜单注入三服务启停快捷项：on_build_menu 钩子 + 跨服务禁用矩阵等价复刻 + 状态点图标，单 commit | 已实施 |
| [desktop-pet-tray-plan](v0_1_5/desktop-pet/desktop-pet-tray-plan.md) | `qt_win/pet_shell.py` / `qt_win/app.py` | 桌宠模式系统托盘：pet 模式显示/隐藏 + 服务菜单复用 + 强制退出兜底 + 幽灵图标防护，单 commit | 已实施 |
| [desktop-pet-model-config-plan](v0_1_5/desktop-pet/desktop-pet-model-config-plan.md) | `lib/pet_lib.py` / `qt_win/live2d_pet.py` / `qt_win/app.py` | Live2D 模型外置配置：`system/pet_model.json` 六字段（路径/尺寸/动作组/命中区），打包产物可换模型，单 commit | 已实施 |
| [desktop-pet-model-config-changes](v0_1_5/desktop-pet/desktop-pet-model-config-changes.md) | `config/work_file.py` / `build.py` / `app_env.py` / `qt_win/app.py` / `assets/live2d→pets` | 模型外置化变更（beta 收敛）：不打包内嵌模型、删三层兜底→无模型即图标球、`pets/` 挂 WORK_DIR_DICT 自动创建、相对路径以 work_dir 为基，单 commit | 已实施 |
| [packaging-numpy-noise-plan](v0_1_5/desktop-pet/packaging-numpy-noise-plan.md) | `build.py` / `lib/logger_lib.py` | 打包降噪：exclude numpy（live2d-py 声明但运行时未用，C 扩展 DLL 收集不全报长文）+ OpenGL logger 静音残余告警，单 commit | 已实施 |

### ui/

| 文档 | 涉及文件 | 说明 | 状态 |
|---|---|---|---|
| [main-win-warm-restyle-plan](v0_1_5/ui/main-win-warm-restyle-plan.md) | `qt_ui/main_win/win_ui.ui` / `main_win_style.py` / `qt_win/app.py` | 主面板暖调美化与布局重排：档 A 样式层级 + 档 B 绝对定位→QVBoxLayout 三卡片重排、QMainWindow 根部件类型修正，两 commit | 已实施 |
| [theme-palette-plan](v0_1_5/ui/theme-palette-plan.md) | `config/theme.py`（新增）/ `qt_ui` 两样式文件 / `qt_win` 五处 / `lib` 两处 | 主题色值单源化：PALETTE + `c()/qc()/qss()` 三出口，QSS `$TOKEN` 渲染，内联样式与 QColor 字面量归拢，单 commit | 已实施 |
| [message-box-restyle-plan](v0_1_5/ui/message-box-restyle-plan.md) | `qt_ui/common_style.py` / `main.py` / `qt_ui/message_box.py`（新增）/ 7 调用点文件 | 消息弹窗暖调统一：app 级 `MESSAGE_BOX` 片段打底 + `msg_*` helper（自绘图标/中文按钮）替换全量静态调用，单 commit | 已实施 |

## 历史方案存档

### v0_1_3/

| 文档 | 说明 | 状态 |
|---|---|---|
| [static-file-handler-method-map](v0_1_3/static-file-handler-method-map.md) | StaticFileHandler 方法职责图（direct / throttled 双路径、Range / 缓存协议细节） | 现行实现说明 |

### v0_1_0/

SQLite 重构（JSON 文件存储 → `mock.db`）方案与任务拆解存档。

| 文档 | 说明 | 状态 |
|---|---|---|
| [sqlite-refactor-plan](v0_1_0/sqlite-refactor-plan.md) | 总体方案：表设计、MockDB 数据访问层、迁移策略 | 已落地 |
| [task/README](v0_1_0/task/README.md) | 原子子任务地图（task-01 ~ task-10）、实施顺序与依赖关系 | 已落地 |
| [task-01 ~ task-10](v0_1_0/task/) | 各子任务执行文档（自包含，按 task/README 顺序执行） | 已落地 |

## 新文档归置约定

- 新功能方案按功能域入对应子目录；新功能域先在本文件登记再建目录。
- 文件名带功能前缀（如 `mock-server-*.md`），与目录同名属预期，便于全文检索识别。
- 跨方案变更单开 `*-changes.md` 增量文档，不改正文。
- plan 文档除实施方案本身外，须含「实施记录」「方案修正」栏目，记录实际落地情况与偏离修正（增量章节追加，不改正文）。
- 文档方案的落地执行不自动 git commit，由人确认后提交。
- 版本存档目录（`v0_x_x/`）为历史冻结内容，不再变更；现行方案以功能域目录为准。
