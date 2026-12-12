# -*- coding: utf-8 -*-
"""
数据库相关的类型定义
"""
from typing import List, NotRequired, Optional, TypedDict, Union


class ApiRecord(TypedDict, total=False):
  """
  API 数据写入参数

  用于 insert_api / update_api / batch_insert_api 的入参。
  total=False 表示所有字段可选，调用方按需传入。
  """
  id: str  # 记录唯一标识（upsert 时由代码生成，batch 时由外部传入）
  type: str  # 数据来源类型，如 'MITMPROXY' / 'USER' / 'MCP'，仅创建时生效，update 时忽略（保持创建时的值）
  url: str  # 请求 URL
  method: str  # HTTP 方法，仅支持 'GET' / 'POST'
  params: str  # 请求参数，JSON 字符串
  response: str  # 响应体，JSON 字符串
  response_variant_ids: List[str]  # 绑定的 response 变体 ID 列表，缺省为 []
  enabled: bool  # 是否启用（True 启用，False 禁用），缺省时默认启用
  timeout: int  # 超时时间（毫秒），0 表示不限制
  request_content_type: str  # 请求 content-type 枚举值，可选值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'；GET 请求固定为 'NONE'
  operator: str  # 最后更新者，如 'USER' / 'MCP'，每次 update 会变更为当前操作者，缺省为空字符串
  group_id: str  # 所属测试组 id，仅 type='TEST_GROUP' 行有意义；仅创建时生效，update 时忽略（创建后不可变），缺省为空字符串
  capture_session_id: str  # 抓包会话 id，仅抓包消费者写入的行有值；仅创建时生效，update 时忽略（创建后不可变），缺省为空字符串


class ApiData(TypedDict):
  """
  API 数据完整记录

  用于 get_api_list 的返回值，包含数据库中的全部字段。
  """
  id: str  # 记录唯一标识
  type: str  # 数据来源类型
  url: str  # 请求 URL
  method: str  # HTTP 方法，'GET' / 'POST'
  params: str  # 请求参数，JSON 字符串
  response: str  # 响应体，JSON 字符串
  response_variant_ids: List[str]  # 绑定的 response 变体 ID 列表
  enabled: bool  # 是否启用（True 启用，False 禁用）
  timeout: int  # 超时时间（毫秒），0 表示不限制
  request_content_type: str  # 请求 content-type 枚举值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'
  operator: str  # 操作来源，如 'USER' / 'MCP'，空字符串表示历史数据
  group_id: str  # 所属测试组 id，仅 type='TEST_GROUP' 行有值，base 类型行为空字符串
  capture_session_id: str  # 抓包会话 id，仅抓包来源行有值，其余来源为空字符串
  created_at: str  # 创建时间，格式 'YYYY-MM-DD HH:MM:SS.sss'
  updated_at: str  # 更新时间，格式 'YYYY-MM-DD HH:MM:SS.sss'


class ApiSummary(TypedDict):
  """
  API 数据精简记录（用于列表场景）

  相比 ApiData 去掉了 response、params、response_variant_ids 等可能较大的字段，
  适合列表浏览；需要完整信息时调用 get_api_detail 获取详情。
  """
  id: str  # 记录唯一标识
  type: str  # 数据来源类型
  url: str  # 请求 URL
  method: str  # HTTP 方法，'GET' / 'POST'
  enabled: bool  # 是否启用（True 启用，False 禁用）
  timeout: int  # 超时时间（毫秒），0 表示不限制
  request_content_type: str  # 请求 content-type 枚举值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'
  operator: str  # 操作来源，如 'USER' / 'MCP'，空字符串表示历史数据
  created_at: str  # 创建时间，格式 'YYYY-MM-DD HH:MM:SS.sss'
  updated_at: str  # 更新时间，格式 'YYYY-MM-DD HH:MM:SS.sss'


class PaginatedApiList(TypedDict):
  """
  分页 API 列表响应

  用于 list_mock_apis 工具的返回值，包含分页元信息和精简记录列表。
  """
  total: int  # 符合筛选条件的记录总数
  page_num: int  # 当前页码（从 1 开始）
  page_size: int  # 每页条数
  has_more: bool  # 是否还有更多数据
  list: List[ApiSummary]  # 当前页的精简记录列表


