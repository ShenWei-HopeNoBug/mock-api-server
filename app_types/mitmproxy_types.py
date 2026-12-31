# -*- coding: utf-8 -*-
"""
mitmproxy 抓包相关的类型定义
"""
from enum import Enum
from typing import TYPE_CHECKING, Dict, List, Optional, Protocol, Set, Tuple, TypedDict, Union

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
  capture_record: bool  # 录制订阅开关（ApiRecordConsumer + StaticAssetConsumer），默认 true = 现状
  capture_watch: bool  # 触发订阅开关（RuleMatchConsumer），默认 false；开时主进程建事件 queue 与 reader
  agent_dispatch: bool  # agent 投递总闸，默认 false（安全向：投递是付费副作用）；仅主进程消费


# ---------------------------------------------------
# watch 触发订阅：规则与事件结构
#
# trigger / event / dispatch 三层 = 「触发 → 语义封装 → 投递」结构，
# 各层独立演进：trigger 将来加 source 类型/JSON 断言，event 为跨源通用事件包，
# dispatch 将来加 sink 生态/成本闸。
# 存储：capture.db capture_rule 表（三层原样落列，dispatch.sinks 走 rule_sink 关联表）。
# ---------------------------------------------------
class RuleTrigger(TypedDict, total=False):
  """触发规则匹配条件：条件间为 AND，缺省/空 = 任意不约束"""
  source: str  # 触发源类型，当前仅 'capture'（预留 timer/file/test_run）
  method: List[str]  # HTTP 方法列表；空 = 任意
  url_pattern: str  # url 正则，复用 is_url_match 语义；必填谓词，空 = 不匹配
  response_status: List[int]  # 响应状态：int 数组枚举（'Nxx'/标量 int 形态已下线）；缺省/空 = 任意响应


class RuleEvent(TypedDict, total=False):
  """命中后产出事件的语义封装"""
  type: str  # 事件类型（订阅/分发键，词表 capture_event_type.code），约定点分隔如 'order.paid'
  description: str  # 规则级投递备注（仅本规则语境的描述）；单一来源，空即空
  type_description: str  # 词表释义（capture_event_type.description）；DAO 读侧附加，写侧忽略


class RuleDispatch(TypedDict, total=False):
  """事件投递策略"""
  cooldown_seconds: Union[int, float]  # 同 key 抑制窗口（秒）；窗口内命中只计数不 emit
  sinks: List[str]  # 投递目标 code 列表（capture.db agent_sink.code）；缺省/空 = 不投递


class CaptureRule(TypedDict, total=False):
  """
  抓包触发规则（watch 订阅）

  存储于 capture.db capture_rule 表，装配期 CaptureDB.list_rules 读出快照。
  """
  code: str  # 规则稳定身份（dedupe_key/cooldown 成分；改名不动）
  name: str  # 展示名
  enabled: bool  # 默认 true；装配侧过滤不进评估循环
  trigger: RuleTrigger
  event: RuleEvent
  dispatch: RuleDispatch
  created_at: str  # DAO 读侧附加（list/page 返回携带），写侧忽略
  updated_at: str  # DAO 读侧附加（list/page 返回携带），写侧忽略


class CaptureEventPayload(TypedDict, total=False):
  """
  跨进程事件载荷（mp.Queue 传输 dict）

  将来 webhook sink 直接序列化同一份 dict。
  """
  event_type: str  # 事件类型（agent 订阅键）
  rule_code: str  # 规则身份（管理面句柄）
  rule_name: str
  description: str  # 规则级投递备注
  type_description: str  # 词表释义；与 description 各源独立（分字段投递，非回落）
  session_id: str
  method: str
  url: str
  status_code: int
  dedupe_key: str  # md5(rule_code + method + url + sorted_params)，含 rule_code 防跨规则折叠
  params_trunc: str  # 请求参数脱敏+截断（≤2048 字符）
  resp_md5: str
  resp_size: int
  resp_excerpt: str  # 响应文本脱敏+截断（≤2048 字符）；非文本类响应留空
  suppressed_count: int  # cooldown 窗口内被压制的重复命中数
  hit_at: str  # 命中时刻 'YYYY-MM-DD HH:MM:SS.mmm'


# ---------------------------------------------------
# capture.db 配置管理面：分页查询过滤契约
# 供 list_*_page/get_*_count 入参（UI 面板/MCP 读面）；
# 装配快照链路仍走 list_* 全量版，不用本组。
# ---------------------------------------------------
class CaptureRuleQuery(TypedDict, total=False):
  """capture_rule 分页查询条件：条件间 AND，缺省/None 不约束"""
  code_like: Optional[str]  # 规则 code 模糊
  name_like: Optional[str]  # 展示名模糊
  event_type: Optional[str]  # 事件类型 code 精确
  sink_code: Optional[str]  # 绑定该 sink 的规则（rule_sink EXISTS 子查询）
  enabled: Optional[bool]  # True/False 精确，None 不筛选
  url_like: Optional[str]  # trigger_url_pattern 文本模糊
  method: Optional[str]  # trigger_method JSON 数组包含该方法（json_each）
  create_start_time: Optional[str]  # 创建时间区间起点
  create_end_time: Optional[str]  # 创建时间区间终点


class AgentSinkQuery(TypedDict, total=False):
  """agent_sink 分页查询条件：条件间 AND，缺省/None 不约束"""
  code_like: Optional[str]  # sink code 模糊
  type: Optional[str]  # 执行体类型精确，当前仅 'devin_cli'
  enabled: Optional[bool]  # True/False 精确，None 不筛选


class CaptureEventTypeQuery(TypedDict, total=False):
  """capture_event_type 分页查询条件：条件间 AND，缺省/None 不约束"""
  code_like: Optional[str]  # 词表 code 模糊
  name_like: Optional[str]  # 展示名模糊
  enabled: Optional[bool]  # True/False 精确，None 不筛选


class MitmproxyRunConfig(TypedDict, total=False):
  """
  mitmproxy 运行配置文件结构（父进程装配 → share_dict 下传子进程）
  """
  host: str
  port: int
  work_dir: str
  mitmproxy_log: bool
  session_id: str  # 抓包会话 id（父进程铸造传入，缺省时子进程自铸兜底）
  capture_rules: List[CaptureRule]  # watch 规则快照（父进程自 capture.db 读出；子进程零存储接触）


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
