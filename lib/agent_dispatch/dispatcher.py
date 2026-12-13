# -*- coding: utf-8 -*-
# watch 事件 → sink 路由分发器：按规则 dispatch.sinks 名单把事件载荷投到具名 sink
from typing import Dict, List, Set

from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch.devin_cli import DevinCliSink
from lib.logger_lib import APP_LOGGER


class AgentDispatcher:
  """按规则 sinks 名单路由事件载荷到具名 sink；渲染/spawn/重试归 sink 自治"""

  def __init__(self, sinks: Dict[str, DevinCliSink], rule_sink_map: Dict[str, List[str]]) -> None:
    # 具名 sink 执行体集
    self._sinks = sinks
    # rule_id → sink 名名单（装配期提取，仅含有 sinks 的启用规则）
    self._rule_sink_map = rule_sink_map
    # 未装配/不可用 sink 的告警节流集（每名只 warn 一次）
    self._unusable_warned: Set[str] = set()

  # 启动全部 sink worker
  def start(self) -> None:
    for sink in self._sinks.values():
      sink.start()

  # 事件分发（reader 线程内调用）：按 payload.rule_id 查名单逐 sink 入队；失败不回流主链路
  def dispatch(self, payload: CaptureEventPayload) -> None:
    names = self._rule_sink_map.get(payload.get('rule_id', ''), [])
    for name in names:
      sink = self._sinks.get(name)
      if sink is None or not sink.available:
        if name not in self._unusable_warned:
          self._unusable_warned.add(name)
          reason = '未装配' if sink is None else '不可用'
          APP_LOGGER.warning(
            'agent sink {}（{}），规则 {} 事件跳过投递'.format(
              reason, name, payload.get('rule_id', '')))
        continue
      sink.put(payload)

  # 停止全部 sink worker（幂等）
  def stop(self) -> None:
    for sink in self._sinks.values():
      sink.stop()

  # 全部 sink 待投递总数（观测用，近似值）
  def pending_total(self) -> int:
    return sum(sink.pending_count() for sink in self._sinks.values())
