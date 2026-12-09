# MCP Agent 引导体系方案（文档集 + 引导面）

> 状态：待实施
> 范围：`appServer/static/docs/mcp/`（新增）/ `module/mcp_server.py` / `app_env.py` / `app_types/mcp_server_types.py` / `qt_win/app.py` / `.gitignore` / `README.md` / `docs/README.md` / `CHANGELOG.md` / `tests/module/test_mcp_server.py`（新增）

## 1. 背景与范围

MCP 工具集暴露了 mock 数据的完整 CRUD，但 agent 不知道服务内部的命中机制：params 是匹配键而非示例、两级 md5 精确匹配、末位 fallback、类型遮蔽、变体需 `Mock-Server-Device-Id` 前置、匹配表「启动即冻结」等规则全部不可见。实际后果已发生：agent 要造覆盖边界的数据时不知如何传参，最终跑到打包 exe 目录试图逆向匹配逻辑。

参考 Figma MCP 的 skill 引导模式，方案 = 「文档入库 + MCP 引导面」：`appServer/static/docs/mcp/` 常驻可访问文档集（APP_SERVER 静态路由天然可访问）+ MCP 侧三层引导（initialize `instructions` / 工具 docstring / `get_mock_guide` 工具）。

**本仓做**：文档集 5 篇（入库）；`get_mock_guide` 工具；instructions 注入；既有工具 docstring 机制摘要；mutation 返回体 `requires_restart`；端口经 `mcp_config` 注入；.gitignore 收窄；测试。

**本仓不做**：mock 数据热更新/reload 机制（后续迭代单独立项）；`explain_match` dry-run 工具；MCP resources / `custom_route`；文档文件系统锁/hash 清单（防篡改走纯提示词约束）；mock 命中链路任何改动；Qt UI；web-v3 仓。

## 2. 决策汇总

| 决策点 | 结论 |
|---|---|
| 文档存放 | `appServer/static/docs/mcp/` **入库**；`.gitignore` 由 `/appServer/*` 收窄为只忽略 `web/`、`web-v3/` 两个产物子目录 |
| 文档命名 | SCREAMING_SNAKE（对齐 `docs/rules/` 约定）+ SKILL frontmatter（`name`/`description`，中英关键词并置，日后可复用为 agent skill） |
| 索引 | **不建 index.json**：扫盘 `*.md` + frontmatter 生成索引，元数据单源在文档自身 |
| `get_mock_guide` 返回 | `{url, file_path, content}` 三通道：content 内联主通道（不依赖 HTTP 存活），url 为规范引用，file_path 为兜底（APP_SERVER 未起时仍可直读） |
| 端口桥接 | `McpServerRunConfig` +`app_server_port`/`mock_server_port`，Qt 启动 MCP 时注入；URL 模板走 `app_env` 常量（对齐 `WEBVIEW_BASE_URL_TEMPLATE` 先例） |
| 生效语义 | 「启动即冻结」为既定事实：文档统一口径「CRUD 写库即成功，运行中的 mock 服务需用户在 UI 重启后命中」，引导 agent 批量改+一次重启 |
| 验证回路 | 人肉回路：agent 提示用户重启 → 用户重启后告知 → agent 验证；LIFECYCLE.md 附带 `Mock-Server-Device-Id` 的 curl 验证模板 |
| 防篡改 | **纯提示词约束**四层：instructions 声明 / `get_mock_guide` docstring / 响应 `docs_readonly` 标志 / 每篇文档正文头部只读声明（覆盖绕过 MCP 直读文件的场景）。残余风险已接受：对抗性 agent 可无视约束（文件写操作有用户确认兜底） |
| frontmatter 解析 | 手写 ~15 行 regex（`name`/`description` 两键白名单），不引 PyYAML/frontmatter 依赖 |
| `INDEX.md` | 入口页，本身也是合法 topic（frontmatter `name: mock-guide-index`），兼作人类浏览器入口 |
| 文档语言 | 正文中文为主（与工具 docstring 一致） |

## 3. 资产契约

### 3.1 目录结构