class ApiQuery(TypedDict, total=False):
  """
  API 数据查询过滤参数

  用于 get_api_list / get_api_list_page / get_api_count 的入参。
  total=False 表示所有字段可选，调用方按需传入。
  """
  api_type: Optional[str]  # 数据来源类型精确匹配，如 'USER' / 'MITMPROXY' / 'MCP'
  api_types: Optional[List[str]]  # 数据来源类型白名单（type IN (...)），与 api_type 同传时取交集；空列表/None 不筛选
  url_like: Optional[str]  # URL 模糊查询
  params_like: Optional[str]  # 请求参数模糊查询
  response_like: Optional[str]  # 响应体模糊查询
  method: Optional[str]  # HTTP 方法精确查询，'GET' / 'POST'
  request_content_type: Optional[str]  # 请求 content-type 枚举值精确查询: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'
  enabled: Optional[bool]  # 是否启用，True 启用，False 禁用，None 不筛选
  create_start_time: Optional[str]  # 创建时间区间起点，格式 'YYYY-MM-DD HH:MM:SS.sss'
  create_end_time: Optional[str]  # 创建时间区间终点，格式 'YYYY-MM-DD HH:MM:SS.sss'
  operator: Optional[str]  # 操作来源精确匹配，如 'USER' / 'MCP'
  group_id: Optional[str]  # 所属测试组 id 精确匹配，空字符串/None 不筛选
  capture_session_id: Optional[str]  # 抓包会话 id 精确匹配，空字符串/None 不筛选
  id: Optional[str]  # api_data 行 id 精确匹配，空字符串/None 不筛选


class ApiResponseUpdate(TypedDict):
  """
  抓包响应体批量更新项

  用于 batch_update_api_response 的入参：仅更新 response 与 updated_at，
  同 key 重复命中时其余字段皆是去重 key 成分，唯一变量是响应体。
  """
  id: str  # 已落库 api_data 行 id
  response: str  # 最新响应体，JSON 字符串


class ApiResponseVariantInsertRecord(TypedDict, total=False):
  """
  API response 变体新增参数

  用于 insert_variant 的入参。id 由服务端生成，调用方不需要传入。
  total=False 表示所有字段可选，调用方按需传入。
  """
  api_data_id: str  # 所属 api_data 的 ID
  name: str  # 变体名称
  response: str  # 变体响应体，JSON 字符串
  enabled: bool  # 是否启用（True 启用，False 禁用），缺省时默认启用
  timeout: int  # idle 回退超时时间（毫秒），0 表示不启用
  operator: str  # 最后更新者，如 'USER' / 'MCP'，每次 update 会变更为当前操作者，缺省为空字符串
  type: str  # 创建来源类型，'USER' / 'MCP'，仅创建时生效，缺省为 'USER'


class ApiResponseVariantRecord(TypedDict, total=False):
  """
  API response 变体更新参数

  用于 update_variant 的入参。
  total=False 表示所有字段可选，调用方按需传入。
  """
  id: str  # 记录唯一标识（update 时必需）
  api_data_id: str  # 所属 api_data 的 ID（不允许修改）
  name: str  # 变体名称
  response: str  # 变体响应体，JSON 字符串
  enabled: bool  # 是否启用（True 启用，False 禁用）
  timeout: int  # idle 回退超时时间（毫秒），0 表示不启用
  operator: str  # 最后更新者，如 'USER' / 'MCP'，每次 update 会变更为当前操作者，缺省为空字符串
  type: str  # 创建来源类型，仅创建时生效，update 时忽略（保持创建时的值）


class ApiResponseVariant(TypedDict):
  """
  API response 变体完整记录

  用于 get_variants_by_api_id 等查询的返回值。
  """
  id: str  # 记录唯一标识
  api_data_id: str  # 所属 api_data 的 ID
  name: str  # 变体名称
  response: str  # 变体响应体，JSON 字符串
  enabled: bool  # 是否启用（True 启用，False 禁用）
  timeout: int  # idle 回退超时时间（毫秒），0 表示不启用
  operator: str  # 最后更新者，如 'USER' / 'MCP'，每次 update 会变更为当前操作者，空字符串表示历史数据
  type: str  # 创建来源类型，'USER' / 'MCP'，创建后不可变更
  created_at: str  # 创建时间，格式 'YYYY-MM-DD HH:MM:SS.sss'
  updated_at: str  # 更新时间，格式 'YYYY-MM-DD HH:MM:SS.sss'


