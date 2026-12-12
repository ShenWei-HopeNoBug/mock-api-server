# dataManager 两主表按 ID 精确查询桥协议扩展方案（Qt 侧）

> 关联文档：web 侧实施见 `mock-api-server-web-v3` 仓 `docs/plans/v0_1_6/data-manager/id-query-filter-plan.md`
> 状态：已实施
> 范围：`app_types/{db_types,app_gui_types}.py` / `lib/db/{api_data,test_group}.py` / `qt_win/mitmproxy_data_edit_dialog.py` / `docs/reference/QT_BRIDGE.md` / `tests/lib/db/{test_api_data,test_test_group}.py`

## 1. 背景与范围

web 侧 outputManager / testGroupManager 两主表均已展示「ID」列并配 CopyIcon（web 仓 `id-column-display-changes` 已实施），但搜索表单无 id 筛选项——拿到 id 无法反向定位行。为打通「复制 id → 粘贴定位」闭环，给 `/mock_data/list`、`/mock_data/batch_delete`、`/test_group/page` 三条既有协议各增量一个 `id` 可选参数（精确匹配）。

**本仓做**：`ApiQuery`/`TestGroupQuery` 各 + `id` key；`_build_api_where`/`_build_test_group_where` 各 + `id = ?` 分支；三个 handler query dict 映射行；`QT_BRIDGE.md` 登记；测试用例。

**本仓不做**：web 侧 UI 与表单配置（见 web 仓方案）；`/test_group/detail` 组内条目筛选（全量返回，如需走前端本地过滤另行评估）；id 模糊/前缀匹配；输入空格处理（web 侧决策不做 trim）。

## 2. 决策汇总

| 决策点 | 结论 |
|---|---|
| 匹配语义 | **精确匹配 `id = ?`**——id 为 UUID 整串，使用场景即整串粘贴定位；与 `capture_session_id`/`group_id` 精确匹配惯例一致 |
| id 与其他筛选条件 | **AND 取交集**，无特判——与 `_build_*_where` if-追加语义天然一致；`api_types` 白名单隔离 TEST_GROUP 条目的既有职责不变 |
| batch_delete 同步 | **同批加 `id`**——web 侧批量删除复用 `searchForm.value` 直通 `/mock_data/batch_delete`；若只扩 list 不扩 batch_delete：按 id 筛出 1 条 → 批删忽略 id 按其余宽条件误删多行 |
| 输入空格 | **不处理**——CopyIcon 复制的 id 无空白，粘贴带空格即查 0 结果，可接受边界；后续需要再由 web 侧 trim 补正 |
| 查询 key 命名 | 协议 params 与查询对象同名 `id`——与 `group_id`/`capture_session_id`「查询 key 即协议字段」风格对齐 |

## 3. 协议契约（权威定义，web 侧以本节为准）

| 请求名 | 新增参数 | 返回 | 备注 |
|---|---|---|---|
| `/mock_data/list` | `id?: string` | 不变 `{list, total, page_num, page_size}` | id 精确匹配，与其余筛选 AND |
| `/mock_data/batch_delete` | `id?: string` | 不变 `{affected_count}` | id 计入「有效筛选条件」判定 |
| `/test_group/page` | `id?: string` | 不变 `{list, total, page_num, page_size}` | `g.id` 精确匹配 |

## 4. DB 层增量

| 位置 | 改动 |
|---|---|
| `lib/db/api_data.py::_build_api_where` | `api_id = query.get('id')` → `if api_id: where_clauses.append('id = ?'); sql_params.append(api_id)` |
| `lib/db/test_group.py::_build_test_group_where` | `group_id = query.get('id')` → `if group_id: where_clauses.append('g.id = ?'); sql_params.append(group_id)`（带 `g.` 表别名） |

`get_api_list`/`get_api_count`/`get_api_list_page`/`batch_delete_api` 复用同一 where 构建，自动获得 id 过滤能力；`batch_delete_api`「无筛选拒绝执行」守卫兼容（id 即有效条件之一）。

