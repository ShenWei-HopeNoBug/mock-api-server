---
name: mock-crud-guide
description: mock-api-server MCP 工具参数语义与边界数据集配方 CRUD guide：params 匹配键语义、查重与遮蔽规避、末位 fallback 兜底、批量改造工作流
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# CRUD 指南（造数据前必读）

机制细节见 [MATCH_MECHANISM.md](MATCH_MECHANISM.md)，本篇讲「怎么把意图翻译成工具调用」。

## 1. 心智模型

- `params` 是**匹配键**：客户端请求参数与它精确相等才命中这条记录
- 一条 api 记录 = (url 的 path, method, request_content_type, params) 唯一定位的一个响应
- 覆盖边界 = 同 (path, method, ct) 下建多条不同 params 的记录（同桶共存）
- 变体 = 同一命中键下的**有序响应序列**（见 [VARIANTS.md](VARIANTS.md)），不是按条件分流

## 2. create_mock_api 参数语义

| 参数 | 语义 |
|---|---|
| `url` | 只取 path 参与匹配；域名可填真实地址便于辨识，不影响命中 |
| `method` | `GET` / `POST` |
| `params` | **期望客户端携带的参数**（JSON 字符串或对象均可）：GET→query dict；POST→按 ct 对应的 body/form dict；query/form 值写字符串（`{"page":"1"}` 不是 `{"page":1}`） |
| `response` | 响应体（JSON 字符串或对象均可） |
| `enabled` | `False` 的记录不进匹配 map，等于不存在 |
| `timeout` | 该记录的响应延时（毫秒），0 不限；>0 时优先于全局延时 |
| `request_content_type` | 必须与客户端实际 Content-Type 归一化结果一致；GET 固定 `NONE` |

## 3. 配方：边界数据集

「同一接口不同入参返回不同响应」→ 同 url/method/ct 多条不同 params 记录：

```python
create_mock_api(url='https://api.x.com/users', method='GET',
                params='{"page":"1"}',   response='{"data":[...第1页...]}')
create_mock_api(url='https://api.x.com/users', method='GET',
                params='{"page":"999"}', response='{"data":[]}')
create_mock_api(url='https://api.x.com/users', method='GET',
                params='{"page":"abc"}', response='{"code":400,"msg":"bad page"}')
```

## 4. 配方：兜底/默认响应

`response_key` miss → 桶内**末位**记录（不是 404）。要让杂散请求落到你的兜底：

- 兜底项在其类型段内**最后创建**——先把全部精确项建完，最后建兜底
- 桶内已存在 USER 记录时末位恒属 USER 段，MCP 兜底抢不过（只能保证精确命中）；
  此时换独立 path 比争抢更干净
- 建完兜底后再往同桶加记录，新记录会抢走末位——兜底项应是该桶的最后一次 create

## 5. 查重与遮蔽规避

造之前先 `list_mock_apis(url_like='<path 关键词>', method=...)` 看桶里有什么：

- 同 (path, method, ct, params) 已有 **USER** 记录 → 你的 MCP 记录被遮蔽永不命中，
  不要硬撞，换 path 或先与用户确认
- 已有 MCP/MITMPROXY 同键记录 → 你后建的覆盖它（建重了不报错，是静默覆盖）
- 有启用 TEST_GROUP 时你的数据可能被组遮蔽（查 `list_mock_apis(api_type='TEST_GROUP')`）

## 6. 生效时机

写入即入库，但运行中的 mock 服务是**启动时快照**——改完需用户在主界面重启 mock
服务才命中。批量改完一次重启，不要改一条验一条。详见
[LIFECYCLE.md](LIFECYCLE.md)。

## 7. 工具组合速查

