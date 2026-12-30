# -*- coding: utf-8 -*-
# agent sink 基类：待发队列 + worker 线程 + 投递结果分流（骨架对子类执行体通用）
#
# 模板契约：
# - 子类实现 _deliver：成功返回详情串（日志尾缀，可 None）；
#   目标会话被占抛 LockedError（队首驻留 + retry_seconds 节奏重试，无硬超时）；
#   其余失败抛 DeliveryError（连续 MAX_ERROR_RETRIES 次丢弃待发）；
# - _describe_target 给成功日志目标标签；_teardown 给 stop() 收尾钩（默认空）。
import queue
import threading
from typing import List, Optional

from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch.prompt import render_digest, render_prompt
from lib.logger_lib import APP_LOGGER

# 非 locked 失败重试上限（成功/locked 复位计数）
MAX_ERROR_RETRIES = 3


# 目标会话被占（devin_cli session_locked 文案 / acp -32015 语义统一）：驻留退避
class LockedError(Exception):
  pass


# 非锁投递失败：error strike 计数，超限丢弃待发
class DeliveryError(Exception):
  pass


class BaseAgentSink:
  """单 sink 待发队列 + worker 线程：攒批渲染 → _deliver → 按异常分流"""

  def __init__(self, code: str, retry_seconds: float, queue_cap: int) -> None:
    # 稳定标识（agent_sink.code）：日志标签兼身份
    self.code = code
    self.retry_seconds = retry_seconds
    # 驻留队列（存原始 payload，发送时才渲染）
    self.queue: queue.Queue = queue.Queue(maxsize=max(1, queue_cap))
    # 队列溢出/重试耗尽丢弃计数（节流告警用）
    self.dropped_count: int = 0
    self._stopping = threading.Event()
    self._thread: Optional[threading.Thread] = None

  # 启动 worker 线程（幂等）
  def start(self) -> None:
    if self._thread is not None:
      return
    self._thread = threading.Thread(
      target=self._run, daemon=True, name='agent-sink-{}'.format(self.code))
    self._thread.start()

  # 事件入队：满则丢最旧腾位（驻留旧事件时效最差），告警节流同款
  def put(self, payload: CaptureEventPayload) -> None:
    try:
      self.queue.put_nowait(payload)
      return
    except queue.Full:
      pass
    try:
      self.queue.get_nowait()
    except queue.Empty:
      pass
    try:
      self.queue.put_nowait(payload)
    except queue.Full:
      pass
    self.dropped_count += 1
    # 节流告警：首次及每满百次丢弃打一次，防刷日志
    if self.dropped_count == 1 or self.dropped_count % 100 == 0:
      APP_LOGGER.warning('agent sink {} 队列溢出丢最旧事件（累计 {}）'.format(self.code, self.dropped_count))

  # 停 worker（幂等）：置位后短 join 即返；在途投递与残余待发随线程消亡丢弃
  def stop(self) -> None:
    self._stopping.set()
    thread = self._thread
    self._thread = None
    if thread is not None:
      thread.join(timeout=3)
    leftover = self.queue.qsize()
    if leftover:
      APP_LOGGER.info('agent sink {} 停止，丢弃待发 {} 条'.format(self.code, leftover))
    self._teardown()

  # 当前待发数（队列内；worker 手上的批不计，观测近似够用）
  def pending_count(self) -> int:
    return self.queue.qsize()

  # worker 主循环：取队首 → 攒批渲染 → _deliver → 按异常分流
  def _run(self) -> None:
    pending: List[CaptureEventPayload] = []
    error_retries = 0
    locked = False
    while not self._stopping.is_set():
      if not pending:
        try:
          pending.append(self.queue.get(timeout=0.5))
        except queue.Empty:
          continue
      # 发送前并入驻留期新到事件：下一次投递聚合发送
      pending.extend(self._drain_queue())
      message = render_digest(pending) if len(pending) > 1 else render_prompt(pending[0])
      try:
        detail = self._deliver(message)
      except LockedError:
        # 目标会话被占：队首驻留无硬超时（实测静默期 ~10min），退避后重试
        if not locked:
          locked = True
          APP_LOGGER.info(
            'agent sink {} 目标会话被占用（session_locked），驻留每 {}s 重试'.format(
              self.code, self.retry_seconds))
        self._stopping.wait(self.retry_seconds)
        continue
      except DeliveryError as e:
        error_retries += 1
        if error_retries >= MAX_ERROR_RETRIES:
          self.dropped_count += len(pending)
          APP_LOGGER.warning(
            'agent sink {} 投递连续失败 {} 次，丢弃待发 {} 条（{}）'.format(
              self.code, error_retries, len(pending), e))
          pending.clear()
          error_retries = 0
          continue
        APP_LOGGER.warning(
          'agent sink {} 投递失败（{}），第 {}/{} 次重试'.format(
            self.code, e, error_retries, MAX_ERROR_RETRIES))
        self._stopping.wait(min(30.0, self.retry_seconds))
        continue
      APP_LOGGER.info(
        'agent sink {} → {} 投递成功（{} 条）{}'.format(
          self.code, self._describe_target(), len(pending),
          '：{}'.format(detail) if detail else ''))
      pending.clear()
      error_retries = 0
      locked = False

  # 排空当前队列快照（有界：get_nowait 到空即止）
  def _drain_queue(self) -> List[CaptureEventPayload]:
    items: List[CaptureEventPayload] = []
    while True:
      try:
        items.append(self.queue.get_nowait())
      except queue.Empty:
        return items

  # -------------------
  # 子类契约
  # -------------------

  # 投递原语：成功返回详情串（日志尾缀，可 None）；锁占抛 LockedError；其余抛 DeliveryError
  def _deliver(self, message: str) -> Optional[str]:
    raise NotImplementedError

  # 成功日志的目标标签（投递去向标识）
  def _describe_target(self) -> str:
    return ''

  # stop() 收尾钩：释放执行体资源（默认空实现）
  def _teardown(self) -> None:
    pass