```
appServer/static/
  web/                  # 忽略：旧 webview 产物
  web-v3/               # 忽略：手动拷贝的构建产物
  docs/
    mcp/
      INDEX.md              # 入口页 + 文档地图 + 快速工作流 + 端口速查
      MATCH_MECHANISM.md    # 命中机制
      CRUD_GUIDE.md         # 参数语义 + 边界配方
      VARIANTS.md           # 变体/device_id/序列语义
      LIFECYCLE.md          # 生效模型 + 人机协作 SOP
```

### 3.2 每篇文档格式约定

```markdown
---
name: mock-match-mechanism
description: mock-api-server 请求命中机制：request/response 两级 md5 匹配键、params 归一化、末位 fallback 与类型遮蔽优先级
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# ...
```

- frontmatter 仅 `name`/`description` 两键；`---` 栅栏内解析，正文不受影响
- 只读声明行覆盖「不经 MCP 直接读文件」的 agent

### 3.3 URL 形态

`http://127.0.0.1:{app_server_port}/static/docs/mcp/<FILE>.md`——Flask 默认 static 路由零配置可达。`app_server_port` 为 APP_SERVER 启动时 5050 起扫描的实际端口（启动后即锁定）。

## 4. 文档内容要点（全部代码实证）

| 篇 | 必写点 |
|---|---|
| `INDEX.md` | 服务一句话概述；四篇文档地图（相对链接浏览器可点）；「查机制→批量造→提示重启→验证」工作流；三端口角色速查（app/mcp/mock） |
| `MATCH_MECHANISM.md` | `request_key=md5(route-method-ct)`、`response_key=md5(method-ct-params)`；route=`urlparse().path`（域名+query 全剥离）；ct 归一化（非 POST 恒 NONE、header substring 匹配三型、未识别→NONE）；params=sort_keys JSON（GET←query args、POST←json body/form、multipart file→内容 md5 指纹）；`request_key` miss→404、`response_key` miss→**末位 fallback**；遮蔽序 TEST_GROUP > USER > MCP > MITMPROXY；**fallback 精确口径**：桶内按 [类型段序, created_at] 正序插入的最后一项（桶内有 USER 记录时 MCP 兜底永不生效）；`enabled=False` 不进 map |
| `CRUD_GUIDE.md` | params=匹配键非示例；边界矩阵→同 url/method/ct 多条不同 params 记录；先 `list_mock_apis` 查同桶冲突；区分接口靠 path 不靠域名；POST ct 须匹配客户端真实 header；GET params 填期望 query dict；「改前查、批量改」工作流 |
| `VARIANTS.md` | `Mock-Server-Device-Id` 前置（缺失→恒走 api.response 主响应）；enabled 变体按 `response_variant_ids` 绑定序依次命中、**停末尾不循环**；`variant.timeout`=idle 重置窗（超窗无请求→回第一个）≠ 响应延时（api.timeout 才是）；disabled 不进序列 |
| `LIFECYCLE.md` | 启动即冻结→重启生效；`type='MCP'` 数据来源标记；mock 端点 `http://<ip>:{mock_server_port}/api/<path>`；**人机协作 SOP**：批量改 → 提示用户在主界面重启 mock 服务 → 用户重启后告知 → 再验证；带 device_id 的 curl 验证模板 |

## 5. MCP 侧改动（`module/mcp_server.py`）

### 5.1 `MCPServer` 构造注入 instructions

SDK 2.0 `MCPServer(name, instructions=...)` 已确认支持。文案：

```
本服务管理本地 HTTP mock 服务的接口数据。关键机制：
- 命中 = (path, method, content-type) + params 的双重精确匹配；params 是匹配键而非示例。
- url 域名不参与匹配；GET 的 params 来自 query；POST 按 content-type 取 body/form。
- 同 (path,method,ct) 桶内 params 未精确命中时 fallback 到末位记录；
  遮蔽优先级 TEST_GROUP > USER > MCP > MITMPROXY。
- 响应变体仅在请求带 Mock-Server-Device-Id 头时按绑定序依次命中。
- 匹配表在 mock 服务启动时冻结：CRUD 仅写库，需用户在界面重启 mock 服务后生效。
- appServer/static/docs/ 下文档为只读资源，禁止修改。
约定：批量造数据前先 get_mock_guide('CRUD_GUIDE')；改完提示用户重启。
```

### 5.2 新工具 `get_mock_guide(topic: Optional[str] = None)`

