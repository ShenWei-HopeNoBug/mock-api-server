# -*- coding: utf-8 -*-
from typing import Dict, List, Optional

from mitmproxy import http

from app_types.db_types import ApiRecord, ApiResponseUpdate
from app_types.mitmproxy_types import (
  CaptureConsumer,
  CapturePhase,
  DeadKeySet,
  IncludePath,
  KeyIndexDict,
  ResponseCacheDict,
  StaticCacheDict,
  StaticIndexDict,
  StaticRecord,
)
from config.enum.BIZ_CODE import BIZ_SUCCESS
from lib import mitmproxy_lib
from lib.db import MockDB
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import (
  JsonFormat,
  create_md5,
  get_multipart_dict,
  get_request_content_type,
  is_file_request,
  is_url_match,
)

# 攒批入库默认阈值（mitmproxy_config.json 缺失/非法时回落值）
DEFAULT_FLUSH_BATCH_SIZE = 20
# pending 缓冲上限（unique key 数）：flush 持续失败时的内存保险丝，触顶仅丢新 key
PENDING_MAX_KEYS = 2000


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


# API 抓包记录消费者：订阅 RESPONSE 事件，过滤命中后攒批增量入库
#
# 去重结构拆三层（micro-batch 增量入库核心）：
#   pending    脏缓冲——未落库的最新记录，同 key 覆盖合并，攒满 flush_batch_size 触发 flush
#   key_index  已落库索引——key → api_id，会话常驻（record 刷走后 key 不能跟着丢，否则
#              同 key 后续命中会再次 INSERT 产生重复行）
#   dead_keys  死信集——已入库行被外部删除的 key，后续命中丢弃（尊重显式删除意图）
# flush 复用 CaptureConsumer 协议方法：handle 阈值触发与 done() 终冲刷共用同一方法，
# 且全部在 mitmproxy 事件循环上同步执行——天然串行化，不存在在途写竞态
class ApiRecordConsumer:
  def __init__(
      self,
      mock_db: MockDB,
      include_path: IncludePath = '',
      incremental_save: bool = False,
      flush_batch_size: int = DEFAULT_FLUSH_BATCH_SIZE,
      session_id: str = '',
  ) -> None:
    self.mock_db: MockDB = mock_db
    # 抓包包含的 path（正则字符串或正则字符串列表）
    self.include_path: IncludePath = include_path
    # 边抓边存开关：关 = 旧语义（handle 只攒 pending，done() 一次入库；dead/上限门控均不生效）
    self.incremental_save: bool = incremental_save
    # 攒批入库阈值（pending 内 unique key 数），仅 incremental_save 开时生效
    self.flush_batch_size: int = flush_batch_size
    # 抓包会话 id（父进程铸造，落库到 capture_session_id 列供溯源）
    self.session_id: str = session_id
    # 抓包缓存数据 dict
    # 结构: {search_key: {md5_key: ApiRecord, ...}, ...}
    self.pending: ResponseCacheDict = {}
    # 已落库 key → api_id 索引
    # 结构: {search_key: {md5_key: api_id, ...}, ...}
    self.key_index: KeyIndexDict = {}
    # 死信集: {(search_key, md5_key), ...}
    self.dead_keys: DeadKeySet = set()
    # 已成功 flush 批次数（仅日志用）
    self.batch_seq: int = 0
    # pending 触顶后丢弃的新 key 计数（done() 汇总日志用）
    self.dropped_count: int = 0

  # pending 内 unique key 总数（去重名额口径：同 key 反复命中只占一个名额）
  def _pending_size(self) -> int:
    return sum(len(group) for group in self.pending.values())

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
      "capture_session_id": self.session_id,
    }

    search_key, md5_key = mitmproxy_lib.build_response_cache_keys(record)
    # 增量入库门控（关态 = 旧语义：dead/上限/阈值刷写均不生效，全量攒到 done() 一次入库）
    if self.incremental_save:
      # 本会话写入行已被外部删除（如用户抓包中删行），尊重删除意图丢弃后续命中
      if (search_key, md5_key) in self.dead_keys:
        CATCH_LOGGER.debug('命中已删除数据丢弃：{}'.format(url))
        return
      # pending 触顶仅丢新 key：已 pending 的 key 覆盖更新不占名额，照常放行
      pending_group = self.pending.get(search_key)
      if self._pending_size() >= PENDING_MAX_KEYS and (pending_group is None or md5_key not in pending_group):
        self.dropped_count += 1
        # 节流告警：首次及每满百次丢弃打一次，防刷日志
        if self.dropped_count == 1 or self.dropped_count % 100 == 0:
          CATCH_LOGGER.warning(
            '抓包缓冲已达上限 {}，丢弃新接口数据（累计丢弃 {}）'.format(PENDING_MAX_KEYS, self.dropped_count))
        return

    mitmproxy_lib.save_response_to_cache(record, self.pending)
    # 攒满阈值触发入库；flush 与 done() 共用本方法，全部在事件循环上同步执行
    if self.incremental_save and self._pending_size() >= self.flush_batch_size:
      self.flush()

  # 冲刷 pending 入库：新 key INSERT、老 key UPDATE（仅存 response）；失败整体保留待下轮重试
  def flush(self) -> None:
    if not self.pending:
      return

    # 按 key_index 有无 api_id 分流：新 key 走 INSERT、老 key 走 UPDATE
    # （record 其余字段皆是去重 key 成分，同 key 重复命中唯一变量是响应体）
    insert_records: List[ApiRecord] = []
    insert_keys: List[tuple] = []  # 与 insert_records 同序，用于回填 key_index
    update_records: List[ApiResponseUpdate] = []
    update_keys: List[tuple] = []  # 与 update_records 同序，用于 missing 标记 dead
    for search_key, group in self.pending.items():
      index_group = self.key_index.get(search_key) or {}
      for md5_key, record in group.items():
        api_id = index_group.get(md5_key)
        if api_id:
          update_records.append({'id': api_id, 'response': record.get('response', '{}')})
          update_keys.append((search_key, md5_key))
        else:
          insert_records.append(record)
          insert_keys.append((search_key, md5_key))

    # INSERT 先行：提交后立即回填 key_index，即使后续 UPDATE 失败，
    # 下轮重试时这些 key 已有 api_id 会走 UPDATE 路径，不会重复 INSERT（失败路径幂等）
    if insert_records:
      insert_result = self.mock_db.batch_insert_api(insert_records)
      if insert_result.get('status_code') != BIZ_SUCCESS:
        CATCH_LOGGER.error('抓包批次新增入库失败（pending 保留待重试）：{}'.format(insert_result.get('status_msg')))
        return
      insert_ids = insert_result.get('ids') or []
      for (search_key, md5_key), api_id in zip(insert_keys, insert_ids):
        self.key_index.setdefault(search_key, {})[md5_key] = api_id

    dead_count = 0
    if update_records:
      update_result = self.mock_db.batch_update_api_response(update_records)
      if update_result.get('status_code') != BIZ_SUCCESS:
        CATCH_LOGGER.error('抓包批次更新入库失败（pending 保留待重试）：{}'.format(update_result.get('status_msg')))
        return
      # 未命中 id = 行已被外部删除，对应 key 转死信，后续命中丢弃
      missing_ids = set(update_result.get('missing_ids') or [])
      for (search_key, md5_key), update_item in zip(update_keys, update_records):
        if update_item['id'] in missing_ids:
          self.dead_keys.add((search_key, md5_key))
          dead_count += 1

    self.pending = {}
    self.batch_seq += 1
    total_keys = sum(len(group) for group in self.key_index.values())
    CATCH_LOGGER.info(
      '抓包入库 batch #{}：新增 {} / 更新 {} / 标记 dead {}，累计 {} 个接口'.format(
        self.batch_seq, len(insert_records), len(update_records), dead_count, total_keys))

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


