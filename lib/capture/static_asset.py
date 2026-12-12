# -*- coding: utf-8 -*-
from typing import List, Optional

from mitmproxy import http

from app_types.mitmproxy_types import (
  CapturePhase,
  StaticCacheDict,
  StaticIndexDict,
  StaticRecord,
)
from config.enum.BIZ_CODE import BIZ_SUCCESS
from lib import mitmproxy_lib
from lib.capture.constants import DEFAULT_FLUSH_BATCH_SIZE
from lib.db import MockDB
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import (
  create_md5,
  is_file_request,
  is_url_match,
)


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
