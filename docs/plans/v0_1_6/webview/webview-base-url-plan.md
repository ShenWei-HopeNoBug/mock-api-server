# Webview Base URL 环境变量化方案（Qt 侧）

> 状态：待实施
> 范围：`lib/webview_lib.py` / `qt_win/{mitmproxy_data_edit_dialog,download_proxy_config_dialog}.py` / `docs/reference/QT_BRIDGE.md` / `tests/lib/test_webview_lib.py`（新增）

## 1. 背景与范围

两个内嵌 webview 弹窗（dataManager / configEdit）各自内联「APP_SERVER http → file:// 兜底」二态加载逻辑，base url 写死。跨项目调试（web-v3 `npm run dev` + Qt 联调）只能手改代码切换，现状即残留：`mitmproxy_data_edit_dialog.py:152-153` 正式 URL 被注释、硬编码 `localhost:3000`，两弹窗口径不一致且易误提交。

**本仓做**：base url 收敛为模板环境变量 + `webview_lib` 单点解析；两弹窗接入；调试残留清理；单测；`QT_BRIDGE.md` 登记。

**本仓不做**：web-v3 仓任何改动（dev server、`VITE_*`、构建产物结构均不动）；桥协议；打包流程；不引入 python-dotenv。

## 2. 决策汇总

| 决策点 | 结论 |
|---|---|
| env 变量定位 | **模板化 base url**（默认值即正式地址约定），而非 dev 开关——默认模板承载 prod 语义，env 未设时行为与现状完全一致 |
| `/web-v3` 归属 | **收进模板默认值**，拼接规则只到 `/apps/<app>/index.html`——dev server（`VITE_PATHNAME=''`）无 `/web-v3` 前缀（`createMultiAppHistoryFallback` 仅认 `/apps/...`），若模板停在 `/static` 则 dev 值无法配置 |
| `{port}` 语义 | 运行时替换为 **APP_SERVER 实际端口**（5050 起自动扫描）；模板无 `{port}` → 不探测 APP_SERVER 存活（dev 调试与服务解耦） |
| env 生效域 | **仅非 frozen 环境**。打包 exe 忽略 env 强制走默认模板——env 可指向任意 URL，远程页会拿到 QWebChannel 桥（mock.db 全量 CRUD），必须防 |
| 解析落点 | `lib/webview_lib.resolve_webview_url()` 单点，两弹窗共用，消灭双份手写 |
| 占位符替换 | `str.replace('{port}', port)` 而非 `str.format`——用户误写其它花括号不炸 |
| dotenv | **不引入**——PyCharm Run Configuration 配 env 已覆盖场景，避免新增依赖与 `.gitignore` 维护面 |
| file:// 兜底 | 语义保留不变（APP_SERVER 未运行且需 `{port}` 时落入） |
| page_path / route | 各 dialog 本地常量持有（页面身份属调用方），`page_path` 语义改为 `/apps/<app>/index.html`（去 `/web-v3` 前缀） |

## 3. 契约

| 项 | 值 |
|---|---|
| 环境变量 | `MOCK_WEBVIEW_BASE_URL` |
| 默认模板 | `http://127.0.0.1:{port}/static/web-v3` |
| 拼接规则 | `{base}{page_path}{route}` |
| page_path | `/apps/<app>/index.html`（dialog 各自持有） |
| route | `#/<route>`（dialog 各自持有，hash 路由） |
| `{port}` | APP_SERVER 实际端口；dev 场景模板直接写字面量（如 `http://localhost:3000`），勿写 `localhost:{port}`（会被替换成 5050 而非 vite 3000） |

URL 形态对照：

| 环境 | 完整 URL |
|---|---|
| 正式（env 未设） | `http://127.0.0.1:{port}/static/web-v3/apps/dataManager/index.html#/outputManager` |
| 跨项目调试（env=`http://localhost:3000`） | `http://localhost:3000/apps/dataManager/index.html#/outputManager` |

## 4. URL 解析逻辑（`lib/webview_lib.py` 新增）

```
template = _get_webview_base_url_template()
    # frozen → DEFAULT_TEMPLATE
    # 否则 env.strip().rstrip('/') or DEFAULT_TEMPLATE

if '{port}' not in template:
    → QUrl(f'{template}{page_path}{route}')          # dev/自定义，不探测 APP_SERVER
elif is_app_server_running(app_sever_running_data):
    → QUrl(f'{template.replace("{port}", str(port))}{page_path}{route}')
else:
    → QUrl.fromLocalFile(./appServer/static/web-v3{page_path}) + setFragment(route.lstrip('#'))
```

新增常量与函数：

| 符号 | 说明 |
|---|---|
| `WEBVIEW_BASE_URL_ENV` | `'MOCK_WEBVIEW_BASE_URL'` |
| `DEFAULT_WEBVIEW_BASE_URL_TEMPLATE` | `'http://127.0.0.1:{port}/static/web-v3'` |
| `WEBVIEW_STATIC_ROOT` | `'./appServer/static'` |
| `WEBVIEW_DEPLOY_PREFIX` | `'/web-v3'` |
| `_get_webview_base_url_template()` | env 读取 + frozen 守门 + 归一化（独立函数便于单测） |
| `resolve_webview_url(page_path, route, app_sever_running_data=None, tag='webview') -> QUrl` | 单点解析入口；`tag` 供日志区分调用方 |

import 增量：`os` / `sys` / `QUrl` / `APP_LOGGER` / `is_app_server_running`（`lib.app_lib`）/ `AppServerRunningData`（typing）。依赖方向 `webview_lib → app_lib`，无循环（app_lib 不反向引用 webview_lib）。

