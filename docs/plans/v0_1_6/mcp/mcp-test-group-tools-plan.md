# 测试组 MCP 工具面开发方案

> 关联文档：[test-group-plan](../test-group/test-group-plan.md) §11「MCP 工具面」缓办项（本方案收口该遗留）、[mcp-agent-guide-plan](mcp-agent-guide-plan.md)（引导体系，文档面同批扩展）
> 状态：待实施
> 范围：`module/mcp_server.py` / `app_types/db_types.py` / `appServer/static/docs/mcp/` / `tests/module/test_mcp_server.py` / `CHANGELOG.md`

## 1. 背景与范围

测试组（TEST_GROUP）功能已落地：DB 层 `TestGroupMixin` 十方法、Qt Bridge `/test_group/*` 八端点、匹配层「启用组单份快照 + 遮蔽解析」。**MCP 侧零暴露**——agent 无法建组/启停/灌数，只能凭 `list_mock_apis(api_type='TEST_GROUP')` 看到数据。

**本期做**：组管理 9 工具 + `create_mock_api`/`list_mock_apis` 各 1 参数扩展 + docs/mcp 文档集扩展。

**本期不做**：`pinned_variant_id`、`__mock_did`、编排期结构（与 MCP 面正交，随各自期设计）；组 item 编辑/删除/变体操作**不新增工具**（复用现有 `update_mock_api`/`delete_mock_api`/variant 四件套，组 item 本质是 `api_data` 行，按 id 直通）。

## 2. 决策汇总

| 决策点 | 结论 |
|---|---|
| enable/disable 形态 | 拆两工具（`enable_test_group`/`disable_test_group`），与 DB/桥协议同构，自描述零歧义 |
| 组内造数入口 | `create_mock_api` 加 `group_id` 扩展（UI 有组内直建先例）；`copy_api_to_test_group` 仍是主入口（快照语义） |
| `copy_api_to_test_group` enabled 默认 | `True`——对齐「组详情拉取默认启」先例；拷入是显式动作 |
| 当前启用组查询 | 独立 `get_enabled_test_group` 工具（「当前谁在遮蔽」高频探针，一行直达） |
| `delete_test_group` 级联防护 | 不加 confirm 参数——docstring 重警告；agent 写操作本有用户确认兜底 |
| 组拷贝命名 | `copy_api_to_test_group`——与 `copy_mock_api`/`copy_response_variant` 先例一致，语义准确（是拷不是移） |
| 组存在校验 | `insert_api` 不校验 `group_id`——悬空归属会造出永不装载的孤儿行，校验做在 MCP 层 |

## 3. 工具契约

### 3.1 新增工具（9 个）

| 工具 | 参数 | 底层 | 返回 |
|---|---|---|---|
| `list_test_groups` | `name_like?` `enabled?` `page_num=1` `page_size=20` | `get_test_group_count` + `get_test_group_list_page` | `PaginatedTestGroupList`（含 item_count） |
| `get_test_group` | `group_id` | `get_test_group` | `Optional[TestGroupDetail]`（组字段+items） |
| `get_enabled_test_group` | — | `get_enabled_test_group_summary` | `Optional[TestGroupSummary]` |
| `create_test_group` | `name`（必填） | `insert_test_group`，operator='MCP' | `_mcp_result` + `id`；enabled 恒 0 起步 |
| `update_test_group` | `group_id` `name` | `update_test_group`（仅 name 可改） | `_mcp_result` |
| `delete_test_group` | `group_id` | `delete_test_group`（一事务级联：variants→items→组行） | `_mcp_result`，docstring 重警告级联 |
| `enable_test_group` | `group_id` | `enable_test_group` | `_mcp_result`；docstring 强调原子顶替/全局至多一个启用 |
| `disable_test_group` | — | `disable_test_group` | `_mcp_result` |
| `copy_api_to_test_group` | `api_id` `group_id` `copy_variants=True` `enabled=True` | `copy_api_to_group` | `_mcp_result` + `id`；源不限类型（组→组=移组路径） |

实现全部是薄封装：`MockDBCache.get(self.work_dir)` → 透传 → mutation 走 `_mcp_result`（自动带 `requires_restart`，组启用态同为冻结语义）/query 原样返回。docstring 与现有工具同构（用途/机制要点/前置/Args/Returns）。

### 3.2 既有工具扩展

```python
# create_mock_api 追加参数
group_id: Annotated[Optional[str],
  "测试组 ID；传入则记录创建为 TEST_GROUP 组内条目（组须已存在）"] = None

# 函数体 insert 前
if group_id is not None:
    if db.get_test_group_count({'id': group_id}) == 0:
        return _mcp_result(_fail(BIZ_DATA_NOT_FOUND, f'测试组不存在: {group_id}', id=None))
    record['type'] = 'TEST_GROUP'
    record['group_id'] = group_id
```

```python
# list_mock_apis 追加参数 + 透传（ApiQuery.group_id 字段已存在）
group_id: Annotated[Optional[str],
  "所属测试组 ID 精确过滤；配合 api_type='TEST_GROUP' 查单组清单"] = None
if group_id is not None:
    query['group_id'] = group_id
```

### 3.3 不新增工具的能力（文档讲清）

- 组 item 改/删：现有 `update_mock_api`/`delete_mock_api`（`group_id`/`type` 创建后不可变由 db 合并排除强制）
- 组内变体：现有 variant 四件套（按 `api_data_id`/`variant_id` 操作）
- 组 item 查询：`list_mock_apis(api_type='TEST_GROUP'[, group_id])`

## 4. 类型层

`app_types/db_types.py` 补（对齐 `PaginatedApiList`/`PaginatedVariantList` 先例）：