# 静态资源录制消费者：订阅 REQUEST 事件，命中后攒批增量入库
# 与 ApiRecordConsumer 对称但更简单：record 仅 url 无新数据可更新，
# 已落库 key 直接跳过（行被删时 index 中 id 失效但 skip 语义仍正确，天然尊重删除），
# 无需 UPDATE 路径与 dead set
class StaticAssetConsumer:
  def __init__(
      self,
      mock_db: MockDB,
      static_include_path: Optional[List[str]] = None,
      incremental_save: bool = False,
      flush_batch_size: int = DEFAULT_FLUSH_BATCH_SIZE,
      session_id: str = '',
  ) -> None:
    self.mock_db: MockDB = mock_db
    # 静态资源包含的 path（正则字符串列表）
    self.static_include_path: List[str] = static_include_path or []
    # 边抓边存开关：关 = 旧语义（handle 只攒 pending，done() 一次入库）
    self.incremental_save: bool = incremental_save
    # 攒批入库阈值（pending 内 unique key 数），仅 incremental_save 开时生效
    self.flush_batch_size: int = flush_batch_size
    # 抓包会话 id（父进程铸造，落库到 capture_session_id 列供溯源）
    self.session_id: str = session_id
    # 抓取静态资源缓存数据 dict
    # 结构: {md5_key: StaticRecord, ...}
    self.pending_static: StaticCacheDict = {}
    # 已落库 md5(url) → static 行 id 索引
    self.static_index: StaticIndexDict = {}
    # 已成功 flush 批次数（仅日志用）
    self.batch_seq: int = 0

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

    md5_key = create_md5(url)
    # 已落库的 url 重复命中无新数据可写，直接跳过
    if md5_key in self.static_index:
      return

    record: StaticRecord = {
      "type": "MITMPROXY",
      "url": url,
      "capture_session_id": self.session_id,
    }
    mitmproxy_lib.save_static_to_cache(record, self.pending_static)
    # 攒满阈值触发入库；flush 与 done() 共用本方法（关态攒到 done() 一次入库）
    if self.incremental_save and len(self.pending_static) >= self.flush_batch_size:
      self.flush()

  # 冲刷 pending 入库：全量 INSERT 并回填 static_index；失败整体保留待下轮重试
  def flush(self) -> None:
    if not self.pending_static:
      return

    pending_items = list(self.pending_static.items())
    urls: List[str] = [record.get('url', '') for _, record in pending_items]
    insert_result = self.mock_db.batch_insert_static(urls, capture_session_id=self.session_id)
    if insert_result.get('status_code') != BIZ_SUCCESS:
      CATCH_LOGGER.error('静态资源批次入库失败（pending 保留待重试）：{}'.format(insert_result.get('status_msg')))
      return
    # pending 内 url 均非空（handle 已过滤），ids 与入参一一对应
    insert_ids = insert_result.get('ids') or []
    for (md5_key, _), static_id in zip(pending_items, insert_ids):
      self.static_index[md5_key] = static_id

    self.pending_static = {}
    self.batch_seq += 1
    CATCH_LOGGER.info(
      '静态资源入库 batch #{}：新增 {}，累计 {} 个'.format(self.batch_seq, len(insert_ids), len(self.static_index)))
