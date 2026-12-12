---
name: mock-guide-index
description: mock-api-server agent 文档入口页 index：文档地图、快速工作流、端口速查
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# mock-api-server Agent 文档索引

mock-api-server 是一个本地 HTTP mock 服务桌面工具。你通过本 MCP 工具集读写 mock 接口
数据；数据由独立的 mock 服务进程按**启动时快照**命中返回——理解这句话是正确使用本
工具集的前提。

## 文档地图

| 主题（topic） | 文件 | 内容 |
|---|---|---|
| `MATCH_MECHANISM` | [MATCH_MECHANISM.md](MATCH_MECHANISM.md) | 请求如何命中 mock 数据：两级 md5 键、参数归一化、末位 fallback、类型遮蔽 |
| `CRUD_GUIDE` | [CRUD_GUIDE.md](CRUD_GUIDE.md) | 各工具参数语义、边界数据集配方、空库契约 grounding 与静态资源引用指引（造数据前必读） |
| `VARIANTS` | [VARIANTS.md](VARIANTS.md) | 响应变体：device_id 前置、顺序命中序列、timeout 语义 |
| `LIFECYCLE` | [LIFECYCLE.md](LIFECYCLE.md) | 数据何时生效、人机协作 SOP、curl 验证模板 |
| `TEST_GROUPS` | [TEST_GROUPS.md](TEST_GROUPS.md) | 测试组：命名场景数据集、启用遮蔽、组工具与工作流 SOP |

## 快速工作流

1. 要造覆盖边界的 mock 数据，先读 `MATCH_MECHANISM` 与 `CRUD_GUIDE`
2. 用 `list_mock_apis` 查目标接口桶内已有数据，避免意外遮蔽或被遮蔽；
   空库/无同型参考是正常状态，响应契约按 `CRUD_GUIDE` §10 顺序确定
3. 批量完成全部 CRUD（写入即入库，但不影响运行中的 mock 服务）
4. 提示用户在主界面重启 mock 服务；用户重启并告知后再发请求验证

## 端口速查

| 服务 | 地址 | 说明 |
|---|---|---|
| MCP 服务 | `127.0.0.1:<mcp_port>` | 本工具面，agent 已连接 |
| mock 服务 | `http://<host>:<mock_port>/api/<path>` | 命中面，端口见 LIFECYCLE |
| APP_SERVER | `http://127.0.0.1:<app_port>/static/docs/mcp/<FILE>.md` | 本文档的 HTTP 出处 |
