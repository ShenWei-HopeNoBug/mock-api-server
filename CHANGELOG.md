# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 规范。

> v0.1.5 之前的记录由 git 提交历史与 `dist/` 产物目录回填，仅记要点。

## [Unreleased]

### Added

- 监控与投递配置 GUI 面板：抓包配置弹窗新增「监控与投递配置…」入口，webview 弹窗 `CaptureConfigEditDialog` 三 tab 管理 `capture.db`（事件类型词表/触发规则/投递 sink）——`CaptureDB` 读面扩 Query TypedDict + page/count 分页契约 + `ref_count` 引用计数子查询；新增 `captureConfig` 桥命名空间（三实体 CRUD + `test_match` 试匹配 + `probe_devin` 探测 + `/system/pick_*` 路径选择）；词表引用>0 禁删、sink 引用警告、规则复制、标识符编辑态只读；写操作提示重启抓包后生效（快照语义）；web 侧 `mock-api-server-web-v3` 仓 `configEdit` `/capture` 路由组配套（含 `resolve_devin_path` 模块级提取供 sink/probe 同链）
- 抓包事件 agent 投递（`devin_cli` sink）：watch 命中事件按规则 `dispatch.sinks` 名单经 `devin -r <session_id> -p` 注入 Devin Desktop 本地会话；`lib/agent_dispatch` 新包（per-sink 队列 + worker 串行投递，`session_locked` 队首驻留退避重试、驻留期聚合 digest 补灌，`devin_path` 三级探测，sink 集存 `capture.db`）
- MCP agent 引导体系：`appServer/static/docs/mcp/` 入库文档集（索引/命中机制/CRUD 配方/变体/生命周期 5 篇）+ `get_mock_guide` 工具（url/file_path/content 三通道）+ initialize `instructions` 注入 + 工具 docstring 机制摘要 + mutation 返回 `requires_restart` 标记
- 测试组 MCP 工具面：`list/get/create/update/delete/enable/disable` 测试组、`get_enabled_test_group` 探针、`copy_api_to_test_group`，`create_mock_api` 新增 `group_id`（组内直建，悬空组拒绝）、`list_mock_apis` 新增 `group_id` 过滤；文档集 +`TEST_GROUPS.md`
- 静态资源造数引导：`list_mock_assets` 工具分页列出 `work_dir/static` 可用文件与现成 URL（默认 `127.0.0.1`，`use_lan_ip` 切局域网；`kind`/`name_like` 过滤、mtime 倒序），instructions/CRUD_GUIDE 配套引导防编造不可达图/视频外链
- 空库造数 grounding：文档集声明 `response` 原样透传为 HTTP 响应体（mock 层无信封包装）、`CRUD_GUIDE` 新增 §10 响应契约来源 SOP（MITMPROXY 抓包记录优先 → 空库常态 → 索要真实样例/声明假设）与端到端对照样例，instructions/docstring 同步，防 agent 空库无参考时逆向安装目录
- 工程文件补齐：MIT `LICENSE`、`CHANGELOG.md`、`.editorconfig`、`.python-version`
- `pyproject.toml` 补充 `readme`/`license`/`authors` 元数据与 ruff lint 配置（`E4,E7,E9,F,I` 保守规则集）

### Changed

