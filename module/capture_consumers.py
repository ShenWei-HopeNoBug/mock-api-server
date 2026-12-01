# -*- coding: utf-8 -*-
from enum import Enum
from typing import Dict, List, Optional, Protocol, Union

from mitmproxy import http

from app_types.db_types import ApiRecord
from app_types.mitmproxy_types import (
  ResponseCacheDict,
  StaticCacheDict,
  StaticRecord,
)
from lib import mitmproxy_lib
from lib.db import MockDB
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import (
  JsonFormat,
  get_multipart_dict,
  get_request_content_type,
  is_file_request,
  is_url_match,
)


# 抓包事件阶段：标记 flow 事件来自哪个 mitmproxy 钩子
class CapturePhase(Enum):
  REQUEST = 'request'
  RESPONSE = 'response'


# 抓包事件消费者协议：handle 消费 flow 事件，flush 收尾入库
class CaptureConsumer(Protocol):
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None: ...
  def flush(self) -> None: ...


# flow 事件顺序派发器：逐消费者调用，单消费者异常隔离不拖死事件源
class FlowDispatcher:
  def __init__(self, consumers: List[CaptureConsumer]) -> None:
    self.consumers: List[CaptureConsumer] = consumers

  # 向全部消费者派发 flow 事件
  def dispatch(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    for consumer in self.consumers:
      try:
        consumer.handle(phase, flow)
      except Exception:
        CATCH_LOGGER.exception('抓包消费者处理事件异常：{}'.format(type(consumer).__name__))

  # 按注册序触发全部消费者收尾入库
  def flush_all(self) -> None:
    for consumer in self.consumers:
      try:
        consumer.flush()
      except Exception:
        CATCH_LOGGER.exception('抓包消费者收尾入库异常：{}'.format(type(consumer).__name__))


# API 抓包记录消费者：订阅 RESPONSE 事件，过滤命中后内存攒批，flush 统一入库
class ApiRecordConsumer:
  def __init__(self, mock_db: MockDB, include_path: Union[str, List[str]] = '') -> None:
    self.mock_db: MockDB = mock_db
    # 抓包包含的 path（正则字符串或正则字符串列表）
    self.include_path: Union[str, List[str]] = include_path
    # 抓包缓存数据 dict
    # 结构: {search_key: {md5_key: ApiRecord, ...}, ...}
    self.response_cache_dict: ResponseCacheDict = {}

  # 处理 flow 事件（仅消费 RESPONSE 阶段，其余忽略）
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    if phase is not CapturePhase.RESPONSE:
      return

    url: str = flow.request.url
    # 请求检查
    if not self.__check_response(flow.request, flow.response):
      CATCH_LOGGER.debug('不满足抓取条件：{}'.format(url))
      return

    # 请求链接
    method: str = flow.request.method

    # 请求参数，统一用 json string
    params: str = '{}'

    # 根据请求的 content-type 提取参数，统一转为 json string
    raw_content_type: str = (flow.request.headers.get('content-type') or '').lower()
    if method == 'POST':
      # 表单提交：键值对形式，直接转 dict
      if 'application/x-www-form-urlencoded' in raw_content_type:
        params = JsonFormat.dumps(dict(flow.request.urlencoded_form or {}))
      # JSON 请求体：原始文本可能是非标准 JSON，format_json_string 做容错格式化
      elif 'application/json' in raw_content_type:
        params_json: str = flow.request.get_text() or '{}'
        params = JsonFormat.format_json_string(params_json)
      # 文件上传：multipart 内可能含文件字段，get_multipart_dict 对 file 传参做特殊处理（提取文件名等）
      elif 'multipart/form-data' in raw_content_type:
        CATCH_LOGGER.debug('content-type 为 multipart/form-data，针对内部的 file 传参作特殊处理：\n{}'.format(url))
        multipart_dict: Dict[str, str] = get_multipart_dict(flow.request.multipart_form)
        params = JsonFormat.dumps(multipart_dict)
      # 其他 POST content-type（如 text/plain、application/xml 等）不提取参数，保持默认空对象
    elif method == 'GET':
      # GET 请求参数在 query string 中，直接转 dict
      params = JsonFormat.dumps(dict(flow.request.query.copy()))

    # 响应内容，统一用 json string
    # __check_response 已确保 flow.response 非空
    response: str = '{}' if not flow.response else flow.response.get_text() or '{}'

    request_content_type = get_request_content_type(raw_content_type, method)

    record: ApiRecord = {
      "type": "MITMPROXY",
      "url": url,
      "method": method,
      "request_content_type": request_content_type,
      "params": params,
      "response": response,
    }

    mitmproxy_lib.save_response_to_cache(record, self.response_cache_dict)

  # 收尾：提取全部抓包记录批量入库并清空缓存
  def flush(self) -> None:
    # 从 response_cache_dict 提取全部抓包记录
    # 缓冲结构: {search_key: {md5_key: ApiRecord, ...}, ...}
    records: List[ApiRecord] = []
    for response_data in self.response_cache_dict.values():
      for record in response_data.values():
        records.append(record)

    CATCH_LOGGER.info('----> 正在保存抓包数据，共 {} 条'.format(len(records)))
    self.mock_db.batch_insert_api(records)
    self.response_cache_dict = {}

  # 检查请求是否需要被抓取保存
  def __check_response(self, request: http.Request, response: Optional[http.Response]) -> bool:
    # response 为空，跳过
    if response is None:
      return False

    # 请求链接
    url: str = request.url

    # 排除文件类型的请求
    if is_file_request(url):
      return False

    # 需要包含的请求
    if not is_url_match(url, self.include_path):
      return False

    response_content_type: str = response.headers.get('Content-Type') or ''
    # 忽略 json 以外的响应内容
    if 'application/json' not in response_content_type.lower():
      return False

    return True


# 静态资源录制消费者：订阅 REQUEST 事件，命中后内存攒批，flush 统一入库
class StaticAssetConsumer:
  def __init__(self, mock_db: MockDB, static_include_path: Optional[List[str]] = None) -> None:
    self.mock_db: MockDB = mock_db
    # 静态资源包含的 path（正则字符串列表）
    self.static_include_path: List[str] = static_include_path or []
    # 抓取静态资源缓存数据 dict
    # 结构: {md5_key: StaticRecord, ...}
    self.static_cache_dict: StaticCacheDict = {}

  # 处理 flow 事件（仅消费 REQUEST 阶段，其余忽略）
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    if phase is not CapturePhase.REQUEST:
      return

    url: str = flow.request.url
    # 非文件请求，跳过
    if not is_file_request(url):
      return

    # 检测链接内容是否符合配置
    if not is_url_match(url, self.static_include_path):
      return

    record: StaticRecord = {
      "type": "MITMPROXY",
      "url": url,
    }
    mitmproxy_lib.save_static_to_cache(record, self.static_cache_dict)

  # 收尾：提取全部静态资源 URL 批量入库并清空缓存
  def flush(self) -> None:
    urls: List[str] = [record.get('url', '') for record in self.static_cache_dict.values()]
    CATCH_LOGGER.info('----> 正在保存静态资源数据，共 {} 条'.format(len(urls)))
    self.mock_db.batch_insert_static(urls)
    self.static_cache_dict = {}
