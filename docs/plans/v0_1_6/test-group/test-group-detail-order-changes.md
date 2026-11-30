# 测试组详情 items 改创建时间倒序

> test-group-plan 的增量修正：`get_test_group` 组内条目由 `created_at/id` 正序改为倒序，对齐全站表格页口径；mock 匹配语义不受影响。

## 1. 变更动机

组详情页（`/test_group/detail`）items 原按 `created_at ASC, id ASC` 正序返回，与数据列表页（`get_api_list_page(reverse=True)`）、组列表页（`ORDER BY created_at DESC, id DESC`）的倒序口径不一致，最新拷入的条目沉在列表底部。

## 2. 变更内容

`lib/db/mock_db.py` `_fetch_group_items`：`get_api_list(...)` 补 `reverse=True`，docstring 更新为「按 created_at/id 倒序返回」并标注仅供详情展示。

**不改 mock 匹配层**：`module/mock_server.py` `create_api_map` 直接调 `get_api_list(ApiQuery(api_type='TEST_GROUP', enabled=True, group_id=...))` 正序建 `group_map`，不经 `_fetch_group_items` hook；「后者覆盖前者」（同 key 最新创建者生效）语义完全保留。

**web-v3 侧**：详情页渲染 `res.items` 原样顺序，零逻辑改动；仅 header tooltip 补一行生效顺序说明（见 web-v3 仓 `detail-items-order-changes.md`）。

## 3. 影响面

- 单文件单行改动：`lib/db/mock_db.py` `_fetch_group_items`；
- `_fetch_group_items` 唯一调用方 `get_test_group`，唯一生产消费方 `/test_group/detail`（`qt_win/mitmproxy_data_edit_dialog.py`），桥契约字段不变、仅 items 顺序变，向后兼容；
- mock 匹配、base_map 遮蔽规则、组启用/拷入链路全部不动；
- `tests/lib/db/test_test_group.py` 新增 `test_get_test_group_items_desc_order` 断言倒序。

**UX 语义翻转（接受项）**：同匹配条件（Url/Method/Content-Type/Params 完全一致）多条时，生效者表述由「列表最下面那条」变为「列表最上面（序号最小）那条」；实际命中仍是创建时间最新者，行为不变。

## 4. 实施记录

| 日期       | 步骤                                                                     | 结果                                                        | 备注   |
| ---------- | ------------------------------------------------------------------------ | ----------------------------------------------------------- | ------ |
| 2026-11-30 | `mock_db._fetch_group_items` 补 `reverse=True` + docstring 更新          | `pytest tests/lib/db/test_test_group.py` 22 过；ruff 0 错 | 未提交 |
| 2026-11-30 | `test_test_group.py` 新增 `test_get_test_group_items_desc_order`          | 同上                                                        | 未提交 |

## 方案修正

无。