- `devin_acp` sink 会话语义收窄为「轮次级」：`session_id` 空值由「首事件 `session/new` 自建并回写 DB 永久领养」改为「每抓包轮次自建、仅内存持有」——一轮抓包对应一个 devin 会话（任务边界），跨轮必新；`session_id` 非空仍每轮 `session/load` 领养（手动配置的钉住逃生口不变）；拆除 `on_session_created` 回写钩链路与 DAO `update_sink_session_id`。注意已回写过 session_id 的存量库会按「钉住」语义领养，切新语义需手动清列
- watch 规则/agent sink 配置外置为 per-workdir `capture.db`（`data/capture.db`，五表：`capture_rule`/`rule_sink`/`agent_sink`/`agent_sink_devin_cli`/`capture_event_type` 事件类型词表严格注册）；`BUILTIN_WATCH_RULES`/`BUILTIN_AGENT_SINKS`/`AGENT_DISPATCH_ENABLED` 常量删除，规则快照由主进程读库经 `share_dict` 下传子进程（子进程零 DB 接触）；新增 `agent_dispatch` 投递总闸（默认关，抓包配置弹窗复选框）；watch 事件 `params`/`resp_excerpt` 进载荷前敏感键脱敏（`***`）；watch 事件 queue 加上限 1000、`response_status` 谓词收窄 `int|int[]`（`'Nxx'` 形态下线）；`schema/` 包按库分目录（`schema/mock`/`schema/capture`）
- `.gitignore` 收窄 `/appServer/*` 为仅忽略 `static/web`、`static/web-v3` 产物目录：`static/docs/mcp/` agent 文档源转正入库
- `.gitignore` 重写：移除 JS 模板残留，补齐 `.venv`、`*.pyc`、`.ruff_cache`、`.pytest_cache`、`mockServer.*.spec` 等 Python 产物忽略项
- `README.md` 补充开发工作流命令一览
- 日志统一：运行时 `print` 全部迁移至分域 logger（APP/MOCK/STATIC/CATCH/MCP/APPSRV/DB/DOWNLOAD），`error_catch` 记录完整堆栈，werkzeug access 日志降级
- 安全面收敛：`app_server` 绑定地址由 `0.0.0.0` 收敛至 `127.0.0.1`；`/system/shutdown` 改为 `POST` 并仅接受本机回环来源；两服务系统路由收敛为 `register_system_routes` 共享注册
- `README.md` 新增「网络暴露面」节，说明各服务绑定地址与 LAN 可达范围
- `white_download_log`/`white_log` 拼写修正为 `write_download_log`/`write_log`
- `app-icon.png` 移至 `tools/`（作为 `ico_transform.py` 输入源）
- 清理 `lib/file_lib.py`/`lib/hash_lib.py` 尾部 `__main__` 测试代码

### Removed

- 死代码清理：删除 `lib/backup_lib.py`；工作目录不再创建 `server/backup/`；删除未使用的 `STATIC_MATCH_CACHE_LIMIT` 常量与 `_is_video` 方法

### Fixed

- 修复触发规则「启用/禁用」整行回写被 `trigger.response_status` 校验拒绝（`[]` 须为 int 或非空 int 数组）的问题，并修复存量「任意状态」规则永不命中的隐患：`response_status` 谓词收窄为 int 数组（缺省/空 = 任意），存储 `'[]'` ⇄ 桥传输 `[]` ⇄ 写入 `[]` 统一单形态，标量 int 形态下线拒写（web 侧表单恒发数组，同批发布）；注意存量空条件规则启用后将开始真实命中/投递
- 修复 MCP 工具 `Optional[str]` JSON 内容参数（`update_mock_api` 的 response/params、`update_response_variant` 的 response、list 类 `*_like` 模糊词）被 SDK `pre_parse_json` 预解析成 dict/list 后遭 pydantic 校验拒绝的问题：参数注解改为 `Union[str, dict, list]`，函数体统一 `_jsonish_str` 还原为 JSON 字符串，字符串与对象两种输入均可用
- 修复 PyInstaller `-w` 打包态下 `print()` 与 `StreamHandler` 因 `sys.stdout`/`sys.stderr` 为 `None` 崩溃的隐患
- 修复「监控与投递配置」webview 弹窗打开期间抓包配置弹窗仍可操作的问题：弹窗模态 `WindowModal`→`ApplicationModal`，打开期间全应用顶层窗禁输入（父子锁死等效，webview 生命周期托管不变）

## [0.1.5] - 2026-10-31

### Added

- `PROJECT_REVIEW_REPORT.md` 项目评审报告留档
- `docs/README.md` 文档地图与归置规范；`docs/v0_1_5/` 方案文档体系

### Changed

- 依赖管理迁移至 `uv` + `pyproject.toml` + `uv.lock`，移除 `requirements*.txt`、`package.txt`、`gen_requirements.py`
- 版本号单源化：`config/globals.py` 改由 `tomllib` 读取 `pyproject.toml`
- `.gitattributes` 统一文本 LF 行尾

## [0.1.4] - 2026-10-08

### Changed

- 代理/下载配置界面优化，异常 catch 处理抽象，协议处理完善

## [0.1.3] - 2026-09-06

### Added

- 静态资源限速体系：令牌桶、漏桶、Sliding Window、Progressive Delay、Random Jitter 策略
- 响应变体唯一启用支持

### Changed

- SQLite 存储重构：mock 数据由 JSON 文件迁入 `mock.db`（schema 版本化管理）
- Python 升级至 3.13.15，依赖包版本同步调整

### Fixed

- 视频全量下载失败问题修复

## [0.0.5] - 2026-07-08

### Changed

- 编辑 mock 数据的 webview 页面替换为 web-v3 版本

## [0.0.3] - 2025-05-04

### Added

- 早期版本：PyQt5 GUI + Flask 本地 mock 服务，mock 数据管理与代理抓包基础能力