## 5. 类型与参数

- `app_types/db_types.py`：`ApiQuery` + `id: Optional[str]`（api_data 行 id 精确匹配，空串/None 不筛选）；`TestGroupQuery` + `id: Optional[str]`（注释同义）。
- `app_types/app_gui_types.py`：`GetMockDataPageParams` / `BatchDeleteMockDataParams` / `GetTestGroupPageParams` 各 + `id: Optional[str]`，注释「记录 id 精确匹配，不传表示不筛选」。

## 6. Handler（`qt_win/mitmproxy_data_edit_dialog.py`）

- `_handle_get_mock_data_page` / `_handle_batch_delete_mock_data` / `_handle_get_test_group_page`：query dict 各 + `'id': params.get('id') or None`（`or None` 风格对齐既有字段）。

## 7. `docs/reference/QT_BRIDGE.md` 登记

`/mock_data/list`、`/mock_data/batch_delete`、`/test_group/page` 三行 params 要点补 `id`（§3 契约同构）。

## 8. 测试

| 用例 | 断言 |
|---|---|
| api_data id 精确匹配 | 命中单行、他行不命中；不存在 id → 空列表 |
| api_data id + 其他条件 AND | 交集语义（id 命中但 type 不符 → 空） |
| batch_delete 按 id | 仅删该行并级联其变体；id 单独构成有效条件（不触发「无筛选拒绝」） |
| test_group id 精确匹配 | 命中单组；`item_count` 计数不受影响 |

`tests/lib/db/test_api_data.py` / `tests/lib/db/test_test_group.py` 补用例，镜像 `capture_session_id`/`name_like` 既有写法。

## 9. 影响面（本仓）

| 文件 | 改动 |
|---|---|
| `app_types/db_types.py` | `ApiQuery`/`TestGroupQuery` 各 + `id` key |
| `app_types/app_gui_types.py` | 三个 Params TypedDict 各 + `id` |
| `lib/db/api_data.py` | `_build_api_where` + `id = ?` 分支 |
| `lib/db/test_group.py` | `_build_test_group_where` + `g.id = ?` 分支 |
| `qt_win/mitmproxy_data_edit_dialog.py` | 三 handler 各 + 一行映射 |
| `docs/reference/QT_BRIDGE.md` | 协议表三行补 `id` |
| `tests/lib/db/{test_api_data,test_test_group}.py` | 补用例 |

**零改动**：`module/mock_server.py`、`module/mcp_server.py`、`lib/app_lib.py` 等 `ApiQuery` 既有消费方（total=False 不传 id）；`get_api_detail`/`/test_group/detail`；schema、信封格式、`web-v3` 构建产物。

**版本配套**：`id` 为可选增量字段——新 web + 旧 Qt 参数被忽略（id 筛选静默不生效）、旧 web + 新 Qt 无感；按发布红线仍同批落地。

## 10. 实施节奏

与 web 侧同批落地。完成 → 报验收 → 等确认 → commit。**不自动提交**。

## 11. 验收

```bash
uv run ruff check .    # 归零
uv run pytest          # 全绿
```

| 项 | 方式 |
|---|---|
| id 精确匹配 | 新增用例 + 手测：桥调用传/不传/错配 id |
| 组合筛选 | 用例覆盖 id AND 其他条件交集 |
| 存量回归 | 不传 id 时三协议行为不变；批删无条件仍被拒绝 |

## 12. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12-09 | 全量实施 | `ApiQuery`/`TestGroupQuery` +`id`；`_build_api_where`/`_build_test_group_where` +`id = ?` 分支；三 handler +`id` 映射行；`QT_BRIDGE.md` 三行登记；`test_api_data`/`test_test_group` 各 +1 用例 | ruff 0 error；pytest 全量 262 passed / 1 skipped；`QT_BRIDGE.md` 顺手补 `/mock_data/list` 行漏登记的 `capture_session_id` |

## 13. 方案修正

| 日期 | 修正内容 | 原因 |
|---|---|---|
| — | — | — |
