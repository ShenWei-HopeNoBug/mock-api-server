# -*- coding: utf-8 -*-
import asyncio
import os
import re
from multiprocessing import Process
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Event as EventType
from typing import Annotated, Any, Dict, List, Optional, Union

import uvicorn
from mcp.server import MCPServer
from starlette.responses import JSONResponse
from starlette.routing import Route

import app_env
from app_types.db_types import (
  ApiDataDetail,
  ApiQuery,
  ApiRecord,
  ApiResponseVariant,
  ApiResponseVariantInsertRecord,
  ApiResponseVariantRecord,
  ApiResponseVariantSummary,
  ApiSummary,
  PaginatedApiList,
  PaginatedTestGroupList,
  PaginatedVariantList,
  TestGroupDetail,
  TestGroupQuery,
  TestGroupRecord,
  TestGroupSummary,
  VariantQuery,
)
from app_types.mcp_server_types import McpServerRunConfig
from app_types.mcp_types import McpOperationResult, McpOperationResultWithOptionalId
from config.enum import SERVER
from config.enum.BIZ_CODE import BIZ_DATA_NOT_FOUND, BIZ_SUCCESS
from config.work_file import STATIC_DIR
from lib.db import MockDBCache
from lib.logger_lib import MCP_LOGGER, configure_logging, get_log_queue
from lib.utils_lib import JsonFormat, get_ip_address

# -------------------
# MCP 服务封装
# -------------------

def _mcp_result(result: Dict[str, Any]) -> Dict[str, Any]:
  """MCP 工具返回适配：DB OperationResult 在边界由 status_code 派生 success；
  mutation 结果统一补 requires_restart（写库后需重启 mock 服务才命中）；非结果形态原样返回"""
  if not isinstance(result.get('status_code'), int):
    return {**result, 'requires_restart': True}
  return {'success': result['status_code'] == BIZ_SUCCESS, 'requires_restart': True, **result}


# MCP 服务握手注入的 agent 引导说明（配合 get_mock_guide 工具与 docs/mcp 文档集）
MCP_SERVER_INSTRUCTIONS = '''\
本服务管理本地 HTTP mock 服务的接口数据。关键机制：
- 命中 = (path, method, content-type) + params 的双重精确匹配；params 是匹配键而非示例。
- url 域名不参与匹配；GET 的 params 来自 query；POST 按 content-type 取 body/form。
- 同 (path,method,content-type) 桶内 params 未精确命中时 fallback 到末位记录；
  遮蔽优先级 TEST_GROUP > USER > MCP > MITMPROXY。
- 响应变体仅在请求带 Mock-Server-Device-Id 头时按绑定序依次命中。
- response 原样透传为 HTTP 响应体，mock 层不包装信封（status_code/data 等属
  目标应用契约）；空库是正常状态，响应契约按 get_mock_guide('CRUD_GUIDE') §10 确定。
- 测试组（TEST_GROUP）：启用组数据在同 key 处遮蔽 base；组管理与工作流见 get_mock_guide('TEST_GROUPS')。
- 响应需图片/视频等静态资源时先调 list_mock_assets 取本地可用资源 URL
  （默认 127.0.0.1，use_lan_ip 可切局域网地址），勿编造不可达外链。
- 匹配表在 mock 服务启动时冻结：CRUD 仅写库，需用户在界面重启 mock 服务后生效。
- appServer/static/docs/ 下文档为只读资源，禁止修改。
约定：批量造数据前先 get_mock_guide('CRUD_GUIDE')；改完提示用户重启。
'''

# agent 文档目录（相对 app 根 cwd，与 AppServer.web_root 同口径）
MCP_DOCS_DIR = './appServer/static/docs/mcp'

# -------------------
# list_mock_assets 静态资源清单工具配套
# -------------------

# work_dir 下静态资源目录名（与 mock 服务 static_url_path 同口径，serve 端 basename 语义只服务顶层文件）
MOCK_ASSETS_DIR_NAME = STATIC_DIR.lstrip('/')

# 资源 kind 分类扩展名（不解析内容，仅按扩展名粗分）
MOCK_ASSET_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.bmp', '.ico'}
MOCK_ASSET_VIDEO_EXTS = {'.mp4', '.webm', '.mov', '.m4v', '.avi'}

# 分页上限（下载抓包目录可能膨胀；total 仍报过滤后真实总数，单页体积防 agent 上下文截断）
MOCK_ASSETS_PAGE_SIZE_MAX = 200

MOCK_ASSETS_USAGE_HINT = (
  'mock 响应中的图片/视频请直接引用 url 字段（默认 127.0.0.1）；'
  '消费端为手机等其他设备时改用 lan_base_url 拼接或重传 use_lan_ip=true。'
  '也可写任意合法 URL，扩展名命中 include_files（默认图片系）时服务端按 basename 重写到本地；'
  '视频扩展名默认不在重写名单，必须直写 url。'
  '条目多时用 name_like 检索或按 has_more 翻页。目录为空时请将资源放入 static_dir。'
)


def _asset_kind(ext: str) -> str:
  """静态资源按扩展名粗分 kind（image/video/other）"""
  if ext in MOCK_ASSET_IMAGE_EXTS:
    return 'image'
  if ext in MOCK_ASSET_VIDEO_EXTS:
    return 'video'
  return 'other'


# agent 文档目录绝对路径（惰性解析，cwd 口径与 AppServer.web_root 一致）
def _guide_docs_root() -> str:
  return os.path.abspath(MCP_DOCS_DIR)


def _parse_guide_frontmatter(text: str) -> Dict[str, str]:
  """解析 md 文件 frontmatter 的 name/description（白名单两键，不引 yaml 依赖）"""
  meta: Dict[str, str] = {}
  lines = text.splitlines()
  if not lines or lines[0].strip() != '---':
    return meta
  for line in lines[1:]:
    if line.strip() == '---':
      break
    m = re.match(r'^(name|description)\s*:\s*(.*)$', line)
    if m:
      meta[m.group(1)] = m.group(2).strip().strip('"\'')
  return meta


def _scan_guide_docs(docs_dir: str) -> Optional[List[Dict[str, str]]]:
  """扫描文档目录生成条目清单；目录缺失返回 None（调用方转 error 响应）"""
  if not os.path.isdir(docs_dir):
    return None
  docs: List[Dict[str, str]] = []
  for file_name in sorted(os.listdir(docs_dir)):
    if not file_name.endswith('.md'):
      continue
    file_path = os.path.join(docs_dir, file_name)
    if not os.path.isfile(file_path):
      continue
    try:
      with open(file_path, 'r', encoding='utf-8') as f:
        meta = _parse_guide_frontmatter(f.read(2048))  # frontmatter 在文件头，只读前缀
    except OSError:
      meta = {}
    docs.append({
      'topic': file_name[:-3],
      'name': meta.get('name', file_name[:-3]),
      'description': meta.get('description', ''),
      'file_name': file_name,
      'file_path': os.path.abspath(file_path),
    })
  return docs


