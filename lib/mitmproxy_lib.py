# -*- coding: utf-8 -*-
from typing import Tuple

from app_types.db_types import ApiRecord
from app_types.mitmproxy_types import (
  ResponseCacheDict,
  StaticCacheDict,
  StaticRecord,
)
from lib.utils_lib import (
  JsonFormat,
  create_md5,
  error_catch,
)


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