class ApiResponseVariantMeta(TypedDict):
  """
  API response 变体轻量元数据

  用于 get_variant_metas_by_api_ids 的返回值，仅含 mock 匹配映射构建
  所需字段，不加载 response 大文本。
  """
  id: str  # 记录唯一标识
  api_data_id: str  # 所属 api_data 的 ID
  timeout: int  # idle 回退超时时间（毫秒），0 表示不启用


class VariantQuery(TypedDict, total=False):
  """
  变体查询过滤参数

  用于 get_variant_list_page / get_variant_count 的入参。
  total=False 表示所有字段可选，调用方按需传入。
  """
  api_data_id: str  # 所属 api_data 的 ID
  enabled: Optional[bool]  # 是否启用，True 启用，False 禁用，None 不筛选
  name_like: Optional[str]  # 变体名称模糊查询
  response_like: Optional[str]  # 变体响应体模糊查询


class ApiResponseVariantSummary(TypedDict):
  """
  API response 变体精简记录（用于列表场景）

  相比 ApiResponseVariant 去掉了 response 等可能较大的字段，
  适合列表浏览；需要完整信息时调用 get_variant_by_id 获取详情。
  """
  id: str  # 记录唯一标识
  api_data_id: str  # 所属 api_data 的 ID
  name: str  # 变体名称
  enabled: bool  # 是否启用（True 启用，False 禁用）
  timeout: int  # idle 回退超时时间（毫秒），0 表示不启用
  operator: str  # 最后更新者，如 'USER' / 'MCP'，空字符串表示历史数据
  type: str  # 创建来源类型，'USER' / 'MCP'，创建后不可变更
  created_at: str  # 创建时间，格式 'YYYY-MM-DD HH:MM:SS.sss'
  updated_at: str  # 更新时间，格式 'YYYY-MM-DD HH:MM:SS.sss'


class PaginatedVariantList(TypedDict):
  """
  分页变体列表响应

  用于 list_response_variants 工具的返回值，包含分页元信息和精简记录列表。
  """
  total: int  # 符合筛选条件的记录总数
  page_num: int  # 当前页码（从 1 开始）
  page_size: int  # 每页条数
  has_more: bool  # 是否还有更多数据
  list: List[ApiResponseVariantSummary]  # 当前页的精简记录列表


class ApiDataDetail(TypedDict):
  """
  API 数据详情（含变体列表）

  用于 get_api_detail 的返回值，在 ApiData 基础上关联查询 response 变体列表。
  """
  id: str  # 记录唯一标识
  type: str  # 数据来源类型
  url: str  # 请求 URL
  method: str  # HTTP 方法，'GET' / 'POST'
  params: str  # 请求参数，JSON 字符串
  response: str  # 响应体，JSON 字符串
  response_variant_ids: List[str]  # 绑定的 response 变体 ID 列表
  response_variants: List[ApiResponseVariant]  # 关联查询的变体列表
  enabled: bool  # 是否启用（True 启用，False 禁用）
  timeout: int  # 超时时间（毫秒），0 表示不限制
  request_content_type: str  # 请求 content-type 枚举值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'
  operator: str  # 操作来源，如 'USER' / 'MCP'，空字符串表示历史数据
  group_id: str  # 所属测试组 id，仅 type='TEST_GROUP' 行有值，base 类型行为空字符串
  capture_session_id: str  # 抓包会话 id，仅抓包来源行有值，其余来源为空字符串
  created_at: str  # 创建时间，格式 'YYYY-MM-DD HH:MM:SS.sss'
  updated_at: str  # 更新时间，格式 'YYYY-MM-DD HH:MM:SS.sss'


class TestGroupRecord(TypedDict, total=False):
  """
  测试组写入参数

  用于 insert_test_group / update_test_group 的入参。
  total=False 表示所有字段可选，调用方按需传入。
  enabled 不在此类型中：启用态由 enable_test_group / disable_test_group
  原子管理，不经 update 修改。
  """
  id: str  # 记录唯一标识（update 时必填，insert 时由服务端生成）
  name: str  # 测试组名称，允许重名，缺省为空字符串
  operator: str  # 最后更新者，如 'USER' / 'MCP'，每次 update 会变更为当前操作者，缺省为空字符串


