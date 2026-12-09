# MCP 静态资源引导开发方案

> 关联文档：[mcp-agent-guide-plan](mcp-agent-guide-plan.md)（引导体系，本方案为其下造数据 grounding 的补强）、[mcp-test-group-tools-plan](mcp-test-group-tools-plan.md)（同域工具面先例）
> 状态：已实施
> 范围：`module/mcp_server.py` / `appServer/static/docs/mcp/` / `tests/module/test_mcp_server.py` / `CHANGELOG.md`

## 1. 背景与范围

agent 经 `create_mock_api`/`create_response_variant` 造数据时，响应中的图片/视频 URL 无引导大概率编造不可达外链。系统已有兜底：`include_files` 扩展名命中的 URL 在响应返回前被 `replace_assets` 按 basename 重写指向 `work_dir/static`，`StaticFileHandler` 经 mock 服务 `http://<host>:<port>/static/<file>` 出文件——**唯一断点是 agent 不知道 static 目录里真实存在哪些文件名**，而纯提示词无法列举目录内容。

**本期做**：只读工具 `list_mock_assets` + instructions/docstring/docs 引导。

**本期不做**：占位资源内置（不打包二进制、不生成）；`include_files` 配置修改（视频差异仅写进引导文案）；静态资源上传/写入工具（用户自行放文件到 `work_dir/static`）。

## 2. 决策汇总

| 决策点 | 结论 |
|---|---|
| 视频扩展名不在默认 `include_files` 重写名单 | 不改配置，差异写进工具 `usage_hint` 与文档 |
| 内置占位资源 | 不做；空目录返回 `static_dir` 绝对路径提示用户放文件 |
| url host 口径 | **默认 `127.0.0.1`**；`use_lan_ip=True` 切 LAN IP（`get_ip_address()`，与 `MockServer.static_host` 同口径）；`lan_base_url` 无条件返回供自助换算 |
| 工具 vs 纯提示词 | hybrid：工具供清单（grounding）+ instructions/文档教用法（发现性） |
| 折叠进 `get_mock_guide` | 不做——guide 是静态文档定位，活数据独立工具 |
| 扫描范围 | 仅 `work_dir/static` 顶层文件——`StaticFileHandler` basename 语义决定子目录文件服务不到，列出即误导 |

## 3. 工具契约

```python
@mcp.tool()
def list_mock_assets(
    kind: Annotated[Optional[str],
      "资源类型过滤：image/video/other；不传返回全部"] = None,
    use_lan_ip: Annotated[bool,
      "url 用局域网 IP 拼接（消费方是手机/其他设备时传 True）；默认 False 用 127.0.0.1"] = False,
) -> Dict[str, Any]:
  """列出 mock 服务本地静态资源目录中可用的文件及可直接引用的 URL。"""
```

```json
{
  "static_dir": "<work_dir>/static 的绝对路径",
  "base_url": "http://127.0.0.1:5000/static",
  "lan_base_url": "http://192.168.1.5:5000/static",
  "total": 3,
  "truncated": false,
  "files": [
    {"file_name": "banner.png", "url": "http://127.0.0.1:5000/static/banner.png",
     "ext": ".png", "size": 10240, "kind": "image"}
  ],
  "usage_hint": "..."
}
```

### 3.1 host 语义

| 项 | 契约 |
|---|---|
| `use_lan_ip=False`（默认） | `base_url`/`files[].url` 一律 `http://127.0.0.1:{mock_server_port}/static`——本机消费场景最稳，不引入代理绕行/网卡漂移假设 |
| `use_lan_ip=True` | 上述字段改用 `http://{get_ip_address()}:{mock_server_port}/static` |
| `lan_base_url` | 无条件返回——agent 不用重调工具即可切换 |

### 3.2 扫描与分类

| 项 | 契约 |
|---|---|
| 扫描 | `os.path.join(self.work_dir, 'static')`，`os.scandir` 非递归、仅 `entry.is_file()` |
| 过滤 | 跳过 `.` 开头隐藏项、`entry.stat()` 失败项 |
| kind 映射 | 常量 `IMAGE_EXTS={.png,.jpg,.jpeg,.gif,.webp,.svg,.bmp,.ico}`、`VIDEO_EXTS={.mp4,.webm,.mov,.m4v,.avi}`，其余 `other` |
| `kind` 参数 | 非三枚举值时自然返回空，不做硬报错 |
| 排序/截断 | `file_name` 升序；`total` 真实总数，`files` 截 500 条并置 `truncated` |
| 空目录/目录不存在 | `files: []` + `static_dir` + hint 引导放文件；不抛异常 |

### 3.3 `usage_hint` 文案

> mock 响应中的图片/视频请直接引用 `url` 字段（默认 127.0.0.1）；消费端为手机等其他设备时改用 `lan_base_url` 拼接或重传 `use_lan_ip=true`。也可写任意合法 URL，扩展名命中 include_files（默认图片系）时服务端按 basename 重写到本地；视频扩展名默认不在重写名单，必须直写 `url`。目录为空时请将资源放入 `static_dir`。