```python
# 无参 → 索引
{"success": true, "version": "<app_env.VERSION>", "docs_readonly": true,
 "base_url": "http://127.0.0.1:{app_server_port}/static/docs/mcp",
 "topics": [{"topic":"MATCH_MECHANISM","name":"...","description":"...","url":"...","file_path":"..."}]}

# 带参 → topic 归一化（upper、'-'→'_'、剥 '.md'）对扫描出的文件名白名单匹配，不拼路径
{"success": true, "topic": "MATCH_MECHANISM", "name": "...", "description": "...",
 "url": ".../MATCH_MECHANISM.md", "file_path": "B:\\...\\MATCH_MECHANISM.md",
 "content": "<md 全文>"}

# 失败
{"success": false, "error": "...", "available_topics": [...]}                       # 未知 topic
{"success": false, "error": "docs directory not found", "expected_path": "..."}      # 目录缺失
```

实现要点：

- `_docs_root()` 惰性解析 `os.path.abspath('./appServer/static/docs/mcp')`，与 `AppServer.web_root` 同 cwd 口径（继承既有 CWD 相对路径约定，不新增问题）
- frontmatter 解析/目录扫描抽成模块级函数便于单测；每次调用读盘保新鲜（5 个小文件，不缓存）
- topic 只与扫描出的真实文件 stem 做归一匹配——`../` 等输入天然不匹配、不触盘
- docstring 注明「文档为只读资源，禁止修改」+ 用法示例

### 5.3 既有 12 工具 docstring 增量

摘要级别补充机制约束，不重复文档全文：

| 工具 | 补充 |
|---|---|
| `create_mock_api` | params=匹配键（GET←query dict；POST 按 ct 取对应载荷）；url 域名不参与匹配；`enabled=False` 不参与命中；生效需重启 mock 服务 |
| `create_response_variant` | 需 `Mock-Server-Device-Id` 请求头才参与命中；序列停末尾不循环；`timeout`=idle 重置窗 ≠ 响应延时 |
| update/delete/copy ×6 | 「需重启 mock 服务生效」一句 |
| `list_mock_apis` | 现有 TEST_GROUP 白名单注释保留 |

### 5.4 `_mcp_result` 补 `requires_restart`

6 个 mutation 工具（create/update/delete/copy api + variant 中写库者）返回体统一加 `"requires_restart": true`——纯 additive，不改既有字段。

## 6. 配置/端口链

| 文件 | 改动 |
|---|---|
| `app_env.py` | `+MCP_DOCS_BASE_URL_TEMPLATE = 'http://127.0.0.1:{port}/static/docs/mcp'` |
| `app_types/mcp_server_types.py` | `+app_server_port: int`（APP_SERVER 实际端口）、`+mock_server_port: int`（mock 服务端点端口），optional |
| `qt_win/app.py`（`mcp_config` 构造处） | +`"app_server_port": self.app_sever_running_data.get('port', 5050)`、+`"mock_server_port": self.server_port` |
| `module/mcp_server.py` | `McpServer.__init__` 收两端口存 `self.*`；`run_mcp_server` 从 config 读取透传 |

## 7. 仓库治理改动

| 文件 | 改动 |
|---|---|
| `.gitignore` | `/appServer/*` → `/appServer/static/web/` + `/appServer/static/web-v3/` |
| `README.md` | appServer 行改写：「web/web-v3 产物忽略；docs/mcp 为入库的 agent 运行时文档源」 |
| `docs/README.md` | 文档地图登记 `appServer/static/docs/mcp/`（agent 运行时文档，与 docs/ 开发文档分野说明） |
| `CHANGELOG.md` | 登记 MCP 引导能力 |
| `docs/plans/README.md` | 登记 `mcp/` 功能域与本方案（本批随文档落地） |

## 8. 影响面

| 文件 | 改动 | 量级 |
|---|---|---|
| `appServer/static/docs/mcp/*.md` | 新增 5 篇 | ~30KB |
| `module/mcp_server.py` | instructions + `get_mock_guide` + 扫描/frontmatter helper + docstring 增量 + requires_restart + 构造参数 | +180 行 |
| `app_env.py` | +1 常量 | +4 行 |
| `app_types/mcp_server_types.py` | +2 字段 | +3 行 |
| `qt_win/app.py` | mcp_config +2 行 | +2 行 |
| `.gitignore` / `README.md` / `docs/README.md` / `CHANGELOG.md` | 表述更新 | ~10 行 |
| `tests/module/test_mcp_server.py` | 新增 | +120 行 |