def _normalize_guide_topic(topic: str) -> str:
  """topic 归一化：接受 'match-mechanism' / 'Match_Mechanism.md' 等形态"""
  normalized = topic.strip().upper().replace('-', '_')
  if normalized.endswith('.MD'):
    normalized = normalized[:-3]
  return normalized


# JSON 内容参数的可接收形态：字符串或对象。
# SDK pre_parse_json 会对「annotation 非 str」的字段把收到的 JSON 形字符串预解析成
# dict/list 再交 pydantic 校验——Optional[str] 字段声明 str 会因输入变 dict 被拒；
# 声明为 Union 后 dict/list 合法进入函数体，再由 _jsonish_str 还原成 JSON 字符串
JsonValue = Union[str, Dict[str, Any], List[Any]]


def _jsonish_str(value: Optional[JsonValue]) -> Optional[str]:
  """dict/list 归一化为 JSON 字符串；str/None 原样透传"""
  if value is None or isinstance(value, str):
    return value
  return JsonFormat.dumps(value)


class McpServer:
  def __init__(
      self, port: int = 8765,
      work_dir: str = '.',
      stop_event: Optional[EventType] = None,
      mcp_log: bool = True,
      app_server_port: int = 5050,
      mock_server_port: int = 5000,
  ) -> None:
    self.port: int = port
    self.work_dir: str = work_dir
    self.stop_event: Optional[EventType] = stop_event
    self.mcp_log: bool = mcp_log
    # APP_SERVER 实际端口与 mock 服务端口：拼 get_mock_guide 文档 url / instructions 给出 mock 端点
    self.app_server_port: int = app_server_port
    self.mock_server_port: int = mock_server_port
    self._uvicorn_server: Optional[uvicorn.Server] = None
    # MCP 服务实例（每个 McpServer 独享，避免多实例工具注册冲突）；
    # instructions 在 initialize 握手注入 client，零调用成本传达核心机制
    self.mcp = MCPServer(
      'mock-api-server',
      instructions=MCP_SERVER_INSTRUCTIONS
      + f'\n- mock 服务请求入口：http://127.0.0.1:{self.mock_server_port}/api/<path>（端口可在界面配置）',
    )
    # 注册 MCP 工具（闭包捕获 self.work_dir 访问 DB）
    self._register_tools()

  # get_mock_guide 的实现体：独立方法便于单测（工具闭包只做透传）
  def _get_mock_guide(self, topic: Optional[str] = None) -> Dict[str, Any]:
    docs_dir = _guide_docs_root()
    docs = _scan_guide_docs(docs_dir)
    if docs is None:
      return {
        'success': False,
        'error': 'docs directory not found',
        'expected_path': docs_dir,
      }

    base_url = app_env.MCP_DOCS_BASE_URL_TEMPLATE.format(port=self.app_server_port)
    entries: List[Dict[str, str]] = [{
      'topic': d['topic'],
      'name': d['name'],
      'description': d['description'],
      'url': f"{base_url}/{d['file_name']}",
      'file_path': d['file_path'],
    } for d in docs]

    if topic is None:
      return {
        'success': True,
        'version': app_env.VERSION,
        'docs_readonly': True,
        'base_url': base_url,
        'topics': entries,
      }

    normalized = _normalize_guide_topic(topic)
    for d, entry in zip(docs, entries):
      if _normalize_guide_topic(d['topic']) == normalized:
        try:
          with open(d['file_path'], 'r', encoding='utf-8') as f:
            content = f.read()
        except OSError as e:
          return {'success': False, 'error': f'read doc failed: {e}', 'topic': normalized}
        return {
          'success': True,
          'version': app_env.VERSION,
          'docs_readonly': True,
          **entry,
          'content': content,
        }
    return {
      'success': False,
      'error': f"unknown topic '{topic}'",
      'available_topics': [d['topic'] for d in docs],
    }

  def _register_tools(self) -> None:
    """注册 MCP 工具，工具函数通过闭包捕获 self.work_dir 访问 DB"""

    def get_mock_guide(
        topic: Annotated[Optional[str], "文档主题（如 'MATCH_MECHANISM' / 'CRUD_GUIDE'）；为空返回文档索引"] = None,
    ) -> Dict[str, Any]:
      """
      获取 mock-api-server 的 agent 使用文档（命中机制说明与 CRUD 配方）。

      用途：mock 数据命中机制与参数语义不在工具签名里——创建覆盖边界的数据前，
           先读本指南理解命中规则再动手。文档为只读资源，禁止修改。

      场景：首次使用本工具集 / 造好的数据不命中 / 需要理解 params 匹配键语义 /
           变体不生效时调用。

      Args:
        topic: 文档主题（可选）。可用值见无参返回的 topics 列表；
               大小写与中横线/下划线写法均可（'match-mechanism' 等价 'MATCH_MECHANISM'）。
               为空时返回文档索引（各篇主题与一句话说明）。

      Returns:
        无参：{"success", "version", "docs_readonly", "base_url",
              "topics": [{"topic","name","description","url","file_path"}]}
        带参：{"success","topic","name","description","url","file_path","content"}
        文档可经 url（APP_SERVER 静态路由）、file_path（本地文件）、
        content（内联全文）三通道获取，任一可用即可。
      """
      return self._get_mock_guide(topic)

    self.mcp.add_tool(get_mock_guide)

    def get_api_detail(
        api_id: Annotated[str, "API 记录的唯一标识 ID"],
    ) -> Optional[ApiDataDetail]:
      """
      查询指定 Mock API 的详细信息（含响应变体列表）。

      用途：根据 api_id 获取单条 API 的完整配置，包括 URL、HTTP 方法、
           请求参数、响应体、超时设置、启用状态，以及该 API 关联的
           所有 response 变体（同一接口的多种模拟响应）。

      场景：当需要查看某个 mock 接口的详细配置以判断是否需要修改，
           或需要了解某接口有哪些响应变体时调用。

      Args:
        api_id: API 记录的唯一标识 ID

      Returns:
        API 详情字典，包含以下字段：
        - id (str): 记录唯一标识
        - type (str): 数据来源类型，'MITMPROXY'(抓包导入) / 'USER'(手动创建) / 'MCP'(MCP工具创建)
        - url (str): 请求 URL
        - method (str): HTTP 方法，'GET' 或 'POST'
        - params (str): 请求参数，JSON 字符串
        - response (str): 默认响应体，JSON 字符串
        - response_variant_ids (list[str]): 绑定的变体 ID 列表
        - response_variants (list[dict]): 变体详情列表，每项含 id/name/response/enabled/timeout/operator/type/created_at/updated_at
        - enabled (bool): 是否启用
        - timeout (int): 超时时间（毫秒），0 表示不限制
        - request_content_type (str): 请求 content-type 枚举值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'
        - created_at (str): 创建时间
        - updated_at (str): 更新时间

        若 api_id 不存在则返回 None。
      """
      if not api_id:
        return None
      db = MockDBCache.get(self.work_dir)
      return db.get_api_detail(api_id)

    self.mcp.add_tool(get_api_detail)

    def list_mock_apis(
        url_like: Annotated[Optional[str], "按 URL 模糊搜索，为空则不筛选"] = None,
        method: Annotated[Optional[str], "HTTP 方法精确匹配，仅支持 'GET' 或 'POST'"] = None,
        api_type: Annotated[
          Optional[str], "数据来源类型精确匹配，'USER'(手动创建) / 'MITMPROXY'(抓包导入) / 'MCP'(MCP工具创建) / 'TEST_GROUP'(测试组条目)"] = None,
        group_id: Annotated[
          Optional[str], "所属测试组 ID 精确过滤；配合 api_type='TEST_GROUP' 查单组条目清单"] = None,
        enabled: Annotated[Optional[bool], "按启用状态筛选，True 仅启用、False 仅禁用、None 不筛选"] = None,
        response_like: Annotated[Optional[JsonValue], "按响应体内容模糊搜索"] = None,
        params_like: Annotated[Optional[JsonValue], "按请求参数内容模糊搜索"] = None,
        request_content_type: Annotated[Optional[
          str], "请求 content-type 枚举值精确匹配，可选值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'"] = None,
        page_num: Annotated[int, "页码（从 1 开始），默认 1"] = 1,
        page_size: Annotated[int, "每页条数，默认 20，最大 100"] = 20,
    ) -> PaginatedApiList:
      """
      列出已配置的 Mock API 路由（分页 + 精简字段）。

      用途：查询当前服务中有哪些 mock 接口，支持按 URL、HTTP 方法、
           启用状态等条件筛选和分页。返回精简字段列表（不含 response、params
           等大字段），获取结果中的 id 字段后，可调用 get_api_detail 查看完整详情，
           或调用 update_mock_api / delete_mock_api 进行修改或删除。

      场景：当需要浏览现有 mock 接口列表、按条件搜索特定接口、
           或获取 api_id 用于后续操作时调用。
           数据量较大时通过 page_num 和 page_size 分页获取，has_more 为 True 表示还有更多数据。

      Args:
        url_like: 按 URL 模糊搜索
        method: HTTP 方法精确匹配
        api_type: 数据来源类型精确匹配（含 'TEST_GROUP' 查组数据）
        group_id: 所属测试组 ID 精确过滤（可选，配合 api_type='TEST_GROUP' 查单组条目）
        enabled: 按启用状态筛选
        response_like: 按响应体内容模糊搜索
        params_like: 按请求参数内容模糊搜索
        request_content_type: 请求 content-type 枚举值精确匹配
        page_num: 页码（从 1 开始），默认 1
        page_size: 每页条数，默认 20，最大 100

      Returns:
        分页响应字典，包含以下字段：
        - total (int): 符合筛选条件的记录总数
        - page_num (int): 当前页码
        - page_size (int): 每页条数
        - has_more (bool): 是否还有更多数据
        - list (list): 当前页的精简记录列表，每项包含：
          - id (str): 记录唯一标识，可用于 get_api_detail / update_mock_api / delete_mock_api
          - type (str): 数据来源类型，'MITMPROXY'(抓包导入) / 'USER'(手动创建) / 'MCP'(MCP工具创建)
          - url (str): 请求 URL
          - method (str): HTTP 方法，'GET' 或 'POST'
          - enabled (bool): 是否启用
          - timeout (int): 超时时间（毫秒），0 表示不限制
          - request_content_type (str): 请求 content-type 枚举值
          - operator (str): 操作来源
          - created_at (str): 创建时间
          - updated_at (str): 更新时间

        注意：列表仅返回精简字段，不含 response、params、response_variant_ids。
        需要完整信息时请调用 get_api_detail(api_id)。
      """
      query: ApiQuery = {}
      if url_like is not None:
        query['url_like'] = url_like
      if method is not None:
        query['method'] = method
      if api_type is not None:
        query['api_type'] = api_type
      else:
        # 未显式指定类型时兜 base 类型白名单，避免 TEST_GROUP 组数据漏进常规列表
        # （显式传 api_type='TEST_GROUP' 仍可查询组数据，供测试组工具面使用）
        query['api_types'] = list(SERVER.MOCK_API_TYPE_PRIORITY)
      if group_id is not None:
        query['group_id'] = group_id
      if enabled is not None:
        query['enabled'] = enabled
      if response_like is not None:
        query['response_like'] = _jsonish_str(response_like)
      if params_like is not None:
        query['params_like'] = _jsonish_str(params_like)
      if request_content_type is not None:
        query['request_content_type'] = request_content_type

      page_num = max(1, page_num)
      page_size = max(1, min(page_size, 100))

      db = MockDBCache.get(self.work_dir)
      total = db.get_api_count(query=query)
      rows = db.get_api_list_page(query=query, reverse=True, page_num=page_num, page_size=page_size)

      items: List[ApiSummary] = [{
        'id': row['id'],
        'type': row['type'],
        'url': row['url'],
        'method': row['method'],
        'enabled': row['enabled'],
        'timeout': row['timeout'],
        'request_content_type': row['request_content_type'],
        'operator': row['operator'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
      } for row in rows]

      return {
        'total': total,
        'page_num': page_num,
        'page_size': page_size,
        'has_more': page_num * page_size < total,
        'list': items,
      }

    self.mcp.add_tool(list_mock_apis)

    def update_mock_api(
        api_id: Annotated[str, "要修改的 API 记录 ID（必填），可通过 list_mock_apis 获取"],
        url: Annotated[Optional[str], "新的请求 URL"] = None,
        method: Annotated[Optional[str], "新的 HTTP 方法，仅支持 'GET' 或 'POST'"] = None,
        response: Annotated[Optional[JsonValue], "新的响应体，JSON 字符串或对象"] = None,
        params: Annotated[Optional[JsonValue], "新的请求参数，JSON 字符串或对象"] = None,
        enabled: Annotated[Optional[bool], "是否启用，True 启用 False 禁用"] = None,
        timeout: Annotated[Optional[int], "超时时间（毫秒），0 表示不限制"] = None,
        request_content_type: Annotated[Optional[
          str], "新的请求 content-type 枚举值，可选值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'；GET 请求固定为 'NONE'"] = None,
    ) -> McpOperationResult:
      """
      修改指定 Mock API 的配置（字段级合并，仅更新传入的字段）。

      用途：修改某个 mock 接口的 URL、HTTP 方法、响应体、请求参数、
           启用状态或超时时间。未传入的字段保持原值不变。

      前置条件：需要先调用 list_mock_apis 获取 api_id。
      组合：修改后可调用 get_api_detail(api_id) 验证修改结果。
      注意：修改仅入库，需重启 mock 服务后才在命中中生效。

      Args:
        api_id: 要修改的 API 记录 ID（必填）
        url: 新的请求 URL（可选）
        method: 新的 HTTP 方法（可选）
        response: 新的响应体，JSON 字符串或对象（可选）
        params: 新的请求参数，JSON 字符串或对象（可选）
        enabled: 是否启用（可选）
        timeout: 超时时间，毫秒，0 表示不限制（可选）
        request_content_type: 新的请求 content-type 枚举值（可选）；GET 请求固定为 'NONE'

      Returns:
        {"success": bool} 表示修改成功或失败。
      """
      record: ApiRecord = {'id': api_id, 'operator': 'MCP'}
      if url is not None:
        record['url'] = url
      if method is not None:
        record['method'] = method
      if response is not None:
        record['response'] = _jsonish_str(response)
      if params is not None:
        record['params'] = _jsonish_str(params)
      if enabled is not None:
        record['enabled'] = enabled
      if timeout is not None:
        record['timeout'] = timeout
      if request_content_type is not None:
        record['request_content_type'] = request_content_type
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.update_api(record))

    self.mcp.add_tool(update_mock_api)

    def delete_mock_api(
        api_id: Annotated[str, "要删除的 API 记录 ID（必填），可通过 list_mock_apis 获取"],
    ) -> McpOperationResult:
      """
      删除指定的 Mock API 及其所有响应变体。

      用途：删除一个 mock 接口，同时级联删除该接口关联的所有
           response 变体。删除后该接口将不再提供 mock 服务。

      前置条件：需要先调用 list_mock_apis 获取 api_id。
      注意：删除操作不可恢复，请确认后再调用；删除需重启 mock 服务后生效。

      Args:
        api_id: 要删除的 API 记录 ID（必填）

      Returns:
        {"success": bool} 表示删除成功或失败。
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.delete_api(api_id))

    self.mcp.add_tool(delete_mock_api)

    def copy_mock_api(
        api_id: Annotated[str, "要复制的 API 记录 ID（必填），可通过 list_mock_apis 获取"],
    ) -> McpOperationResultWithOptionalId:
      """
      复制一个 Mock API（不含响应变体）。

      用途：基于已有 mock 接口快速创建一个相似配置的新接口，避免重复手动填写。
           新副本的 enabled 固定为 False（默认不启用），不复制源接口的响应变体绑定，
           需要变体时请另行调用 create_response_variant 为新接口添加。
           副本的数据来源类型固定标记为 'MCP'。

      前置条件：需要先调用 list_mock_apis 获取 api_id。
      组合：复制成功后返回新 api_id，可调用 update_mock_api 修改配置，
           或调用 get_api_detail 查看详情。
      注意：副本需重启 mock 服务且启用后才参与命中。

      Args:
        api_id: 要复制的 API 记录 ID（必填）

      Returns:
        dict:
        - success (bool): 是否复制成功
        - id (str | None): 新创建的 API 记录 ID；失败时为 None
        - status_code (int): 状态码
        - status_msg (str): 结果描述
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.copy_api(api_id, operator='MCP', api_type='MCP'))

    self.mcp.add_tool(copy_mock_api)

    def create_mock_api(
        url: Annotated[str, "请求 URL，如 'https://api.example.com/users'"],
        method: Annotated[str, "HTTP 方法，仅支持 'GET' 或 'POST'"],
        response: Annotated[JsonValue, "响应体，JSON 字符串或对象（原样透传为 HTTP 响应体，无信封包装），如 '{\"code\":0,\"data\":[]}'"] = '{}',
        params: Annotated[JsonValue, "请求参数，JSON 字符串或对象，如 '{\"page\":\"1\"}'，GET 请求可传 '{}'"] = '{}',
        enabled: Annotated[bool, "是否启用，True 启用 False 禁用"] = True,
        timeout: Annotated[int, "超时时间（毫秒），0 表示不限制"] = 0,
        request_content_type: Annotated[
          str, "请求 content-type 枚举值，可选值: 'NONE' / 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'；GET 请求固定为 'NONE'，默认 'NONE'"] = 'NONE',
        group_id: Annotated[Optional[
          str], "测试组 ID；传入则记录创建为 TEST_GROUP 组内条目（组须已存在，否则返回错误）"] = None,
    ) -> McpOperationResultWithOptionalId:
      """
      创建一个新的 Mock API 路由。

      用途：在 mock 服务中新增一个接口配置，指定 URL、HTTP 方法、
           响应体等。创建后该接口即可被 mock 服务匹配并返回模拟响应。
           数据来源类型固定标记为 'MCP'，便于区分由 MCP 工具创建的数据。

      机制要点：url 仅 path 参与匹配（域名剥离）；params 是命中匹配键而非示例，
           需与客户端实际参数精确一致（GET 为 query dict，query/form 值为字符串）；
           response 原文即线上响应体，mock 层不加信封（status_code/data 类信封
           属目标应用契约，需自行书写）；enabled=False 的记录不参与命中；写入仅入库，
           需用户在界面重启 mock 服务后才生效（get_mock_guide 有完整机制文档）。

      组合：创建成功后返回 api_id，可调用 get_api_detail(api_id) 查看详情，
           或调用 update_mock_api(api_id, ...) 修改配置。

      Args:
        url: 请求 URL
        method: HTTP 方法
        response: 响应体，JSON 字符串或对象（可选，默认 '{}'）；
                  含图片/视频等静态资源 URL 时先用 list_mock_assets 取本地可用地址
        params: 请求参数，JSON 字符串或对象（可选，默认 '{}'）
        enabled: 是否启用（可选，默认 True）
        timeout: 超时时间，毫秒，0 表示不限制（可选，默认 0）
        request_content_type: 请求 content-type 枚举值（可选，默认 'NONE'）；GET 请求固定为 'NONE'，POST 请求可传 'APPLICATION_JSON' / 'MULTIPART_FORM_DATA' / 'APPLICATION_X_WWW_FORM_URLENCODED'
        group_id: 测试组 ID（可选）；传入则创建为 TEST_GROUP 组内条目，
                  组不存在返回错误——组内条目在组启用后才参与命中（遮蔽 base 同 key 数据）

      Returns:
        dict（db.insert_api 返回值）:
        - success (bool): 是否创建成功
        - id (str | None): 新创建的记录 ID，可用于后续操作；失败时为 None
        - status_code (int): 状态码
        - status_msg (str): 结果描述
      """
      record: ApiRecord = {
        'type': 'MCP',
        'operator': 'MCP',
        'url': url,
        'method': method,
        'response': _jsonish_str(response),
        'params': _jsonish_str(params),
        'enabled': enabled,
        'timeout': timeout,
        'request_content_type': request_content_type,
      }
      db = MockDBCache.get(self.work_dir)
      if group_id is not None:
        # insert_api 不校验组归属——悬空 group_id 会造出永不装载的孤儿行，先查组存在
        if db.get_test_group_count({'id': group_id}) == 0:
          return _mcp_result({
            'id': None,
            'status_code': BIZ_DATA_NOT_FOUND,
            'status_msg': f'测试组不存在: {group_id}',
          })
        record['type'] = 'TEST_GROUP'
        record['group_id'] = group_id
      return _mcp_result(db.insert_api(record))

    self.mcp.add_tool(create_mock_api)

    # ---- 响应变体管理工具 ----

    def list_response_variants(
        api_id: Annotated[str, "所属 API 记录的 ID（必填），可通过 list_mock_apis 获取"],
        enabled: Annotated[Optional[bool], "按启用状态筛选，True 仅启用、False 仅禁用、None 不筛选"] = None,
        name_like: Annotated[Optional[str], "按变体名称模糊搜索"] = None,
        response_like: Annotated[Optional[JsonValue], "按响应体内容模糊搜索"] = None,
        page_num: Annotated[int, "页码（从 1 开始），默认 1"] = 1,
        page_size: Annotated[int, "每页条数，默认 20，最大 100"] = 20,
    ) -> PaginatedVariantList:
      """
      列出指定 Mock API 的响应变体（分页 + 精简字段）。

      用途：查询某个 mock 接口下配置了哪些不同的模拟响应（如成功响应、
           错误响应、超时响应等），支持按启用状态筛选、名称和响应体模糊搜索。

      场景：当需要查看某接口有哪些变体、或需要获取 variant_id 用于
          后续修改/删除/复制时调用。
          数据量较大时通过 page_num 和 page_size 分页获取，has_more 为 True 表示还有更多数据。

      Args:
        api_id: 所属 API 记录的 ID（必填）
        enabled: 按启用状态筛选（可选）
        name_like: 按变体名称模糊搜索（可选）
        response_like: 按响应体内容模糊搜索（可选）
        page_num: 页码（从 1 开始），默认 1
        page_size: 每页条数，默认 20，最大 100

      Returns:
        分页响应字典，包含以下字段：
        - total (int): 符合筛选条件的记录总数
        - page_num (int): 当前页码
        - page_size (int): 每页条数
        - has_more (bool): 是否还有更多数据
        - list (list): 当前页的精简记录列表，每项包含：
          - id (str): 变体唯一标识，可用于 get_variant_by_id / update_response_variant / delete_response_variant / copy_response_variant
          - api_data_id (str): 所属 API 记录 ID
          - name (str): 变体名称
          - enabled (bool): 是否启用
          - timeout (int): 超时时间（毫秒），0 表示不限制
          - operator (str): 最后更新者
          - type (str): 创建来源类型，'USER' / 'MCP'
          - created_at (str): 创建时间
          - updated_at (str): 更新时间

        注意：列表仅返回精简字段，不含 response（响应体可能较大）。
        需要查看完整响应体时请调用 get_variant_by_id(variant_id)。
      """
      query: VariantQuery = {'api_data_id': api_id}
      if enabled is not None:
        query['enabled'] = enabled
      if name_like is not None:
        query['name_like'] = name_like
      if response_like is not None:
        query['response_like'] = _jsonish_str(response_like)

      page_num = max(1, page_num)
      page_size = max(1, min(page_size, 100))

      db = MockDBCache.get(self.work_dir)
      total = db.get_variant_count(query=query)
      rows = db.get_variant_list_page(query=query, reverse=True, page_num=page_num, page_size=page_size)

      items: List[ApiResponseVariantSummary] = [{
        'id': row['id'],
        'api_data_id': row['api_data_id'],
        'name': row['name'],
        'enabled': row['enabled'],
        'timeout': row['timeout'],
        'operator': row['operator'],
        'type': row['type'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
      } for row in rows]

      return {
        'total': total,
        'page_num': page_num,
        'page_size': page_size,
        'has_more': page_num * page_size < total,
        'list': items,
      }

    self.mcp.add_tool(list_response_variants)

    def create_response_variant(
        api_id: Annotated[str, "所属 API 记录的 ID（必填），可通过 list_mock_apis 获取"],
        response: Annotated[JsonValue, "变体响应体，JSON 字符串或对象，如 '{\"code\":-1,\"msg\":\"error\"}'"] = '{}',
        name: Annotated[Optional[str], "变体名称，如 '成功响应'/'错误响应'/'超时响应'"] = None,
        enabled: Annotated[bool, "是否启用，True 启用 False 禁用"] = True,
        timeout: Annotated[int, "超时时间（毫秒），0 表示不限制"] = 0,
    ) -> McpOperationResultWithOptionalId:
      """
      为指定 Mock API 创建一个新的响应变体。

      用途：为同一个 mock 接口添加多种不同的模拟响应，例如成功响应、
           错误响应、超时响应等。变体创建后会自动绑定到所属 API 的
           变体列表中。

      场景：当需要模拟接口在不同条件下返回不同响应时调用。
           例如先创建一个成功变体，再创建一个错误变体，
           通过 enabled 切换当前使用哪个响应。

      机制要点：变体仅在客户端请求带 Mock-Server-Device-Id 头时参与命中，
           按绑定顺序依次返回并停在最后一个（不循环）；timeout 为
           「距上次命中超过该值则序列重置回第一个」的 idle 重置窗，
           不是响应延时；变体 response 同样原样透传为响应体，无信封包装；
           写入后需重启 mock 服务生效。

      Args:
        api_id: 所属 API 记录的 ID（必填）
        response: 变体响应体，JSON 字符串或对象（可选，默认 '{}'）；
                  含图片/视频等静态资源 URL 时先用 list_mock_assets 取本地可用地址
        name: 变体名称（可选）
        enabled: 是否启用（可选，默认 True）
        timeout: 超时时间，毫秒，0 表示不限制（可选，默认 0）

      Returns:
        dict:
        - success (bool): 是否创建成功
        - id (str | None): 新创建的变体 ID，可用于后续操作；失败时为 None
        - status_code (int): 状态码
        - status_msg (str): 结果描述
      """
      record: ApiResponseVariantInsertRecord = {
        'api_data_id': api_id,
        'response': _jsonish_str(response),
        'enabled': enabled,
        'timeout': timeout,
        'operator': 'MCP',
        'type': 'MCP',
      }
      if name is not None:
        record['name'] = name
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.insert_variant(record))

    self.mcp.add_tool(create_response_variant)

    def update_response_variant(
        variant_id: Annotated[str, "要修改的变体 ID（必填），可通过 list_response_variants 获取"],
        name: Annotated[Optional[str], "新的变体名称"] = None,
        response: Annotated[Optional[JsonValue], "新的响应体，JSON 字符串或对象"] = None,
        enabled: Annotated[Optional[bool], "是否启用，True 启用 False 禁用"] = None,
        timeout: Annotated[Optional[int], "超时时间（毫秒），0 表示不限制"] = None,
    ) -> McpOperationResult:
      """
      修改指定响应变体的配置（字段级合并，仅更新传入的字段）。

      用途：修改某个变体的名称、响应体、启用状态或超时时间。
           未传入的字段保持原值不变。不允许修改变体所属的 API。

      前置条件：需要先调用 list_response_variants 获取 variant_id。
      组合：修改后可调用 list_response_variants(api_id) 验证修改结果。
      注意：修改仅入库，需重启 mock 服务后才在命中中生效。

      Args:
        variant_id: 要修改的变体 ID（必填）
        name: 新的变体名称（可选）
        response: 新的响应体，JSON 字符串或对象（可选）
        enabled: 是否启用（可选）
        timeout: 超时时间，毫秒，0 表示不限制（可选）

      Returns:
        {"success": bool} 表示修改成功或失败。
      """
      record: ApiResponseVariantRecord = {'id': variant_id, 'operator': 'MCP'}
      # type 为创建来源类型，创建后不可变更，update 时不注入
      if name is not None:
        record['name'] = name
      if response is not None:
        record['response'] = _jsonish_str(response)
      if enabled is not None:
        record['enabled'] = enabled
      if timeout is not None:
        record['timeout'] = timeout
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.update_variant(record))

    self.mcp.add_tool(update_response_variant)

    def delete_response_variant(
        variant_id: Annotated[str, "要删除的变体 ID（必填），可通过 list_response_variants 获取"],
    ) -> McpOperationResult:
      """
      删除指定的响应变体。

      用途：删除一个不再需要的响应变体，同时自动从所属 API 的
           变体绑定列表中移除。删除后该变体将不再可用。

      前置条件：需要先调用 list_response_variants 获取 variant_id。
      注意：删除操作不可恢复，请确认后再调用；删除需重启 mock 服务后生效。

      Args:
        variant_id: 要删除的变体 ID（必填）

      Returns:
        {"success": bool} 表示删除成功或失败。
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.delete_variant(variant_id))

    self.mcp.add_tool(delete_response_variant)

    def copy_response_variant(
        variant_id: Annotated[str, "源变体 ID（必填），可通过 list_response_variants 获取"],
        target_api_id: Annotated[str, "目标 API 记录的 ID（必填），源变体将被复制并绑定到此 API"],
    ) -> McpOperationResultWithOptionalId:
      """
      复制一个响应变体到指定的 API 上。

      用途：将已有的响应变体复制到另一个 mock 接口，方便快速创建
           相似的模拟响应。新变体的 enabled 固定为 False（默认不启用），
           不复制源变体的启用状态。名称会自动追加 '(副本)' 后缀。

      场景：当多个接口需要相似的错误响应时，可以先在一个接口上配置好，
           再复制到其他接口，避免重复手动创建。
           副本需重启 mock 服务且启用后才参与命中。

      Args:
        variant_id: 源变体 ID（必填）
        target_api_id: 目标 API 记录的 ID（必填），可以是与源变体不同的 API

      Returns:
        dict:
        - success (bool): 是否复制成功
        - id (str | None): 新创建的变体 ID；失败时为 None
        - status_code (int): 状态码
        - status_msg (str): 结果描述
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.copy_variant(variant_id, target_api_id, operator='MCP', variant_type='MCP'))

    self.mcp.add_tool(copy_response_variant)

    def get_variant_by_id(
        variant_id: Annotated[str, "变体唯一标识 ID（必填），可通过 list_response_variants 获取"],
    ) -> Optional[ApiResponseVariant]:
      """
      查询指定响应变体的详细信息（含完整响应体）。

      用途：根据 variant_id 获取单个变体的完整配置，包括 response（响应体）等
           list_response_variants 列表中省略的大字段。

      场景：当需要查看或修改某个变体的完整响应体时调用。
           通常先通过 list_response_variants 获取精简列表和 variant_id，
           再调用此接口查看完整详情。

      Args:
        variant_id: 变体唯一标识 ID（必填）

      Returns:
        变体详情字典，包含以下字段：
        - id (str): 变体唯一标识
        - api_data_id (str): 所属 API 记录 ID
        - name (str): 变体名称
        - response (str): 变体响应体，JSON 字符串
        - enabled (bool): 是否启用
        - timeout (int): 超时时间（毫秒），0 表示不限制
        - operator (str): 最后更新者
        - type (str): 创建来源类型，'USER' / 'MCP'
        - created_at (str): 创建时间
        - updated_at (str): 更新时间

        若 variant_id 不存在则返回 None。
      """
      if not variant_id:
        return None
      db = MockDBCache.get(self.work_dir)
      return db.get_variant_by_id(variant_id)

    self.mcp.add_tool(get_variant_by_id)

    # ---- 测试组（TEST_GROUP）工具面 ----
    # 组内 item 本质是 api_data 行：改/删用 update_mock_api / delete_mock_api，
    # 变体用现有 variant 四件套；此处仅提供组级管理能力

    def list_test_groups(
        name_like: Annotated[Optional[str], "按组名称模糊搜索，为空则不筛选"] = None,
        enabled: Annotated[Optional[bool], "按启用状态筛选，True 仅启用组、False 仅停用组、None 不筛选"] = None,
        page_num: Annotated[int, "页码（从 1 开始），默认 1"] = 1,
        page_size: Annotated[int, "每页条数，默认 20，最大 100"] = 20,
    ) -> PaginatedTestGroupList:
      """
      列出测试组（分页 + 摘要）。

      用途：测试组 = 一组 mock 接口数据的命名集合，启用后在同 (path,method,ct,params)
           键处遮蔽底层数据（TEST_GROUP > USER > MCP > MITMPROXY）。本工具浏览
           现有组及其启用状态、条目数。

      场景：查找组 ID 供 enable_test_group / copy_api_to_test_group 使用，
           或确认「当前有哪些组、谁在遮蔽」时调用。

      Args:
        name_like: 按组名称模糊搜索（可选）
        enabled: 按启用状态筛选（可选）
        page_num: 页码（从 1 开始），默认 1
        page_size: 每页条数，默认 20，最大 100

      Returns:
        分页响应字典，包含以下字段：
        - total (int): 符合筛选条件的组总数
        - page_num (int): 当前页码
        - page_size (int): 每页条数
        - has_more (bool): 是否还有更多数据
        - list (list): 当前页组摘要，每项含 id/name/enabled/operator/item_count/created_at/updated_at
      """
      query: TestGroupQuery = {}
      if name_like is not None:
        query['name_like'] = name_like
      if enabled is not None:
        query['enabled'] = enabled

      page_num = max(1, page_num)
      page_size = max(1, min(page_size, 100))

      db = MockDBCache.get(self.work_dir)
      total = db.get_test_group_count(query=query)
      rows = db.get_test_group_list_page(query=query, page_num=page_num, page_size=page_size)
      return {
        'total': total,
        'page_num': page_num,
        'page_size': page_size,
        'has_more': page_num * page_size < total,
        'list': rows,
      }

    self.mcp.add_tool(list_test_groups)

    def get_test_group(
        group_id: Annotated[str, "测试组 ID（必填），可通过 list_test_groups 获取"],
    ) -> Optional[TestGroupDetail]:
      """
      查询测试组详情（组字段 + 组内接口条目完整列表）。

      用途：查看某测试组的名称、启用状态及全部组内条目（api_data 完整行，
           含 params/response/变体绑定等）。

      Args:
        group_id: 测试组 ID（必填）

      Returns:
        组详情字典（含 items 条目列表）；group_id 不存在返回 None。
      """
      if not group_id:
        return None
      db = MockDBCache.get(self.work_dir)
      return db.get_test_group(group_id)

    self.mcp.add_tool(get_test_group)

    def get_enabled_test_group() -> Optional[TestGroupSummary]:
      """
      查询当前启用的测试组（全局至多一个启用组）。

      用途：「当前谁在遮蔽 base 数据」的探针——启用组的条目在同键处遮蔽
           USER/MCP/MITMPROXY 数据；无启用组时返回 None。

      Returns:
        启用组摘要（含 item_count）；无启用组返回 None。
      """
      db = MockDBCache.get(self.work_dir)
      return db.get_enabled_test_group_summary()

    self.mcp.add_tool(get_enabled_test_group)

    def create_test_group(
        name: Annotated[str, "测试组名称（必填），允许重名"],
    ) -> McpOperationResultWithOptionalId:
      """
      创建一个新测试组（初始为停用状态）。

      用途：新建场景数据集容器。创建后 enabled=False，需经
           enable_test_group 启用后才参与遮蔽。

      组合：创建成功后用 copy_api_to_test_group 拷入存量接口数据，
           或 create_mock_api(group_id=...) 直接在组内造数；
           启用组后需重启 mock 服务才生效。
      完整工作流见 get_mock_guide('TEST_GROUPS')。

      Args:
        name: 测试组名称（必填）

      Returns:
        dict:
        - success (bool): 是否创建成功
        - id (str | None): 新组 ID
        - status_code (int): 状态码
        - status_msg (str): 结果描述
      """
      db = MockDBCache.get(self.work_dir)
      record: TestGroupRecord = {'name': name, 'operator': 'MCP'}
      return _mcp_result(db.insert_test_group(record))

    self.mcp.add_tool(create_test_group)

    def update_test_group(
        group_id: Annotated[str, "要修改的测试组 ID（必填），可通过 list_test_groups 获取"],
        name: Annotated[str, "新的组名称（必填）"],
    ) -> McpOperationResult:
      """
      修改测试组名称（仅 name 可改；启用态由 enable/disable 工具管理）。

      注意：修改需重启 mock 服务后生效。

      Args:
        group_id: 测试组 ID（必填）
        name: 新的组名称（必填）

      Returns:
        {"success": bool} 表示修改成功或失败。
      """
      db = MockDBCache.get(self.work_dir)
      record: TestGroupRecord = {'id': group_id, 'name': name, 'operator': 'MCP'}
      return _mcp_result(db.update_test_group(record))

    self.mcp.add_tool(update_test_group)

    def delete_test_group(
        group_id: Annotated[str, "要删除的测试组 ID（必填），可通过 list_test_groups 获取"],
    ) -> McpOperationResult:
      """
      删除测试组并级联删除其全部组内条目与变体。

      警告：级联删除不可恢复——组内 api_data 行及其绑定变体一并清除，
           仅影响组数据，不动 base 层（USER/MCP/MITMPROXY）数据。
      注意：删除需重启 mock 服务后生效。

      Args:
        group_id: 测试组 ID（必填）

      Returns:
        {"success": bool} 表示删除成功或失败。
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.delete_test_group(group_id))

    self.mcp.add_tool(delete_test_group)

    def enable_test_group(
        group_id: Annotated[str, "要启用的测试组 ID（必填），可通过 list_test_groups 获取"],
    ) -> McpOperationResult:
      """
      启用指定测试组（原子顶替：全局至多一个启用组）。

      用途：启用后该组条目在 mock 服务同 (path,method,ct,params) 键处
           遮蔽底层数据；若已有启用组会被顶替为停用。

      注意：启用仅写库，需重启 mock 服务后生效（启动时装载启用组快照）。

      Args:
        group_id: 测试组 ID（必填）

      Returns:
        {"success": bool} 表示启用成功或失败。
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.enable_test_group(group_id))

    self.mcp.add_tool(enable_test_group)

    def disable_test_group() -> McpOperationResult:
      """
      停用当前启用的测试组（无参，清掉全部启用态）。

      用途：结束组遮蔽，恢复 base 数据命中。

      注意：停用仅写库，需重启 mock 服务后生效。

      Returns:
        {"success": bool} 表示停用成功或失败。
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.disable_test_group())

    self.mcp.add_tool(disable_test_group)

    def copy_api_to_test_group(
        api_id: Annotated[str, "源 API 记录 ID（必填），可通过 list_mock_apis 获取；不限类型（组→组拷贝即移组路径）"],
        group_id: Annotated[str, "目标测试组 ID（必填），可通过 list_test_groups 获取"],
        copy_variants: Annotated[bool, "是否连同绑定的响应变体一起拷贝（保序保 enabled 态），默认 True"] = True,
        enabled: Annotated[bool, "组内副本是否启用，默认 True（组启用∧item启用才参与遮蔽）"] = True,
    ) -> McpOperationResultWithOptionalId:
      """
      把一条已有 API 数据拷贝为测试组内副本（快照语义）。

      用途：组数据的主入口——把 base 或别组的接口配置拷入目标组，
           副本 type='TEST_GROUP'、group_id 指向目标组（创建后不可变），
           源数据不变。

      场景：搭建场景数据集时先建好组，再把要改写的接口逐个拷入，
           之后在组内用 update_mock_api / update_response_variant 改组副本。
      组合：灌完数据后 enable_test_group 启用，再重启 mock 服务生效。

      Args:
        api_id: 源 API 记录 ID（必填）
        group_id: 目标测试组 ID（必填）
        copy_variants: 是否拷贝响应变体（可选，默认 True）
        enabled: 组内副本是否启用（可选，默认 True）

      Returns:
        dict:
        - success (bool): 是否拷贝成功
        - id (str | None): 新组内条目 ID；失败时为 None
        - status_code (int): 状态码
        - status_msg (str): 结果描述
      """
      db = MockDBCache.get(self.work_dir)
      return _mcp_result(db.copy_api_to_group(api_id, group_id, copy_variants=copy_variants, enabled=enabled, operator='MCP'))

    self.mcp.add_tool(copy_api_to_test_group)

    def list_mock_assets(
        kind: Annotated[Optional[str], "资源类型过滤：image/video/other；不传返回全部"] = None,
        name_like: Annotated[Optional[str], "文件名包含子串过滤（不区分大小写）"] = None,
        use_lan_ip: Annotated[
          bool, "url 用局域网 IP 拼接（消费方是手机/其他设备时传 True）；默认 False 用 127.0.0.1"] = False,
        page_num: Annotated[int, "页码，从 1 起，默认 1"] = 1,
        page_size: Annotated[int, "每页条数，默认 50，上限 200"] = 50,
    ) -> Dict[str, Any]:
      """
      列出 mock 服务本地静态资源目录中可用的文件及可直接引用的 URL。

      用途：造 mock 数据时，响应中的图片/视频等静态资源地址应从本工具的
           返回清单中选取，不要编造不可达的外链地址。

      机制要点：mock 服务将 work_dir/static/ 顶层文件 serve 在
           http://<host>:<port>/static/<文件名>；仅顶层文件可被服务
           （basename 语义），子目录内文件不在本列表。响应文本中扩展名命中
           include_files 配置的 URL 会被服务端按 basename 重写到本地
           static 目录；默认名单仅图片系扩展名，视频须直写 url。

      组合：创建/更新 mock 数据前调用本工具获取可用资源 URL；条目多时
           用 name_like 检索或按 has_more 翻页；目录为空时按 static_dir
           提示用户把资源文件放入该目录。

      Args:
        kind: 资源类型过滤（可选）：'image' / 'video' / 'other'，不传返回全部
        name_like: 文件名包含子串过滤（可选，不区分大小写）
        use_lan_ip: url 用局域网 IP 拼接（可选，默认 False 用 127.0.0.1；
                  消费方是手机等其他设备时传 True）
        page_num: 页码，从 1 起（可选，默认 1）
        page_size: 每页条数（可选，默认 50，上限 200）

      Returns:
        dict:
        - static_dir (str): 静态资源目录绝对路径
        - base_url (str): 静态资源 URL 前缀（按 use_lan_ip 选择的 host）
        - lan_base_url (str): 局域网 IP 前缀（无条件返回，供自助换算）
        - total (int): 过滤后条目总数
        - page_num / page_size (int): 实际生效的分页参数
        - has_more (bool): 是否还有下一页
        - files (list): [{file_name, url, ext, size, kind}]，按 mtime 倒序
        - usage_hint (str): 使用指引
      """
      static_dir = os.path.abspath(os.path.join(self.work_dir, MOCK_ASSETS_DIR_NAME))
      host = get_ip_address() if use_lan_ip else '127.0.0.1'
      base_url = f'http://{host}:{self.mock_server_port}{STATIC_DIR}'
      lan_base_url = f'http://{get_ip_address()}:{self.mock_server_port}{STATIC_DIR}'

      entries: List[Dict[str, Any]] = []
      if os.path.isdir(static_dir):
        for entry in os.scandir(static_dir):
          try:
            if entry.name.startswith('.') or not entry.is_file():
              continue
            if name_like is not None and name_like.lower() not in entry.name.lower():
              continue
            ext = os.path.splitext(entry.name)[1].lower()
            entry_kind = _asset_kind(ext)
            if kind is not None and entry_kind != kind:
              continue
            stat = entry.stat()
          except OSError:
            continue
          entries.append({
            'file_name': entry.name, 'ext': ext, 'size': stat.st_size,
            'kind': entry_kind, '_mtime': stat.st_mtime,
          })
      # mtime 倒序（新放入的资源排前），同 mtime 按 file_name 兜底保证翻页稳定
      entries.sort(key=lambda e: (-e['_mtime'], e['file_name']))
      total = len(entries)
      page_num = max(1, page_num)
      page_size = min(MOCK_ASSETS_PAGE_SIZE_MAX, max(1, page_size))
      page_items = entries[(page_num - 1) * page_size:page_num * page_size]
      return {
        'static_dir': static_dir,
        'base_url': base_url,
        'lan_base_url': lan_base_url,
        'total': total,
        'page_num': page_num,
        'page_size': page_size,
        'has_more': page_num * page_size < total,
        'files': [
          {'file_name': item['file_name'], 'url': f'{base_url}/{item["file_name"]}',
           'ext': item['ext'], 'size': item['size'], 'kind': item['kind']}
          for item in page_items
        ],
        'usage_hint': MOCK_ASSETS_USAGE_HINT,
      }

    self.mcp.add_tool(list_mock_assets)

  # 优雅关闭前的自定义清理逻辑
  async def _before_shutdown(self) -> None:
    """在触发 uvicorn 关闭前执行，关闭 DB 连接"""
    MockDBCache.close_all()

  # 轮询 stop_event，检测到后先执行 _before_shutdown，再设置 should_exit 优雅关闭
  async def _stop_watcher(self) -> None:
    while not self.stop_event.is_set():
      await asyncio.sleep(0.5)
    MCP_LOGGER.info('MCP_SERVER 收到 stop_event 信号，正在优雅关闭...')
    # 1. 先执行自定义保存/清理逻辑
    await self._before_shutdown()
    # 2. 再触发 uvicorn 优雅关闭
    if self._uvicorn_server is not None:
      self._uvicorn_server.should_exit = True

  # 启动 MCP 服务
  def start_server(self) -> None:
    MCP_LOGGER.info('>' * 10 + ' MCP 服务启动...')
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
      loop.run_until_complete(self._serve())
    finally:
      loop.close()

  async def _serve(self) -> None:
    # 获取 MCP 底层 Starlette app，添加 /ping 路由
    app = self.mcp.streamable_http_app()
    app.routes.append(Route('/ping', lambda request: JSONResponse({'data': 'pong!'}), methods=['GET']))

    # 无控制台环境（mcp_log=False）下使用禁用 StreamHandler 的日志配置，
    # 避免 uvicorn DefaultFormatter 访问 sys.stdout.isatty() 报错
    if self.mcp_log:
      log_config = uvicorn.config.LOGGING_CONFIG
    else:
      log_config = {
        'version': 1,
        'disable_existing_loggers': False,
        'handlers': {
          'default': {'class': 'logging.NullHandler'},
          'access': {'class': 'logging.NullHandler'},
          'error': {'class': 'logging.NullHandler'},
        },
        'loggers': {
          'uvicorn': {'handlers': ['default'], 'level': 'INFO', 'propagate': False},
          'uvicorn.error': {'handlers': ['error'], 'level': 'INFO', 'propagate': False},
          'uvicorn.access': {'handlers': ['access'], 'level': 'INFO', 'propagate': False},
        },
      }
    config = uvicorn.Config(app, host='127.0.0.1', port=self.port, log_level='info', log_config=log_config)
    self._uvicorn_server = uvicorn.Server(config)

    # 启动 stop_event 监听协程
    if self.stop_event is not None:
      asyncio.ensure_future(self._stop_watcher())

    await self._uvicorn_server.serve()


# -------------------
# 进程管理（与 asyncio_mitmproxy_server.py 结构对齐）
# -------------------

# MCP 服务进程入口
def run_mcp_server(
    config: McpServerRunConfig,
    stop_event: Optional[EventType] = None,
    log_queue: Optional[Queue] = None,
) -> None:
  """运行 MCP 服务"""
  try:
    configure_logging('child', log_queue)
  except Exception:
    pass  # 日志通道初始化失败不拖死服务进程
  MCP_LOGGER.info(f'mcp_config: {config}')
  port = config.get('port', 8765)
  work_dir = config.get('work_dir', '.')
  mcp_log = config.get('mcp_log', True)
  app_server_port = config.get('app_server_port', 5050)
  mock_server_port = config.get('mock_server_port', 5000)
  server = McpServer(
    port=port, work_dir=work_dir, stop_event=stop_event, mcp_log=mcp_log,
    app_server_port=app_server_port, mock_server_port=mock_server_port,
  )
  server.start_server()


# 启动 MCP 服务
def start_mcp_server(config: McpServerRunConfig, stop_event: Optional[EventType] = None) -> Process:
  """启动 MCP 服务子进程"""
  MCP_LOGGER.info('Start MCP Server')
  mcp_process = Process(
    target=run_mcp_server, args=(config, stop_event, get_log_queue()),
    name='mcp_server', daemon=True,
  )
  mcp_process.start()
  MCP_LOGGER.info('MCP Server is running')
  return mcp_process