```python
class PaginatedTestGroupList(TypedDict):
  total: int; page_num: int; page_size: int; has_more: bool
  list: List[TestGroupSummary]
```

`mcp_server.py` imports 补：`BIZ_DATA_NOT_FOUND`、`TestGroupRecord`/`TestGroupDetail`/`TestGroupSummary`/`PaginatedTestGroupList`。

## 5. 文档面（docs/mcp/ 五改一新）

| 文件 | 改动 |
|---|---|
| **`TEST_GROUPS.md`（新增，<8KB）** | frontmatter `name: mock-test-groups`；概念（场景快照集）/数据模型（组行+TEST_GROUP item+`group_id` 不可变）/启用语义（全局单启+原子顶替+`disable` 全清）/命中指针→MATCH_MECHANISM §4/生效模型（启用态+组内数据全冻结→重启）/**SOP**（建组→`copy_api_to_test_group` 或 `create_mock_api(group_id)` 灌数→`enable_test_group`→提示用户重启→验证）/组 item 用现有工具操作/delete 级联警告/休眠组零内存 |
| `INDEX.md` | 地图 +1 行 |
| `MATCH_MECHANISM.md` | §4 尾加指针「组管理工具与完整工作流见 TEST_GROUPS.md」 |
| `LIFECYCLE.md` | 需重启清单补「测试组启用/停用/组内数据增删改」 |
| `CRUD_GUIDE.md` | 组 item 一小节：复用同套工具、`api_type='TEST_GROUP'`+`group_id` 查询口径、`create_mock_api(group_id)` 直建 |
| `MCP_SERVER_INSTRUCTIONS` | +1 行：「测试组（TEST_GROUP）：启用组数据在同 key 处遮蔽 base；组管理与工作流见 get_mock_guide('TEST_GROUPS')」 |

## 6. 测试（`tests/module/test_mcp_server.py` 追加）

**新范式**：`McpServer(work_dir=tmp_work_dir)` + `tool.fn(**args)` 直调——经真实 SQLite 的工具级集成测试。复用 `tests/conftest.py` 的 `tmp_work_dir` fixture + `MockDBCache.close_all` teardown。

| 用例组 | 覆盖 |
|---|---|
| 组 CRUD | create→list/get 可见、enabled=False 起步；update 仅改 name；不存在 id 的错误路径 |
| 启用语义 | enable→get_enabled 命中；换组 enable→原子顶替（全局唯一 enabled=1）；disable→None |
| 级联删 | 组内 items+variants 全清、组行消失 |
| `copy_api_to_test_group` | 带变体保序保 enabled 态/不带变体；组→组移动；源缺失/组缺失错误 |
| `create_mock_api(group_id)` | 落库 type='TEST_GROUP'+归属；**悬空 group_id 被拒**（校验回归锚点） |
| `list_mock_apis` 扩展 | `api_type='TEST_GROUP'`、`group_id` 过滤、组 item 不漏进默认白名单 |
| 现有工具操作组 item | `update_mock_api`/`delete_mock_api` 对 TEST_GROUP 行正常 |
| mutation 返回 | `requires_restart` 存在 |

## 7. 影响面矩阵

| 面 | 影响 | 级别 |
|---|---|---|
| `module/mcp_server.py` | +9 工具、+2 参数、+imports | 中，纯 additive |
| `app_types/db_types.py` | +`PaginatedTestGroupList` | 极小 |
| mock 命中链路（mock_server/server_lib） | **零改动** | 无 |
| DB 层（`lib/db/*`） | **零改动**——全复用现有 Mixin | 无 |
| Qt UI / Qt Bridge | 不动（协议面已齐，MCP 面是旁路） | 无 |
| MCP 协议面 | +9 tools；两工具各 +1 optional 参数 | additive 兼容 |
| 危险面 | `delete_test_group` 级联是唯一新增大杀伤操作——docstring 警告；组 item 可删改风险面本已存在 | 已声明 |
| docs/mcp | +1 篇 +4 处联动 | 低 |
| 运行时 | 无新进程；组数据走同一 `mock.db` | 无 |
| 分发 | docs 随 appServer 拷贝；无构建改动 | 无 |
| web-v3 仓 | **零改动** | 无 |

## 8. 实施顺序

1. `db_types.py` `PaginatedTestGroupList` + `mcp_server.py` imports
2. 9 工具注册 + `create_mock_api`/`list_mock_apis` 扩展
3. 测试（tool.fn 集成 + 边界）
4. `TEST_GROUPS.md` + 四处联动 + instructions 一行
5. 门禁：`ruff check .` 归零 + `pytest` 全绿 → `CHANGELOG.md`

## 9. 边界与失败模式（写进 docstring/文档）

| 场景 | 行为 |
|---|---|
| enable/delete 不存在组 | `success=False` + `记录不存在` |
| copy 源 api/目标组缺失 | `success=False` + 具体错误 |
| `create_mock_api(group_id=悬空)` | `success=False` + `测试组不存在`（新增 MCP 层校验） |
| 启用组后未重启 | 命中行为不变（冻结语义，全工具一致） |
| 组 item 被 `update_mock_api` 改 url/method | 允许，与同表数据同一规则 |
| delete 启用中的组 | 级联全清；运行中命中不变（冻结），重启后组消失 |

## 10. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12 | 类型层 + 9 工具 + 2 扩展 + 测试 + 文档 | ruff 0 错误；pytest tests/module/test_mcp_server.py 43 passed；全量 pytest 全绿 | —— |

## 11. 方案修正

| 日期 | 修正内容 | 原因 |
|---|---|---|
