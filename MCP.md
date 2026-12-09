# MCP 服务

本地 MCP 服务向 Agent 暴露 mock 数据、响应变体与测试组的完整管理能力，agent 通过工具集
直连读写 `server/data/mock.db`，替代手工界面操作完成批量造数与场景数据搭建。

## 接入方式

| 项 | 值 |
|---|---|
| 传输 | streamable-http |
| 端点 | `http://127.0.0.1:8765/mcp` |
| 端口 | 默认 8765，主界面可配 |
| 绑定 | `127.0.0.1`（仅本机，不对局域网开放） |
| 健康检查 | `GET http://127.0.0.1:8765/ping` → `{"data":"pong!"}` |

在主界面启动 MCP 服务后，把上述端点配进支持 streamable-http 的 MCP 客户端即可。

## 工具集速查（23 个）

### Mock 数据（6）

| 工具 | 用途 |
|---|---|
| `list_mock_apis` | 分页查询接口记录（url/method/params/response/id/api_type/group_id 过滤） |
| `get_api_detail` | 单条记录详情（含变体列表与绑定序） |
| `create_mock_api` | 创建接口（`group_id` 可直建测试组内条目） |
| `update_mock_api` | 字段级修改接口 |
| `delete_mock_api` | 删除接口（级联删绑定变体） |
| `copy_mock_api` | 复制接口（副本 enabled=False、变体绑定重置） |

### 响应变体（6）

| 工具 | 用途 |
|---|---|
| `list_response_variants` | 按 api_id 分页查变体 |
| `get_variant_by_id` | 变体详情 |
| `create_response_variant` | 新建变体并绑定接口 |
| `update_response_variant` | 改变体响应/启用态/超时 |
| `delete_response_variant` | 删除变体 |
| `copy_response_variant` | 跨接口复制变体 |

### 测试组（9）

| 工具 | 用途 |
|---|---|
| `list_test_groups` | 分页查组（name_like/enabled 过滤、item_count） |
| `get_test_group` | 组详情（组字段 + items） |
| `get_enabled_test_group` | 当前启用组（至多一个） |
| `create_test_group` / `update_test_group` | 建组 / 改名 |
| `enable_test_group` / `disable_test_group` | 启用（原子顶替）/ 停用 |
| `copy_api_to_test_group` | 把已有接口（含变体）拷入组内 |
| `delete_test_group` | 删组（级联删组内全部条目与变体） |

### 引导与资源（2）

| 工具 | 用途 |
|---|---|
| `get_mock_guide` | 拉取 `appServer/static/docs/mcp/` 机制文档（索引/正文，agent 权威知识源） |
| `list_mock_assets` | 列 `work_dir/static/` 可用图片/视频与现成 URL（分页、kind/name_like 过滤、127.0.0.1/LAN 双口径） |

## 关键机制（速览）

- **匹配键**：(path, method, content-type) + params 两级精确匹配；`params` 是匹配键
  而非示例，必须与客户端实际参数精确一致；url 域名不参与匹配
- **生效模型**：写入即入库，但匹配表在 mock 服务启动时冻结——全部 mutation 返回
  `requires_restart: true`，需用户在界面重启 mock 服务后命中
- **遮蔽优先级**：启用 TEST_GROUP > USER > MCP > MITMPROXY；同桶 `response_key` miss
  时 fallback 到末位记录
- **变体**：仅在请求带 `Mock-Server-Device-Id` 头时按绑定序依次命中
- **静态资源**：响应文本中 `include_files` 扩展名 URL 会按 basename 重写到本地
  `work_dir/static`；图片/视频地址优先用 `list_mock_assets` 提供的真实资源

## Agent 引导体系

agent 侧的权威知识源是随应用分发的 **`appServer/static/docs/mcp/`** 文档集（只读资源），
三层引导保证可用性：

1. **initialize `instructions`**：握手即下发的机制摘要（匹配模型、遮蔽、重启生效、静态资源指引）
2. **工具 docstring**：每个工具自带用途/机制要点/参数语义
3. **`get_mock_guide` 工具**：按需拉取完整文档——`INDEX`（地图）/ `MATCH_MECHANISM`
   （命中机制）/ `CRUD_GUIDE`（造数配方）/ `VARIANTS`（变体）/ `LIFECYCLE`（生效与人机
   协作 SOP）/ `TEST_GROUPS`（测试组工作流）

维护者注意：该目录为**运行时只读资源**，修改须与 `module/mcp_server.py` 同批提交；
文档也可经 `http://127.0.0.1:<app_port>/static/docs/mcp/<FILE>.md` HTTP 访问。

## 相关文档

- [README.md](README.md) —— 项目总览与网络暴露面
- [docs/plans/README.md](docs/plans/README.md) —— `v0_1_6/mcp/` 域方案存档（引导体系/测试组工具面/静态资源引导）
