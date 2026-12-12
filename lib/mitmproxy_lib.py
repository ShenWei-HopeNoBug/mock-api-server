# -*- coding: utf-8 -*-
from typing import TYPE_CHECKING, Tuple

from app_types.db_types import ApiRecord
from app_types.mitmproxy_types import (
  ResponseCacheDict,
  StaticCacheDict,
  StaticRecord,
)
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import (
  JsonFormat,
  create_md5,
  error_catch,
  get_multipart_dict,
)

if TYPE_CHECKING:
  # 仅类型检查期引入，运行期不把 mitmproxy 重依赖拖进 import 链
  from mitmproxy import http


# 提取请求参数为 json string（GET query / POST 按 content-type 三分支），抓包各消费者共用
def extract_request_params(flow: 'http.HTTPFlow') -> str:
  method: str = flow.request.method
  params: str = '{}'
  raw_content_type: str = (flow.request.headers.get('content-type') or '').lower()
  if method == 'POST':
    # 表单提交：键值对形式，直接转 dict
    if 'application/x-www-form-urlencoded' in raw_content_type:
      params = JsonFormat.dumps(dict(flow.request.urlencoded_form or {}))
    # JSON 请求体：原始文本可能是非标准 JSON，format_json_string 做容错格式化
    elif 'application/json' in raw_content_type:
      params = JsonFormat.format_json_string(flow.request.get_text() or '{}')
    # 文件上传：multipart 内可能含文件字段，get_multipart_dict 对 file 传参做特殊处理（提取文件名等）
    elif 'multipart/form-data' in raw_content_type:
      CATCH_LOGGER.debug(
        'content-type 为 multipart/form-data，针对内部的 file 传参作特殊处理：\n{}'.format(flow.request.url))
      params = JsonFormat.dumps(get_multipart_dict(flow.request.multipart_form))
    # 其他 POST content-type（如 text/plain、application/xml 等）不提取参数，保持默认空对象
  elif method == 'GET':
    # GET 请求参数在 query string 中，直接转 dict
    params = JsonFormat.dumps(dict(flow.request.query.copy()))
  return params


# 计算抓包记录的去重键（search_key 桶键 + md5_key 条目键），供写入与索引回填共用
def build_response_cache_keys(record: ApiRecord) -> Tuple[str, str]:
  url: str = record.get('url', '')
  method: str = record.get('method', '')
  params: str = record.get('params', JsonFormat.dumps({}))
  request_content_type: str = record.get('request_content_type', 'NONE')

  # 这里的 params 数据做下键名排序，便于相同参数key乱序进行去重匹配
  sort_params: str = JsonFormat.format_and_sort_json_string(params)

  secret_key = '{}-{}-{}'.format(method, request_content_type, sort_params)
  md5_key = create_md5(secret_key)
  search_key = '{}-{}-{}'.format(url, method, request_content_type)
  return search_key, md5_key


# 保存抓包数据到缓存
@error_catch(error_msg='保存抓包数据到缓存失败')
def save_response_to_cache(record: ApiRecord, cache: ResponseCacheDict) -> None:
  search_key, md5_key = build_response_cache_keys(record)
  # 创建新 url 的答案映射 dict
  if search_key not in cache:
    cache[search_key] = {}

  # 添加新的请求 response 内容
  cache[search_key][md5_key] = record


# 保存静态资源数据到缓存
def save_static_to_cache(record: StaticRecord, cache: StaticCacheDict) -> None:
  url: str = record.get('url', '')
  if not url:
    return
  search_key = create_md5(url)
  cache[search_key] = record
