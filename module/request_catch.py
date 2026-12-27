# -*- coding: utf-8 -*-
import json
import os
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Event as EventType
from typing import List, Optional

from mitmproxy import http
from mitmproxy.tools.dump import DumpMaster

from app_types.mitmproxy_types import (
  CaptureConsumer,
  CapturePhase,
  CaptureRule,
  IncludePath,
  MitmproxyConfig,
)
from config.work_file import (
  DB_DATA_PATH,
  MITMPROXY_CONFIG_PATH,
)
from lib.capture import (
  DEFAULT_FLUSH_BATCH_SIZE,
  ApiRecordConsumer,
  FlowDispatcher,
  RuleMatchConsumer,
  StaticAssetConsumer,
)
from lib.db import MockDB
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import generate_capture_session_id
from lib.work_file_lib import create_work_files


# 抓包 addon 壳：mitmproxy 生命周期钩子 + 停止信号门控 + 消费者装配与收尾编排
class RequestRecorder:
  def __init__(
      self,
      work_dir: str = '.',
      ready_event: Optional[EventType] = None,
      stop_event: Optional[EventType] = None,
      session_id: str = '',
      event_queue: Optional[Queue] = None,
      capture_rules: Optional[List[CaptureRule]] = None,
  ):
    # 工作目录
    self.work_dir: str = work_dir
    # SQLite 数据库路径
    self.db_path: str = f'{work_dir}{DB_DATA_PATH}'
    # MockDB 实例（录制订阅开时 init 懒建；watch-only 会话零 DB 接触）
    self.mock_db: Optional[MockDB] = None
    # 抓包服务 master 实例
    self.mitmproxy_master: Optional[DumpMaster] = None
    # 就绪信号 Event（跨进程，running 钩子触发后通知父进程服务已启动完毕）
    self.ready_event: Optional[EventType] = ready_event
    # 停止信号 Event（跨进程，由外部轮询任务负责触发 master.shutdown）
    self.stop_event: Optional[EventType] = stop_event
    # 抓包结束标记
    self.mitmproxy_stop_signal: bool = False
    # 抓包包含的 path（正则字符串或正则字符串列表）
    self.include_path: IncludePath = ''
    # 静态资源包含的 path（正则字符串列表）
    self.static_include_path: List[str] = []
    # 边抓边存开关（mitmproxy_config.json incremental_save，默认关 = 旧语义 done() 一次入库）
    self.incremental_save: bool = False
    # 攒批入库阈值（mitmproxy_config.json flush_batch_size，仅开关开时生效，缺失/非法回落默认值）
    self.flush_batch_size: int = DEFAULT_FLUSH_BATCH_SIZE
    # 抓包会话 id（父进程铸造传入；缺省在 init 自铸兜底）
    self.session_id: str = session_id
    # 录制/触发两个订阅开关（默认 record 开 watch 关 = 现状零变化）
    self.capture_record: bool = True
    self.capture_watch: bool = False
    # watch 订阅的事件出进程 queue（未开 watch 时可为 None）
    self.event_queue: Optional[Queue] = event_queue
    # watch 规则快照（父进程自 capture.db 读出经 share_dict 下传；缺省 = 空规则集）
    self.capture_rules: List[CaptureRule] = capture_rules or []
    # flow 事件派发器（init 装配消费者）
    self.dispatcher: Optional[FlowDispatcher] = None

    # -------------------
    # 初始化
    # -------------------
    self.init()

  def init(self) -> None:
    # 检查工作目录文件完整性
    create_work_files(self.work_dir)
    # 加载抓包配置
    self.load_mitmproxy_config()
    # session_id 缺省自铸兜底（测试/直跑路径无父进程注入）
    if not self.session_id:
      self.session_id = generate_capture_session_id()
    CATCH_LOGGER.info('抓包会话开始：session_id={}（增量入库：{}，阈值 {}）'.format(
      self.session_id, '开' if self.incremental_save else '关', self.flush_batch_size))
    # 装配消费者：record/watch 两开关正交组合（注册序即派发/收尾序：先 API 后静态再触发）
    consumers: List[CaptureConsumer] = []
    if self.capture_record:
      # 录制库懒建：watch-only 会话不触 mock.db（E2：触发管线零存储接触）
      self.mock_db = MockDB(self.db_path)
      consumers += [
        ApiRecordConsumer(
          mock_db=self.mock_db,
          include_path=self.include_path,
          incremental_save=self.incremental_save,
          flush_batch_size=self.flush_batch_size,
          session_id=self.session_id,
        ),
        StaticAssetConsumer(
          mock_db=self.mock_db,
          static_include_path=self.static_include_path,
          incremental_save=self.incremental_save,
          flush_batch_size=self.flush_batch_size,
          session_id=self.session_id,
        ),
      ]
    if self.capture_watch:
      consumers.append(RuleMatchConsumer(
        rules=self.capture_rules,
        event_queue=self.event_queue,
        session_id=self.session_id,
      ))
    if not consumers:
      CATCH_LOGGER.warning('capture_record/capture_watch 全关，抓包会话无任何消费者，仅代理透传')
    self.dispatcher = FlowDispatcher(consumers)

  # mitmproxy 代理服务完全启动后触发，通知父进程服务已就绪
  def running(self) -> None:
    if self.ready_event is not None:
      self.ready_event.set()

  # 加载抓包配置
  def load_mitmproxy_config(self) -> None:
    # 抓包配置文件路径
    mitmproxy_config_path: str = os.path.abspath(r'{}{}'.format(self.work_dir, MITMPROXY_CONFIG_PATH))
    with open(mitmproxy_config_path, 'r', encoding='utf-8') as fl:
      mitmproxy_config: MitmproxyConfig = json.loads(fl.read())
      self.include_path = mitmproxy_config.get('include_path', '')
      self.static_include_path = mitmproxy_config.get('static_include_path', [])
      # 边抓边存开关：严格 bool 校验，缺失/非法值回落 False + warn（1/'true' 等不蒙混）
      raw_incremental = mitmproxy_config.get('incremental_save')
      if isinstance(raw_incremental, bool):
        self.incremental_save = raw_incremental
      elif raw_incremental is not None:
        CATCH_LOGGER.warning('incremental_save 配置非法（{}），回落默认值 False'.format(raw_incremental))
      # 攒批阈值校验：仅开态读取；仅接受正整数（bool 是 int 子类须排除），非法值回落默认
      if self.incremental_save:
        raw_batch_size = mitmproxy_config.get('flush_batch_size')
        if isinstance(raw_batch_size, int) and not isinstance(raw_batch_size, bool) and raw_batch_size > 0:
          self.flush_batch_size = raw_batch_size
        elif raw_batch_size is not None:
          CATCH_LOGGER.warning(
            'flush_batch_size 配置非法（{}），回落默认值 {}'.format(raw_batch_size, DEFAULT_FLUSH_BATCH_SIZE))
      # 录制订阅开关：严格 bool 校验，缺失/非法值回落 True（= 现状录制语义）
      raw_capture_record = mitmproxy_config.get('capture_record')
      if isinstance(raw_capture_record, bool):
        self.capture_record = raw_capture_record
      elif raw_capture_record is not None:
        CATCH_LOGGER.warning('capture_record 配置非法（{}），回落默认值 True'.format(raw_capture_record))
      # 触发订阅开关：严格 bool 校验，缺失/非法值回落 False（默认不建管线）
      raw_capture_watch = mitmproxy_config.get('capture_watch')
      if isinstance(raw_capture_watch, bool):
        self.capture_watch = raw_capture_watch
      elif raw_capture_watch is not None:
        CATCH_LOGGER.warning('capture_watch 配置非法（{}），回落默认值 False'.format(raw_capture_watch))

  # 接口请求
  def request(self, flow: http.HTTPFlow) -> None:
    # 读取全局停止信号，收到信号后不再保存任何数据
    if self.__check_stop_signal():
      return
    self.dispatcher.dispatch(CapturePhase.REQUEST, flow)

  # 接口返回
  def response(self, flow: http.HTTPFlow) -> None:
    # 读取全局停止信号，收到信号后不再保存任何数据
    if self.__check_stop_signal():
      return
    self.dispatcher.dispatch(CapturePhase.RESPONSE, flow)

  # 抓包结束
  def done(self) -> None:
    CATCH_LOGGER.info('mitmproxy done!')

    # 全部消费者收尾入库（注册序：先 API 后静态再触发；RuleMatchConsumer 补发残余 suppressed）
    self.dispatcher.flush_all()

    # watch 管线收尾信号：reader 见到 None 哨兵后排空退出（queue 未建时跳过）
    if self.event_queue is not None:
      try:
        self.event_queue.put_nowait(None)
      except Exception:
        pass

    # 批量写入完成后关闭连接，触发 SQLite 自动 checkpoint 将 -wal 合并回主库
    # mitmproxy 进程为"用完即关"，运行期间不再访问 DB（watch-only 会话未建库跳过）
    if self.mock_db is not None:
      self.mock_db.close()

  # 检查停止信号，收到信号后不再保存任何数据（关闭职责由轮询任务负责）
  def __check_stop_signal(self) -> bool:
    if self.stop_event is not None and self.stop_event.is_set():
      self.mitmproxy_stop_signal = True
      return True
    return False
