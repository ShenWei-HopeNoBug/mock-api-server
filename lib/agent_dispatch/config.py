# -*- coding: utf-8 -*-
# agent 投递装配：规则引用解析 + sink 实例化 + 总闸门控
#
# 数据源为 capture.db（CaptureDB.list_rules/list_sinks 装配期快照，调用方注入）；
# 本文件不触存储，只做装配。总闸 agent_dispatch 由调用方读取传入。
import os
from typing import Dict, List, Optional

from app_types.agent_dispatch_types import DevinCliSinkConfig
from app_types.mitmproxy_types import CaptureRule
from lib.agent_dispatch.devin_cli import DevinCliSink
from lib.agent_dispatch.dispatcher import AgentDispatcher
from lib.logger_lib import APP_LOGGER

# session_locked 退避重试间隔缺省值（秒）：实测 Desktop 锁静默期 ~15min，120s 覆盖且省 spawn
DEFAULT_RETRY_SECONDS = 120.0
# 驻留队列上限缺省值（条）
DEFAULT_QUEUE_CAP = 50


# 装配 watch 事件 agent 投递器：总闸关 / 无规则引用 / 无可用 sink → None（基建不进场）
def create_agent_dispatcher(
    rules: List[CaptureRule],
    sinks: Dict[str, DevinCliSinkConfig],
    enabled: bool,
) -> Optional[AgentDispatcher]:
  if not enabled:
    return None
  rule_sink_map = _build_rule_sink_map(rules)
  if not rule_sink_map:
    return None
  # 只实例化被规则引用的 sink：未被引用的定义不消耗 worker 线程
  referenced = {code for codes in rule_sink_map.values() for code in codes}
  built: Dict[str, DevinCliSink] = {}
  for code in sorted(referenced):
    config = sinks.get(code)
    if config is None:
      APP_LOGGER.warning('规则引用了未定义的 agent sink（{}），相关事件不投递'.format(code))
      continue
    if not config.get('enabled', True):
      continue  # 停用的 sink 按用户意图静默跳过（非异常）
    sink = _build_sink(code, config)
    if sink is not None:
      built[code] = sink
  if not built:
    return None
  dispatcher = AgentDispatcher(sinks=built, rule_sink_map=rule_sink_map)
  dispatcher.start()
  APP_LOGGER.info('agent 投递装配完成：sinks=[{}]'.format('、'.join(sorted(built))))
  return dispatcher


# 提取 rule_code → sink code 名单：仅含启用规则的 sinks 非空名单（非法项过滤）
def _build_rule_sink_map(rules: List[CaptureRule]) -> Dict[str, List[str]]:
  mapping: Dict[str, List[str]] = {}
  for rule in rules:
    if not rule.get('enabled', True):
      continue
    rule_code = rule.get('code', '')
    raw = (rule.get('dispatch') or {}).get('sinks')
    if not rule_code or not isinstance(raw, list):
      continue
    codes = [c for c in raw if isinstance(c, str) and c]
    if codes:
      mapping[rule_code] = codes
  return mapping


# 校验并实例化单个 sink：必填缺失/类型不支持 → warn + None；可选键非法回落默认
def _build_sink(code: str, config: DevinCliSinkConfig) -> Optional[DevinCliSink]:
  if config.get('type') != 'devin_cli':
    APP_LOGGER.warning('agent sink {} 类型不支持（{}），跳过'.format(code, config.get('type')))
    return None
  session_id = config.get('session_id') or ''
  workdir = config.get('workdir') or ''
  if not session_id:
    APP_LOGGER.warning('agent sink {} 缺 session_id，跳过'.format(code))
    return None
  if not os.path.isdir(workdir):
    APP_LOGGER.warning('agent sink {} workdir 不存在（{}），跳过'.format(code, workdir))
    return None
  retry_seconds = config.get('retry_seconds', DEFAULT_RETRY_SECONDS)
  if isinstance(retry_seconds, bool) or not isinstance(retry_seconds, (int, float)) or retry_seconds <= 0:
    APP_LOGGER.warning(
      'agent sink {} retry_seconds 非法（{}），回落默认 {}s'.format(
        code, retry_seconds, DEFAULT_RETRY_SECONDS))
    retry_seconds = DEFAULT_RETRY_SECONDS
  queue_cap = config.get('queue_cap', DEFAULT_QUEUE_CAP)
  if isinstance(queue_cap, bool) or not isinstance(queue_cap, int) or queue_cap <= 0:
    APP_LOGGER.warning(
      'agent sink {} queue_cap 非法（{}），回落默认 {}'.format(code, queue_cap, DEFAULT_QUEUE_CAP))
    queue_cap = DEFAULT_QUEUE_CAP
  return DevinCliSink(
    code=code,
    session_id=session_id,
    workdir=workdir,
    devin_path=config.get('devin_path') or '',
    retry_seconds=float(retry_seconds),
    queue_cap=queue_cap,
  )