class TestGroup(TypedDict):
  """
  测试组完整记录

  用于 get_test_group / get_test_group_list 的组行字段。
  enabled 全局至多一个组为 True。
  """
  id: str  # 记录唯一标识
  name: str  # 测试组名称
  enabled: bool  # 是否启用（True 启用，False 停用）
  operator: str  # 操作来源，如 'USER' / 'MCP'，空字符串表示历史数据
  created_at: str  # 创建时间，格式 'YYYY-MM-DD HH:MM:SS.sss'
  updated_at: str  # 更新时间，格式 'YYYY-MM-DD HH:MM:SS.sss'


class TestGroupSummary(TestGroup):
  """
  测试组列表行（含组内接口条目计数）

  用于 get_test_group_list 的返回值。
  """
  item_count: int  # 组内 api_data 行数（type='TEST_GROUP' 且 group_id 指向本组的行）


class TestGroupDetail(TestGroup):
  """
  测试组详情（组行字段 + 组内接口条目列表）

  用于 get_test_group 的返回值；items 元素即 api_data 完整行
  （与 get_api_list 返回的 ApiData 同构），按 created_at/id 正序。
  """
  items: List[ApiData]  # 组内接口条目列表（api_data 完整行）


class TestGroupQuery(TypedDict, total=False):
  """
  测试组查询过滤参数

  用于 get_test_group_list_page / get_test_group_count 的入参。
  total=False 表示所有字段可选，调用方按需传入。
  后续筛选字段（operator、创建时间区间等）按需在此扩展。
  """
  name_like: Optional[str]  # 组名称模糊查询，空字符串/None 不筛选
  enabled: Optional[bool]  # 是否启用，True 启用，False 停用，None 不筛选
  id: Optional[str]  # 组 id 精确匹配，空字符串/None 不筛选


class PaginatedTestGroupList(TypedDict):
  """
  分页测试组列表响应

  用于 list_test_groups 工具的返回值，包含分页元信息和组摘要列表。
  """
  total: int  # 符合筛选条件的组总数
  page_num: int  # 当前页码（从 1 开始）
  page_size: int  # 每页条数
  has_more: bool  # 是否还有更多数据
  list: List[TestGroupSummary]  # 当前页的组摘要列表


class StaticData(TypedDict):
  """
  静态资源数据记录

  用于 get_static_list 的返回值。
  """
  id: str  # 记录唯一标识
  url: str  # 静态资源 URL
  type: str  # 数据来源类型
  operator: str  # 操作来源，如 'USER' / 'MCP'，空字符串表示历史数据
  capture_session_id: str  # 抓包会话 id，仅抓包来源行有值，其余来源为空字符串
  created_at: str  # 创建时间
  updated_at: str  # 更新时间


class OperationResult(TypedDict):
  """
  数据库操作结果基础类型

  status_code 为成败唯一权威（0=成功，非 0=BIZ_CODE 错误码），
  不再携带冗余的 success 布尔字段。
  """
  status_code: int  # 状态码：0 表示成功，非 0 表示失败（使用 BIZ_CODE）
  status_msg: str   # 操作结果消息：成功时返回 "成功"，失败时返回具体错误信息


class OperationResultWithId(OperationResult):
  """
  带记录 ID 的数据库操作结果

  用于需要返回新创建/操作记录 ID 的操作，如 insert、copy 等。
  """
  id: str


class OperationResultWithOptionalId(OperationResult, total=False):
  """
  带可选记录 ID 的数据库操作结果

  用于操作成功时可能返回记录 ID，失败时不返回 ID 的操作。
  """
  id: Optional[str]


class BatchOperationResult(OperationResult):
  """
  批量操作结果类型

  用于批量插入、批量删除等操作，返回操作成功状态及影响记录数等信息。
  """
  affected_count: int  # 影响的记录数
  ids: NotRequired[List[str]]          # 成功插入的行 id，顺序与入参一致
  missing_ids: NotRequired[List[str]]  # 批量更新未命中的行 id（行已被外部删除）


# 统一的操作结果类型别名
DbOperationResult = Union[OperationResult, OperationResultWithId, OperationResultWithOptionalId, BatchOperationResult]