**零改动面**：mock 命中链路（`module/mock_server.py`、`lib/server_lib.py`、`lib/app_lib.py` 全不动）；Qt Bridge 信封/载荷协议与 channel（`McpServerRunConfig` 是进程 spawn 配置非桥协议，**无需 web-v3 配套发布**）；Qt UI；DB schema 与用户 `server/` 数据；`build.py` 打包流程（docs 随 appServer 手工拷贝自动进 dist）；web-v3 仓全部。

**风险表**：

| 风险 | 等级 | 对策 |
|---|---|---|
| dist 分发只拷 `web-v3` 漏 `docs/` → guide 不可用 | 中 | 分发约定文档化（整目录拷贝）；缺失时返回结构化 error 不炸 |
| APP_SERVER 未起 → url 死链 | 低 | file_path + content 双兜底；APP_SERVER 常态随 app 启动 |
| agent 无视只读提示改文档 | 低（已接受） | 提示词四层声明；写操作有用户确认兜底；未来如需硬约束可加 MANIFEST 校验（v2 候选） |
| topic 路径穿越 | 低 | 只对扫描白名单匹配，不拼路径 |
| docs 内容与实现漂移 | 中 | 内容全部源自代码实证；`version` 字段随 `app_env.VERSION` 暴露供排查 |

## 9. 测试（`tests/module/test_mcp_server.py` 新增）

`monkeypatch.chdir(tmp_path)` + 造假 `appServer/static/docs/mcp/` 目录：

| 用例 | 断言 |
|---|---|
| frontmatter 解析：正常 / 无栅栏 / 缺字段 | name/description 正确提取或缺省 |
| topic 归一化 | `'match-mechanism'`/`'Match_Mechanism.md'` → `MATCH_MECHANISM` |
| 无参调用 | topics 列表含全部文档；url 按注入 port 拼接；file_path 正确；`docs_readonly`/`version` 在场 |
| 带参调用 | 返回完整 `{topic,url,file_path,content}` |
| 未知 topic | error + available_topics |
| docs 目录缺失 | error + expected_path，不抛异常 |
| `'../x'` 等恶意 topic | 不匹配任何文件、不触盘 |
| `_mcp_result` mutation 路径 | `requires_restart: true` 在场 |
| `mcp.instructions` | 非空且含关键机制关键词 |

## 10. 实施节奏

1. `.gitignore` + 文档集 5 篇（内容先行）
2. `app_env` / `mcp_server_types` / `app.py` 铺路
3. `mcp_server.py`：instructions + `get_mock_guide` + docstring + `requires_restart`
4. 测试 + 门禁
5. README / docs 地图 / CHANGELOG

单 commit（文档与代码同批）。完成 → 报验收 → 等确认 → commit。**不自动提交**。

## 11. 验收

```bash
uv run ruff check .    # 归零
uv run pytest          # 全绿
```

| 项 | 方式 |
|---|---|
| `get_mock_guide` 双模式 | 单测 + 起 MCP 服务实调（含 APP_SERVER 起/不起两态，file_path 兜底验证） |
| instructions 送达 | MCP client initialize 握手响应含 instructions 字段 |
| 文档可访问性 | `http://127.0.0.1:{port}/static/docs/mcp/INDEX.md` 浏览器/curl 200 |
| 存量回归 | 既有 12 工具行为不变（mutation 返回仅多 `requires_restart`） |

## 12. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12-09 | `.gitignore` 收窄；`docs/mcp/` 5 篇文档；`app_env`/`mcp_server_types`/`app.py` 端口链；`mcp_server.py` instructions + `get_mock_guide` + docstring 增量 + `requires_restart`；`test_mcp_server.py` 22 用例；README/docs 地图/CHANGELOG 登记 | ruff 0 错误；pytest 288 passed / 1 skipped；真实目录端到端 guide 调用验证通过 | 未提交，待确认 |

## 13. 方案修正

| 日期 | 修正内容 | 原因 |
|---|---|---|
