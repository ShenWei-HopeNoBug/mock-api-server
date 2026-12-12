# -*- coding: utf-8 -*-
from typing import List

from mitmproxy import http

from app_types.mitmproxy_types import CaptureConsumer, CapturePhase
from lib.logger_lib import CATCH_LOGGER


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