| 目的 | 调用 |
|---|---|
| 浏览/查重 | `list_mock_apis` → `get_api_detail` |
| 造边界集 | 多条 `create_mock_api`（不同 params） |
| 造序列响应 | `create_mock_api` + 多个 `create_response_variant` |
| 改响应/参数 | `update_mock_api` / `update_response_variant` |
| 清理 | `delete_mock_api`（级联删全部变体）/ `delete_response_variant` |
| 复用 | `copy_mock_api`（副本 enabled=False 且无变体）/ `copy_response_variant` |
| 取静态资源 | `list_mock_assets`（本地可用图片/视频清单与 URL，见 §9） |

## 8. 测试组内条目

组内条目（`type='TEST_GROUP'`）与普通条目同一套工具：`update_mock_api` /
`delete_mock_api` / 变体四件套按 id 操作；`create_mock_api(..., group_id=<组id>)`
直接建组内条目；`list_mock_apis(api_type='TEST_GROUP', group_id=<组id>)` 查单组
清单。组本身的管理（建/启/停/拷入/删）用 `*_test_group` 工具集——详见
[TEST_GROUPS.md](TEST_GROUPS.md)。

## 9. 静态资源引用（图片/视频等）

响应里需要图片/视频地址时，**先 `list_mock_assets()` 取本地可用资源**，不要编造
不可达外链。两种写法：

| 写法 | 说明 |
|---|---|
| **直写返回的 `url`（首选）** | `files[].url` 即 `http://127.0.0.1:<mock_port>/static/<file>`；消费端是手机等其他设备时用 `lan_base_url` 或传 `use_lan_ip=true` |
| 写任意合法 URL（次选） | 响应返回前扩展名命中 `include_files`（默认仅 `.png/.jpg/.jpeg/.gif/.webp`）的 URL 会被按 basename 重写指向本地 static 目录——文件名必须真实存在，否则 404 |

注意：视频扩展名默认**不在**重写名单，必须直写 `url`；仅 static 顶层文件可被
服务（子目录文件不出现在清单）；清单按 mtime 倒序分页返回，条目多时用
`name_like` 检索或按 `has_more` 翻页；清单为空时按 `static_dir` 提示用户放文件。

## 10. 空库起步：response 结构从哪来

`response` 原样透传为 HTTP 响应体（见
[MATCH_MECHANISM.md](MATCH_MECHANISM.md) §6）——写进什么返回什么，mock 层
不加信封。所以「response 怎么写」拆成两半：

- **记录形态**（哪些字段、什么类型）→ 本篇 §2 参数表与下方样例已覆盖
- **响应契约**（信封形状、字段命名、错误码约定）→ 属于被 mock 的目标应用，
  mock 层不定义；按以下顺序 grounding：

1. `list_mock_apis(url_like='<path 关键词>')` 查同 path / 相似接口 →
   `get_api_detail` 看既有 `response`。`type='MITMPROXY'` 的抓包记录是真实
   线上响应，是契约的最可信参考；USER/MCP 手造记录次之
2. 列表为空 = 空库常态，不是异常——直接按下方样例的记录形态造数
3. 契约未知时：向用户索要一份目标接口的真实响应样例；拿不到则按客户端
   代码或通用约定构造，并在交付时**向用户声明假设**——不要编造后默认正确
4. 不要到应用安装目录 / 打包 exe 里找响应结构：mock 行为与契约以本套文档
   为准，exe 目录里没有你需要的答案

### 端到端对照样例

```python
create_mock_api(
    url='https://api.example.com/user/info', method='GET',
    params='{"uid":"1001"}',
    response='{"status_code":0,"data":{"name":"Alice"},"status_msg":"ok"}',
)
```

```bash
curl "http://127.0.0.1:<mock_port>/api/user/info?uid=1001"
# 线上 body（mock 服务重启后实际返回）：
# {"status_code":0,"data":{"name":"Alice"},"status_msg":"ok"}
```

对照要点：线上 body = 你写的 `response` 原文。示例里的信封是**演示目标
应用契约的写法**，不是 mock 层加的——不写就没有。
