# -*- coding: utf-8 -*-
# agent 投递配置：sink 集硬编码常量 + dispatcher 装配入口
#
# v1 sink 源写死为代码常量：改投递目标 = 改代码重启应用（BUILTIN_WATCH_RULES 同款）。
# 外置 agent_sinks.json 为后续迭代——届时本文件即配置加载落点，
# sink 结构 / dispatcher 装配契约均不变，仅来源替换。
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

# agent 投递总闸：改代码重启即全局停投（True = 允许装配）
AGENT_DISPATCH_ENABLED: bool = True

# 内置 agent sink 集：规则 dispatch.sinks 按名引用投递目标
#
# devin_cli：spawn `devin -r <session_id> -p <msg>` 往本地会话注入。
# 目标会话须 Desktop 亲生（CLI 自建的 Desktop 视图打不开）。
BUILTIN_AGENT_SINKS: Dict[str, DevinCliSinkConfig] = {
  'devin_inbox': {
    'type': 'devin_cli',
    'session_id': 'keen-innocent',
    'workdir': r'B:\project\pycharm\test',
    'devin_path': r'B:\Windsurf\resources\app\extensions\windsurf\devin\bin\devin.exe',
    'retry_seconds': DEFAULT_RETRY_SECONDS,
    'queue_cap': DEFAULT_QUEUE_CAP,
  },
}


# 装配 watch 事件 agent 投递器：总闸关 / 无规则引用 / 无可用 sink → None（基建不进场）
def create_agent_dispatcher(rules: List[CaptureRule]) -> Optional[AgentDispatcher]:
  if not AGENT_DISPATCH_ENABLED:
    return None
  rule_sink_map = _build_rule_sink_map(rules)
  if not rule_sink_map:
    return None
  # 只实例化被规则引用的 sink：未被引用的定义不消耗 worker 线程
  referenced = {name for names in rule_sink_map.values() for name in names}
  sinks: Dict[str, DevinCliSink] = {}
  for name in sorted(referenced):
    config = BUILTIN_AGENT_SINKS.get(name)
    if config is None:
      APP_LOGGER.warning('规则引用了未定义的 agent sink（{}），相关事件不投递'.format(name))
      continue
    sink = _build_sink(name, config)
    if sink is not None:
      sinks[name] = sink
  if not sinks:
    return None
  dispatcher = AgentDispatcher(sinks=sinks, rule_sink_map=rule_sink_map)
  dispatcher.start()
  APP_LOGGER.info('agent 投递装配完成：sinks=[{}]'.format('、'.join(sorted(sinks))))
  return dispatcher


# 提取 rule_id → sink 名名单：仅含启用规则的 sinks 非空名单（非法项过滤）
def _build_rule_sink_map(rules: List[CaptureRule]) -> Dict[str, List[str]]:
  mapping: Dict[str, List[str]] = {}
  for rule in rules:
    if not rule.get('enabled', True):
      continue
    rule_id = rule.get('id', '')
    raw = (rule.get('dispatch') or {}).get('sinks')
    if not rule_id or not isinstance(raw, list):
      continue
    names = [n for n in raw if isinstance(n, str) and n]
    if names:
      mapping[rule_id] = names
  return mapping


# 校验并实例化单个 sink：必填缺失/类型不支持 → warn + None；可选键非法回落默认
def _build_sink(name: str, config: DevinCliSinkConfig) -> Optional[DevinCliSink]:
  if config.get('type') != 'devin_cli':
    APP_LOGGER.warning('agent sink {} 类型不支持（{}），跳过'.format(name, config.get('type')))
    return None
  session_id = config.get('session_id') or ''
  workdir = config.get('workdir') or ''
  if not session_id:
    APP_LOGGER.warning('agent sink {} 缺 session_id，跳过'.format(name))
    return None
  if not os.path.isdir(workdir):
    APP_LOGGER.warning('agent sink {} workdir 不存在（{}），跳过'.format(name, workdir))
    return None
  retry_seconds = config.get('retry_seconds', DEFAULT_RETRY_SECONDS)
  if isinstance(retry_seconds, bool) or not isinstance(retry_seconds, (int, float)) or retry_seconds <= 0:
    APP_LOGGER.warning(
      'agent sink {} retry_seconds 非法（{}），回落默认 {}s'.format(
        name, retry_seconds, DEFAULT_RETRY_SECONDS))
    retry_seconds = DEFAULT_RETRY_SECONDS
  queue_cap = config.get('queue_cap', DEFAULT_QUEUE_CAP)
  if isinstance(queue_cap, bool) or not isinstance(queue_cap, int) or queue_cap <= 0:
    APP_LOGGER.warning(
      'agent sink {} queue_cap 非法（{}），回落默认 {}'.format(name, queue_cap, DEFAULT_QUEUE_CAP))
    queue_cap = DEFAULT_QUEUE_CAP
  return DevinCliSink(
    name=name,
    session_id=session_id,
    workdir=workdir,
    devin_path=config.get('devin_path') or '',
    retry_seconds=float(retry_seconds),
    queue_cap=queue_cap,
  )
