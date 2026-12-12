# -*- coding: utf-8 -*-
"""
mitmproxy 抓包相关的类型定义
"""
from enum import Enum
from typing import TYPE_CHECKING, Dict, List, Protocol, Set, Tuple, TypedDict, Union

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
  capture_session_id: str  # 抓包会话 id


# 抓包包含 path 规则类型（正则字符串或正则字符串列表）
IncludePath = Union[str, List[str]]


class MitmproxyConfig(TypedDict, total=False):
  """
  mitmproxy 抓包配置文件结构

  对应 config/mitmproxy_config.json 文件内容。
  """
  include_path: IncludePath  # 抓包链接要包含的文本内容（正则字符串或正则字符串列表）
  static_include_path: List[str]  # 抓包静态资源链接要包含的文本内容（正则字符串列表）
  incremental_save: bool  # 边抓边存开关，默认 false（关 = 旧语义：done() 一次性入库）
  flush_batch_size: int  # 攒批入库阈值（pending 内 unique key 数），仅 incremental_save 开时生效，缺失/非法时回落默认值
  managed_browser: bool  # 托管浏览器开关，默认 false；仅主进程消费（拉起 Chrome/Edge 免证书抓包），不传入子进程
  managed_browser_kind: str  # 托管浏览器探测档位：'auto'（Chrome→Edge，默认）/'chrome'/'edge'（显式档严格语义，缺失不回落）


class MitmproxyRunConfig(TypedDict, total=False):
  """
  mitmproxy 运行配置文件结构
  """
  host: str
  port: int
  work_dir: str
  mitmproxy_log: bool
  session_id: str  # 抓包会话 id（父进程铸造传入，缺省时子进程自铸兜底）


# 抓包缓存数据结构: {search_key: {md5_key: ApiRecord, ...}, ...}
ResponseCacheDict = Dict[str, Dict[str, ApiRecord]]

# 静态资源缓存数据结构: {md5_key: StaticRecord, ...}
StaticCacheDict = Dict[str, StaticRecord]

# 已落库 key → api_id 索引（与 ResponseCacheDict 同构，会话常驻，只存 id 极轻）
KeyIndexDict = Dict[str, Dict[str, str]]  # {search_key: {md5_key: api_id}, ...}

# 静态资源已落库索引: {md5_key: static_row_id, ...}
StaticIndexDict = Dict[str, str]

# 死信集：本会话写入后被外部删除的 key，后续命中丢弃（尊重显式删除意图）
DeadKeySet = Set[Tuple[str, str]]  # {(search_key, md5_key), ...}


# 抓包事件阶段：标记 flow 事件来自哪个 mitmproxy 钩子
class CapturePhase(Enum):
  REQUEST = 'request'
  RESPONSE = 'response'


# 抓包事件消费者协议：handle 消费 flow 事件，flush 收尾入库
class CaptureConsumer(Protocol):
  def handle(self, phase: CapturePhase, flow: 'http.HTTPFlow') -> None: ...
  def flush(self) -> None: ...
