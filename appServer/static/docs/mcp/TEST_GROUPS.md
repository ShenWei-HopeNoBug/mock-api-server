---
name: mock-test-groups
description: mock-api-server 测试组 test groups（TEST_GROUP）：命名场景数据集、全局单启与原子顶替、启用组快照遮蔽 base 数据、组工具与组内条目操作、重启生效 SOP
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# 测试组（TEST_GROUP）

测试组 = 一组 mock 接口数据（含变体）的**命名集合**。一键启用后，组内数据在同
`(path, method, content-type, params)` 键处**遮蔽底层数据**；停用即恢复。典型用途：
一次回归场景（「登录失败流」「边界页码集」）需要一批临时响应，用完整体撤掉，
而不动 base 数据。

## 1. 数据模型

- `test_group` 行：id / name / enabled / operator / 时间戳
- 组内条目 = `api_data` 行，`type='TEST_GROUP'`、`group_id` 指向组；**创建后
  `type` 与 `group_id` 不可变**（「移组」= `copy_api_to_test_group` 进新组 +
  `delete_mock_api` 删旧条目）
- 组内条目可以有自己的响应变体，机制与 base 完全相同（见
  [VARIANTS.md](VARIANTS.md)）

## 2. 启用语义

- **全局至多一个启用组**。`enable_test_group` 是原子顶替：目标启用，其余全停
- `disable_test_group` 无参清掉全部启用态
- 组 item 同样要 `enabled=True`：**组启用 ∧ 条目启用** 才参与遮蔽

## 3. 命中语义

机制全文见 [MATCH_MECHANISM.md](MATCH_MECHANISM.md) §4，要点：

- 启用组的条目在 mock 服务**启动时**装成独立快照（组路径零 DB 读取）
- 组内精确命中 → 组响应；组内 miss 且 base 有同 `request_key` → 落回 base 正常解析；
  base 无同键 → 组内末位 fallback
- 组内 `request_key` miss → 该请求完全走 base 解析（组不挡别人的桶）

## 4. 工具清单

| 目的 | 调用 |
|---|---|
| 浏览组（含启用态、条目数） | `list_test_groups` |
| 组详情（含条目） | `get_test_group` |
| 当前启用组探针 | `get_enabled_test_group` |
| 建组 | `create_test_group`（初始停用） |
| 改名 | `update_test_group` |
| 启用 / 停用 | `enable_test_group` / `disable_test_group` |
| 拷入条目（主入口） | `copy_api_to_test_group`（`copy_variants`、`enabled` 可选） |
| 组内直建 | `create_mock_api(..., group_id=<组id>)` |
| 组内条目改/删 | `update_mock_api` / `delete_mock_api`（与普通条目同一套） |
| 组内变体 | `create_response_variant` 等四件套，按 `api_id`/`variant_id` |
| 组查询 | `list_mock_apis(api_type='TEST_GROUP', group_id=...)` |
| 删组 | `delete_test_group` —— **级联删组内全部条目与变体，不可恢复** |

## 5. 工作流 SOP

1. `create_test_group(name)` → 得到 `group_id`
2. 灌数据：`copy_api_to_test_group(api_id, group_id)` 拷存量条目；
   或 `create_mock_api(..., group_id)` 直建组内条目（组须已存在，否则报错）
3. 需要改组内条目：用 `get_test_group(group_id)` 拿 item id，
   用 `update_mock_api` / variant 工具改（组 item 与普通条目同一套工具）
4. `enable_test_group(group_id)` 启用
5. **提示用户在主界面重启 mock 服务**——启用态与组内数据全部按「启动即冻结」
   生效；用户重启并告知后，再 curl 验证（模板见 [LIFECYCLE.md](LIFECYCLE.md)）
6. 场景结束：`disable_test_group` → 提示重启 → 可选 `delete_test_group`

## 6. 注意

- `list_mock_apis` 默认**不返回**组数据；查组条目用
  `api_type='TEST_GROUP'`（可再带 `group_id`）
- 「数据明明对却不命中」时先查 `get_enabled_test_group`：可能有启用组在遮蔽
- 休眠组零内存占用；只有启用组被装载