### 3.4 返回风格

直出 dict（读工具，同 `list_mock_apis`/`list_test_groups` 先例，不走 `_mcp_result`、不带 `requires_restart`）。

## 4. 提示词/文档面

| 面 | 改动 |
|---|---|
| `MCP_SERVER_INSTRUCTIONS` | +1 行：「响应需图片/视频等静态资源时先调 `list_mock_assets` 取本地可用资源 URL（默认 127.0.0.1，`use_lan_ip` 可切局域网地址），勿编造不可达外链」 |
| `create_mock_api`/`create_response_variant` docstring | `response` 参数描述尾加：「图片/视频 URL 请用 `list_mock_assets` 提供的本地资源地址」 |
| `CRUD_GUIDE.md` | +「静态资源引用」节：直写 `url`（首选）/任意 URL 依赖重写（次选）、basename 重写机制、视频须直写、`127.0.0.1` vs LAN IP 选择指引、空目录引导 |
| `MATCH_MECHANISM.md` | 响应返回处理处补一句：`include_files` 扩展名 URL 会被重写为 `{static_host}/static/{basename}` |
| `INDEX.md` | CRUD_GUIDE 行描述带「含静态资源引用配方」 |

## 5. 测试（`tests/module/test_mcp_server.py` 追加）

沿用既有范式：`McpServer(work_dir=tmp_work_dir)` + `tool.fn(**args)` 直调，复用 `tmp_work_dir` fixture。

| 用例组 | 覆盖 |
|---|---|
| 基础列举 | tmp `static/` 放 `a.png`/`b.mp4`/`c.txt`/`.hidden`/`sub/`（子目录内置文件）→ 仅 3 个顶层文件入列、kind/ext/size/file_name 正确 |
| host 语义 | 默认 `url`/`base_url` 为 `127.0.0.1:{mock_server_port}`；`use_lan_ip=True` 时前缀等于 `lan_base_url`；`lan_base_url` 恒返回 |
| kind 过滤 | `image`/`video`/`other` 各滤一次计数正确 |
| 空目录 | `files:[]`、`total:0`、`static_dir` 指向 tmp 路径、hint 非空 |
| 目录不存在 | 不抛异常、同空目录形态 |
| 截断 | 验证 `truncated`/`total` 语义 |

## 6. 影响面矩阵

| 面 | 影响 | 级别 |
|---|---|---|
| `module/mcp_server.py` | +1 工具（~60 行）、+`IMAGE_EXTS`/`VIDEO_EXTS`/截断阈值常量、+`get_ip_address` import、instructions +1 行、两处 docstring +一句 | 小，纯 additive |
| `appServer/static/docs/mcp/` | `CRUD_GUIDE.md` +一节、`MATCH_MECHANISM.md` +一句、`INDEX.md` 微调 | 低 |
| `tests/module/test_mcp_server.py` | +~6 用例 | 低 |
| mock 命中链路（mock_server/server_lib/static_file_lib） | **零改动** | 无 |
| DB 层 / Qt UI / Qt Bridge / 构建 | **零改动** | 无 |
| MCP 协议面 | +1 tool（22→23），无既有签名变更 | additive 兼容 |
| 危险面 | 只读列目录；文件名系用户自有数据；无写操作 | 无 |
| 运行时 | 无新进程/目录/配置项；不内置二进制资源 | 无 |
| 安全 | serve 端穿越防护（basename+realpath containment）已存在，本工具不扩大攻击面；URL 直给减少 agent 乱拼端口 | 净收益 |
| web-v3 仓 | **零改动** | 无 |

## 7. 实施顺序

1. `mcp_server.py`：常量 + `list_mock_assets` 注册 + `get_ip_address` import + instructions 行 + 两处 docstring
2. 测试用例（6 组）
3. `CRUD_GUIDE.md` 节 + `MATCH_MECHANISM.md` 句 + `INDEX.md` 微调
4. 门禁：`ruff check .` 归零 + `pytest` 全绿 → `CHANGELOG.md`

## 8. 边界与失败模式

| 场景 | 行为 |
|---|---|
| static 目录为空/不存在 | `files:[]` + `static_dir` + hint 引导，不报错 |
| 子目录内文件 | 不列出（serve 不到） |
| 中文/空格文件名 | 原样返回；hint 引导直接用 `url` 字段避免手写编码 |
| `static_load_speed>0` 限速 | 直写 URL 仍 200，仅变慢；重写走 `/static_delay` 属服务端内部行为 |
| `include_files` 被清空 | 任意 URL 重写失效；直写 `url` 不受影响（hint 已列首选） |
| `use_lan_ip=True` 多网卡 | 与 `MockServer.static_host` 同 `get_ip_address()`，口径一致 |
| 消费端走系统代理 | `127.0.0.1` 在主流绕行名单内，默认安全 |
| mock 端口被用户改配置 | `self.mock_server_port` 实时注入（`qt_win/app.py`），URL 跟随实际端口 |

## 9. 预估规模

