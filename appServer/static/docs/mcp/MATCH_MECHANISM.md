---
name: mock-match-mechanism
description: mock-api-server 请求命中机制 matching mechanism：route/method/content-type + params 两级 md5 匹配键、参数归一化、末位 fallback 与 TEST_GROUP/USER/MCP/MITMPROXY 遮蔽优先级
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# 命中机制（Match Mechanism）

## 1. 请求入口

客户端请求打到 mock 服务的统一路由：`{METHOD} http://<host>:<port>/api/<path>`。
mock 服务把请求折算成两级键做**精确匹配**——没有模糊匹配、正则或评分。

## 2. 两级匹配键

```
request_key  = md5( route + '-' + method + '-' + request_content_type )
response_key = md5( method + '-' + request_content_type + '-' + params_json )
```

先按 `request_key` 找到「接口桶」，再在桶内按 `response_key` 找具体记录。

### route（路径键）

- create 时填的 `url` 只保留 `urlparse().path`：**域名、端口、query 全部剥离**
- 客户端请求 `POST /api/users/list` → route = `/users/list`（`/api` 前缀剥掉）
- 推论：`https://a.com/x` 与 `https://b.com/x` 是同一路由键，会互相覆盖/争抢 fallback；
  区分不同接口靠 path，不靠域名

### method

- 仅支持 `GET` / `POST`

### request_content_type（内容类型键）

按客户端请求的 `Content-Type` 头归一化（小写后 substring 匹配）：

| 客户端 Content-Type | 归一化结果 |
|---|---|
| 非 POST 方法（任意头） | `NONE` |
| 含 `application/x-www-form-urlencoded` | `APPLICATION_X_WWW_FORM_URLENCODED` |
| 含 `application/json`（含 `; charset=utf-8`） | `APPLICATION_JSON` |
| 含 `multipart/form-data` | `MULTIPART_FORM_DATA` |
| 其它/缺失（如 POST `text/plain`） | `NONE` |

你 create 时填的 `request_content_type` 必须与客户端实际 Content-Type 的归一化结果
一致，否则 request_key 不同，连同一个桶都进不去。

### params_json（参数键）

`params` 是**匹配键**而非示例参数：客户端请求参数归一化为「key 递归排序的 JSON
字符串」后与记录比对，**值与键集合必须精确相等**（多一个 key、值类型不同都会 miss）。

| 请求形态 | params 来源 |
|---|---|
| GET | query string（`?a=1&b=2` → `{"a":"1","b":"2"}`，同名参数取第一个值） |
| POST + urlencoded | form 字段（值同样是字符串） |
| POST + json | 原始 body → JSON 解析后排序（body 非合法 JSON → 按 `{}` 处理） |
| POST + multipart | form 字段 + `file` 字段替换为 `file-<内容md5>` 指纹（文件名不参与） |
| POST + 其它 ct | `{}`（body 完全不参与匹配） |

**关键陷阱**：query 与 urlencoded form 的参数值归一化后是**字符串**。客户端发
`?page=1` 时 params_json 是 `{"page":"1"}`——create 时写 `'{"page":"1"}'` 而不是
`'{"page":1}'`（数字）。JSON body 保留原始类型，客户端发数字你就写数字。

## 3. 命中规则

1. `request_key` 不在 map → **404** `{"error": "No valid mock data"}`
2. `response_key` 精确命中 → 返回该记录响应
3. `response_key` miss → **fallback 到桶内最后插入的记录**（不是 404）

「最后插入」的精确口径：数据按类型段序 `MITMPROXY → MCP → USER` 载入，段内
`created_at/id` 正序，同键后者覆盖前者。因此桶内末位 = **存在的最高优先级段里最新
创建的记录**：

- 桶里有 USER（界面手动创建）记录 → fallback 恒为最新 USER 记录，MCP 建的兜底抢不过
- 同 `(request_key, response_key)` 重复创建 → 后建记录覆盖先建的

## 4. TEST_GROUP 遮蔽

存在启用的测试组（TEST_GROUP）时，组数据在同 `(request_key, response_key)` 处遮蔽
base 数据：

- 组内精确命中 → 返回组记录
- 组内 miss 且 base 有同 request_key → 落回 base 正常解析
- 组内 miss 且 base 无同 request_key → 组内末位 fallback

`list_mock_apis` 默认不返回 TEST_GROUP 数据（显式 `api_type='TEST_GROUP'` 可查）。
发现「数据明明对却不命中」时，考虑是否有启用组在遮蔽。
组管理工具与完整工作流见 [TEST_GROUPS.md](TEST_GROUPS.md)。

## 5. enabled 语义

`enabled=False` 的记录**完全不进匹配 map**：数据在库里但对请求不可见。
「建好却不命中」先查 enabled。

## 6. 命中后返回什么

- **透传语义**：命中后 `response` 字段原文即 HTTP 响应体（JSON）。mock 层
  **不追加任何信封**——不存在默认的 `{status_code, data, status_msg}` 包装；
  唯一例外是 request_key 未命中时的 `404 {"error":"No valid mock data"}`。
  信封形状属于目标应用的 API 契约，由你在 `response` 里自行书写
- 有 enabled 变体且请求带 `Mock-Server-Device-Id` → 走变体序列（见 VARIANTS.md）
- 否则 → 返回记录的 `response` 主响应
- 延时：记录 `timeout > 0` 优先于全局 response_delay
- 静态资源重写：响应文本中扩展名命中 `include_files` 配置的 URL 会被按 basename
  重写为 `http://<host>:<port>/static/<file>` 指向本地 `work_dir/static`
  （详见 [CRUD_GUIDE.md](CRUD_GUIDE.md) §9）
