# 测试组手工新增 api 条目：`/test_group/create_api`

> test-group-plan 的增量变更：桥协议新增 `/test_group/create_api` 纯增量端点，支持在组详情页手工创建 `type='TEST_GROUP'` 的组内 api 条目；顺带收紧 `/mock_data/create` 的 type/operator 注入隐患。web 侧消费方方案见 `mock-api-server-web-v3` 仓 `detail-add-api-changes.md`。

## 1. 变更动机

组详情页当前只有「从已有接口拷入」一条录入路径（`/test_group/copy_into` 复制既有 api_data），无法在组内凭空手写接口。本期提供手工新增通道：产物与拷入同构（`type='TEST_GROUP'` + `group_id` 归属），仅数据源由复制改为表单直录。

## 2. 命名决策

采用 **`/test_group/create_api`**：

| 候选                      | 结论   | 理由                                                                                                      |
| ------------------------- | ------ | --------------------------------------------------------------------------------------------------------- |
| `/test_group/create_api`  | 采用   | `api` 是资源类型词，对齐 `api_id`/`api_data`/`copy_api_to_group`；将来组引入编排等非 api 成员可并列不冲突 |
| `/test_group/create_item` | 淘汰   | `item` 是成员资格词汇（`items`/`item_count`），不指代资源类型，扩展后歧义                                   |
| `/test_group/create`      | 不可用 | 已被「建组」占用，靠入参区分资源动作违反一端点一动作                                                      |
| `/test_group/item/create` | 淘汰   | 层级式破坏 `/namespace/action` 扁平约定                                                                   |
| `/mock_data/create` 透传  | 淘汰   | 命名空间属 base 数据域，且依赖隐式覆盖口子（§3.3 同批封死）                                                |

`item`/`items`/`item_count` 等集合语义词汇保留不动。

## 3. 变更内容

### 3.1 桥契约（纯增量）

| 端点                    | 请求参数                                                                             | 响应              | 说明                                                             |
| ----------------------- | ------------------------------------------------------------------------------------ | ----------------- | ---------------------------------------------------------------- |
| `/test_group/create_api` | `group_id`（必填）+ `url`、`method`、`request_content_type`、`params`、`response`、`timeout`、`enabled`（均可选） | `{ id }`（新条目） | 手工新增组内 api 条目，type 固定 `TEST_GROUP`，operator 记 `USER` |

语义约定：

- `group_id` 缺失 → `BIZ_PARAM_MISSING`；组不存在 → `BIZ_DATA_NOT_FOUND`（对齐 `copy_api_to_group` 校验语义）；
- `url`/`method`/`request_content_type` 校验全复用 `insert_api`：url 必填、method ∈ {GET, POST}、content-type 白名单、GET 强制 `NONE`、params/response JSON 归一化；
- `enabled` 缺省走 `API_INSERT_DEFAULTS` 的 `True`（对齐组详情拉取入口默认启用语义）；
- `response_variant_ids=[]`，变体经 `/variant/*` 既有链路维护。

### 3.2 `app_types/app_gui_types.py`

`CopyIntoTestGroupParams` 后追加 `AddTestGroupApiParams`（total=False，`group_id` 为必填业务参数，其余 api 字段可选）。

### 3.3 `qt_win/mitmproxy_data_edit_dialog.py`

新增 handler（`_handle_add_*` 命名对齐 `_handle_add_mock_data`/`_handle_add_variant`）：

```python
def _handle_add_test_group_api(self, params: AddTestGroupApiParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    group_id = params.get('group_id', '')
    if not group_id:
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: group_id", id=None)
    if mock_db.get_test_group(group_id) is None:
      return _fail(BIZ_DATA_NOT_FOUND, f"目标测试组不存在: {group_id}", id=None)
    # type/operator 定尾强制覆盖，防前端注入；group_id 随 params 透传
    return mock_db.insert_api({**params, 'type': 'TEST_GROUP', 'operator': 'USER'})
```

- `_REQUEST_HANDLERS` 注册：`'/test_group/create_api': _handle_add_test_group_api`；
- 新增导入：`AddTestGroupApiParams`、`from lib.db.utils import _fail`、`from config.enum.BIZ_CODE import BIZ_DATA_NOT_FOUND, BIZ_PARAM_MISSING`；
- **不新增 db 方法**：校验复用 `insert_api` + `get_test_group`，handler 编排；TestGroupMixin 不反向调 ApiDataMixin（保持 `_fetch_group_items` hook 的隔离约定）。

### 3.4 `/mock_data/create` 顺带收紧（一行）

```python
# 现：{'type': 'USER', 'operator': 'USER', **params}   # params 在后可覆盖 type/operator
# 改：{**params, 'type': 'USER', 'operator': 'USER'}   # 定尾覆盖，防注入
```

现状下前端可经 `/mock_data/create` 传 `type='TEST_GROUP'+group_id` 绕过组校验直插组条目，同批封死。

### 3.5 `docs/reference/QT_BRIDGE.md`

`/test_group/copy_into` 行后追加 `/test_group/create_api` 端点行。

## 4. 影响面

| 范围                | 影响                                                                                       |
| ------------------- | ------------------------------------------------------------------------------------------ |
| 桥契约              | 纯增量端点，向后兼容；Qt/web 需配套发布（Qt 端点先行）                                     |
| mock 匹配           | 新条目默认启用，重启后进入 `group_map` 参与遮蔽；运行期无即时影响（启动即冻结）            |
| 编辑链路            | `update_api` 本就忽略 type/group_id，零影响                                                |
| 数据安全            | `batch_delete` 白名单排除 TEST_GROUP，手增条目不受误伤                                     |
| `insert_api`        | 行为不变，仅新增一条调用路径                                                               |
| `/mock_data/create` | 收紧为定尾覆盖：对外行为等价原意图（type/operator 恒为 USER），仅堵注入，无正常调用方受影响 |
| 组内覆盖语义        | 手增条目与拷入同构，同匹配条件按「created_at/id 倒序中最新创建者生效」既有规则参与竞争     |

## 5. 测试与验证

- `tests/lib/db/test_test_group.py` 补一条用例：`insert_api` 写 `type='TEST_GROUP'`+`group_id` → `get_test_group` items 收录且倒序位于首位（固化契约）；
- 回归 `pytest tests/` + `ruff check .`；
- 联调：web 侧新增提交 → 详情表序号 1 落位；启用组重启 mock 服务后请求命中遮蔽。

## 6. 已评估不采用

- `TestGroupMixin.insert_group_api` 独立 db 方法：`insert_api` 校验逻辑双写漂移风险 + Mixin 反向调用违例，handler 编排已够薄；
- 复用 `/mock_data/create` 或 `copy_into` 语义：命名空间错配 / 入参语义不符。

## 7. 实施记录

| 日期       | 步骤                                                                                          | 结果                                                      | 备注   |
| ---------- | --------------------------------------------------------------------------------------------- | --------------------------------------------------------- | ------ |
| 2026-11-30 | `AddTestGroupApiParams` + `_handle_add_test_group_api` + 注册 + QT_BRIDGE.md + `/mock_data/create` 收紧一行 | `pytest tests/` 全过；`ruff check .` 0 错               | 未提交 |
| 2026-11-30 | `test_test_group.py` 新增 `test_insert_group_api_item_desc_first` 固化契约                     | 同上                                                      | 未提交 |

## 方案修正

无。