`mcp_server.py` ~+80 行、测试 ~+90 行、文档 ~+40 行；单 commit 可交付。

## 10. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12 | `list_mock_assets` 工具 + 常量/instructions/docstring + 6 组测试 + 文档三面 | ruff 0 错误；test_mcp_server.py 49 passed；全量 pytest 全绿 | —— |
| 2026-12 | §12 增量实施：分页化 + `name_like` + mtime 倒序 | ruff 0 错误；test_mcp_server.py 51 passed；全量 pytest 全绿 | —— |

## 11. 方案修正

| 日期 | 修正内容 | 原因 |
|---|---|---|
| 2026-12 | `list_mock_assets` 分页化：截 500+`truncated` → `page_num`/`page_size`/`has_more` 分页（默认 50/上限 200）+ `name_like` 过滤 + mtime 倒序，`files[].url` 保留 | 满载 ~90KB 单条 tool result 易触发 agent 客户端上下文截断；截 500 后文件不可达是硬天花板。详见 §12 |

## 12. 增量变更：`list_mock_assets` 分页化（追加于实施后）

> 本节为实施后的契约修正，与正文冲突处以本节为准。工具未发布（v0.1.6 unreleased），改签名零兼容成本。

### 12.1 签名与返回

```python
def list_mock_assets(
    kind: Annotated[Optional[str], "资源类型过滤：image/video/other；不传返回全部"] = None,
    name_like: Annotated[Optional[str], "文件名包含子串过滤（不区分大小写）"] = None,
    use_lan_ip: Annotated[bool, "url 用局域网 IP 拼接（消费方是手机/其他设备时传 True）；默认 False 用 127.0.0.1"] = False,
    page_num: Annotated[int, "页码，从 1 起，默认 1"] = 1,
    page_size: Annotated[int, "每页条数，默认 50，上限 200"] = 50,
) -> Dict[str, Any]:
```

```json
{"static_dir","base_url","lan_base_url",
 "total": 1530, "page_num": 1, "page_size": 50, "has_more": true,
 "files": [{"file_name","url","ext","size","kind"}, ...],
 "usage_hint": "..."}
```

### 12.2 实现要点

| 项 | 契约 |
|---|---|
| 过滤管线 | 扫盘 → kind 过滤 → `name_like`（`lower() in file_name.lower()`）→ mtime 倒序（file_name 兜底）→ `total` → 切片 |
| 分页语义 | `total` = 过滤后真实总数；`has_more = page_num * page_size < total`；clamp：`page_num=max(1,...)`、`page_size=min(200, max(1,...))` |
| `files[].url` | 保留——「照抄不拼接」防错设计不因体积牺牲 |
| `usage_hint` | 补「条目多时用 name_like 检索或翻页（has_more）」 |
| 常量 | `MOCK_ASSETS_LIST_LIMIT` → `MOCK_ASSETS_PAGE_SIZE_MAX=200`（截断语义废弃） |
| 空目录/不存在 | 不变：`files:[]`、`total:0`、`has_more:false` |

### 12.3 文档面

- 工具 docstring Args/Returns 按新契约改写
- `CRUD_GUIDE.md` §9 +「清单大时用 `name_like` 检索、`has_more` 翻页」一句
- `MCP_SERVER_INSTRUCTIONS` 不动
- `CHANGELOG.md` 既有条目措辞微调

### 12.4 测试

`TestListMockAssets` 改写：分页（5 文件 `page_size=2` 逐页、`has_more` 边界、clamp）；排序（mtime 倒序）；`name_like`（大小写不敏感、无匹配空页）；host/kind/空目录/缺目录断言保留，`truncated` 断言改 `has_more`。

### 12.5 影响面

| 面 | 影响 |
|---|---|
| `module/mcp_server.py` | 签名 +2 参数、函数体改过滤+排序+切片、常量更名、docstring/hint 微调 |
| `tests/module/test_mcp_server.py` | `TestListMockAssets` 改写 +分页/排序/name_like 用例 |
| `CRUD_GUIDE.md` / `CHANGELOG.md` | 各一处微调 |
| MCP 协议面 | 同工具签名变更（+2 optional 参数、返回体字段增删），未发布无兼容包袱 |
| 其余（mock 链路/DB/Qt/web-v3） | 零改动 |

### 12.6 边界与失败模式

| 场景 | 行为 |
|---|---|
| `page_num`/`page_size` 越界输入 | clamp（page_num→1、page_size→[1,200]） |
| 页码超总页数 | `files:[]` + `has_more:false`，不报错 |
| kind + name_like 叠加无匹配 | `files:[]`、`total:0` |
| 分页中目录被外部改动 | 每页独立扫盘（live 视图），跨页一致性不保证（与 DB 分页同性质） |
| mtime 精度并列 | file_name 二级排序兜底 |

### 12.7 实施顺序

1. `mcp_server.py`：签名 + 过滤管线 + 排序 + 切片 + 常量更名 + docstring/hint
2. 测试改写
3. `CRUD_GUIDE.md` + `CHANGELOG.md` 微调
4. 门禁 ruff/pytest
