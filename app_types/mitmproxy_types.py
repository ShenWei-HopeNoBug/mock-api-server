# -*- coding: utf-8 -*-
"""
mitmproxy 抓包相关的类型定义
"""
from enum import Enum
from typing import TYPE_CHECKING, Dict, List, Protocol, TypedDict, Union

from app_types.db_types import ApiRecord

if TYPE_CHECKING:
  # 仅类型检查期引入，运行期不把 mitmproxy 重依赖拖进 import 链
  from mitmproxy import http


class StaticRecord(TypedDict, total=False):
  """
  静态资源写入参数

  用于 save_static_to_cache 的入参，total=False 表示所有字段可选。
  """
  type: str  # 数据来源类型，如 'MITMPROXY'
  url: str  # 静态资源 URL


# 抓包包含 path 规则类型（正则字符串或正则字符串列表）
IncludePath = Union[str, List[str]]


class MitmproxyConfig(TypedDict, total=False):
  """
  mitmproxy 抓包配置文件结构

  对应 config/mitmproxy_config.json 文件内容。
  """
  include_path: IncludePath  # 抓包链接要包含的文本内容（正则字符串或正则字符串列表）
  static_include_path: List[str]  # 抓包静态资源链接要包含的文本内容（正则字符串列表）


class MitmproxyRunConfig(TypedDict, total=False):
  """
  mitmproxy 运行配置文件结构
  """
  host: str
  port: int
  work_dir: str
  mitmproxy_log: bool


# 抓包缓存数据结构: {search_key: {md5_key: ApiRecord, ...}, ...}
ResponseCacheDict = Dict[str, Dict[str, ApiRecord]]

# 静态资源缓存数据结构: {md5_key: StaticRecord, ...}
StaticCacheDict = Dict[str, StaticRecord]


# 抓包事件阶段：标记 flow 事件来自哪个 mitmproxy 钩子
class CapturePhase(Enum):
  REQUEST = 'request'
  RESPONSE = 'response'


# 抓包事件消费者协议：handle 消费 flow 事件，flush 收尾入库
class CaptureConsumer(Protocol):
  def handle(self, phase: CapturePhase, flow: 'http.HTTPFlow') -> None: ...
  def flush(self) -> None: ...