日志：三分支各打一条 info（`[{tag}]以XX方式加载页面: ...`）；env 显式配置但 `{port}` 无法替换落入 file 兜底时升 warning。

## 5. 弹窗接入

两弹窗原 16~17 行加载块替换为：

```python
web_route = '#/outputManager'                          # dataManager 弹窗
web_page_path = '/apps/dataManager/index.html'
current_page.load(resolve_webview_url(web_page_path, web_route, self.app_sever_running_data, tag='dataManager'))
```

| 文件 | 改动 |
|---|---|
| `mitmproxy_data_edit_dialog.py` | 145~161 → `load()` 一行；`web_base_path` 换 `web_page_path`（去 `/web-v3`）；**删 152 行注释残留**；清理 `import os`（仅 157 行在用）、`is_app_server_running` import |
| `download_proxy_config_dialog.py` | 147~162 → 同上（tag=`downloadProxy`）；清理 `is_app_server_running` import；`import os` 保留（40 行 `os.path.join` 在用）；`QUrl` import 保留（权限回调签名在用） |

## 6. 行为矩阵

| env | APP_SERVER | frozen | 结果 | 与现状差异 |
|---|---|---|---|---|
| 未设 | 运行 | — | `127.0.0.1:{port}/static/web-v3/...` | 无 |
| 未设 | 未运行 | — | `file://` 兜底 | 无 |
| `http://localhost:3000` | 任意 | 否 | vite dev server | 新增能力 |
| 任意值 | 任意 | **是** | **忽略 env**，走默认模板 | 安全防线 |
| 含 `{port}` | 运行 | 否 | 替换后加载 | 新增能力 |
| 含 `{port}` | 未运行 | 否 | `file://` 兜底 + warning | 同兜底语义 |
| dev server 挂了 | — | 否 | ERR_CONNECTION_REFUSED 页 + 日志 URL | 调试场景自现，可接受 |

## 7. 影响面

| 文件 | 改动 | 量级 |
|---|---|---|
| `lib/webview_lib.py` | 常量×4 + `_get_webview_base_url_template` + `resolve_webview_url` | +60 行 |
| `qt_win/mitmproxy_data_edit_dialog.py` | 加载块替换 + import 清理 + 残留删除 | -17/+4 |
| `qt_win/download_proxy_config_dialog.py` | 加载块替换 + import 清理 | -16/+4 |
| `tests/lib/test_webview_lib.py` | 新增 | +80 行 |
| `docs/reference/QT_BRIDGE.md` | 补「页面加载与环境变量」小节 | +15 行 |

**零改动面**：Qt Bridge 信封/载荷协议与 channel 注册名（**无需 web-v3 配套发布**）；web-v3 仓全部（dev server、`VITE_*`、vite config、产物结构）；`appServer/static/` 目录约定与 Flask `/static` 路由；`build.py` 打包流程；DB 与用户工作目录数据。

**风险表**：

| 风险 | 等级 | 对策 |
|---|---|---|
| env 泄漏到打包 exe → 远程页拿桥（mock.db CRUD） | 高 | `sys.frozen` 守门（必须项） |
| `{port}` 语义误解（`localhost:{port}`→5050 非 3000） | 低 | 契约文档化：dev 写字面量端口 |
| 非法占位符 `{foo}` | 低 | `str.replace`，未知占位符原样保留 |
| dev server 未起白屏难排查 | 低 | 日志打最终 URL；不做可达性预检（后续可加） |

## 8. 测试（`tests/lib/test_webview_lib.py` 新增）

mock `webview_lib.is_app_server_running`，`monkeypatch` env / `sys.frozen`：

| 用例 | 断言 |
|---|---|
| env=`http://localhost:3000` | 直拼 URL；`is_app_server_running` 未被调用 |
| env 未设 + server 运行（port=5051） | `127.0.0.1:5051/static/web-v3/apps/...`（动态端口替换） |
| env 未设 + server 挂 | `QUrl.isLocalFile()` 且 fragment 正确 |
| env 含 `{port}` + server 挂 | file 兜底 |
| env 空白 / 尾斜杠 | 归一化为未设 / 去斜杠 |
| `sys.frozen=True` + env 已设 | 走默认模板（守门生效） |

## 9. 文档登记

`docs/reference/QT_BRIDGE.md` 补「页面加载与环境变量」小节：§3 契约、`{port}` 语义、PyCharm env 配置法、行为矩阵摘要。

## 10. 使用方式（落地后）

PyCharm Run Configuration 给 `main.py` 加 `MOCK_WEBVIEW_BASE_URL=http://localhost:3000` + web-v3 起 `npm run dev` → 两弹窗命中 vite（HMR / F12 正常）；删除该 env 即回正式路径。不再手改代码。

## 11. 实施节奏

单 commit。完成 → 报验收 → 等确认 → commit。**不自动提交**。

## 12. 验收

```bash
uv run ruff check .    # 归零
uv run pytest          # 全绿
```

| 项 | 方式 |
|---|---|
| env 三分支 | `test_webview_lib` 用例 + 手测：设 env 起 app 两弹窗命中 vite；不设 env 走 5050 |
| frozen 守门 | 单测 mock `sys.frozen` 验证 env 被忽略 |
| 存量回归 | 不设 env 场景两弹窗加载行为与现状一致（log URL 比对） |

## 13. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| — | — | — | — |

## 14. 方案修正

| 日期 | 修正内容 | 原因 |
|---|---|---|
| — | — | — |
