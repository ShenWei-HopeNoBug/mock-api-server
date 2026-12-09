---
name: mock-lifecycle
description: mock-api-server 数据生效模型 lifecycle：启动即冻结快照、重启生效、人机协作 SOP 与带 Mock-Server-Device-Id 的 curl 验证模板
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# 生命周期（数据何时生效）

## 1. 启动即冻结

mock 服务启动时把当时 `enabled=True` 的数据构建成匹配 map（含启用 TEST_GROUP 的快照），
**进程生命周期内冻结**：之后任何 CRUD——无论是 MCP 工具还是界面操作——只写数据库，
不触达运行中的 map。

- create/update/delete 返回 `success` = **已写入数据库**，不是「已可命中」
- 命中要等**用户在应用主界面重启 mock 服务**（停止 → 启动）
- mutation 工具返回体带 `requires_restart: true`，见到即提醒用户
- 同一冻结规则适用于测试组：启用/停用/顶替与组内数据增删改同样需重启生效

## 2. 人机协作 SOP

1. 先按 [MATCH_MECHANISM.md](MATCH_MECHANISM.md) / [CRUD_GUIDE.md](CRUD_GUIDE.md)
   规划数据并查重（`list_mock_apis`）
2. **批量**完成全部 CRUD，不要把「改一条→催一次重启」循环展开
3. 明确告诉用户：「数据已写入，请在应用主界面重启 mock 服务后生效」
4. 用户重启并告知后，再发请求验证（见下节）

## 3. 验证方法

mock 端点：`http://127.0.0.1:<mock_server_port>/api/<path>`（本机验证用 127.0.0.1；
真实客户端改用其可达的 host:port）。

```bash
# 主响应验证
curl "http://127.0.0.1:<mock_server_port>/api/users?page=1"

# POST json 验证（content-type 必须带对）
curl -X POST -H "Content-Type: application/json" \
     -d '{"scene":"a1"}' \
     "http://127.0.0.1:<mock_server_port>/api/login/poll"

# 变体序列验证（带 device_id，连续请求看推进）
curl -H "Mock-Server-Device-Id: demo-1" "http://127.0.0.1:<mock_server_port>/api/login/poll"
```

排障对照：

| 现象 | 原因 |
|---|---|
| `404 {"error":"No valid mock data"}` | request_key 未命中：path/method/ct 不对、记录 disabled、或 mock 服务未重启 |
| 命中但内容非预期 | response_key miss 落到末位 fallback：查 params 值类型（字符串/数字）与键集合 |
| 变体不推进 | 缺 `Mock-Server-Device-Id` 头，或变体 `enabled=False` |
| 数据明明建了却不生效 | mock 服务是启动时快照——先确认用户已重启 |

## 4. 数据来源标记

MCP 工具创建的记录 `type='MCP'`、`operator='MCP'`，可用
`list_mock_apis(api_type='MCP')` 单独筛出，便于后续只清理自己造的数据。
不要改动 `type='USER'`/`'MITMPROXY'` 的记录，除非用户明确要求。
