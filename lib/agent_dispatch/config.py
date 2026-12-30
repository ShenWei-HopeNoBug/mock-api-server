# -*- coding: utf-8 -*-
# agent 投递装配：规则引用解析 + sink 实例化 + 总闸门控 + devin 环境解析
#
# 数据源为 capture.db（CaptureDB.list_rules/list_sinks 装配期快照，调用方注入）；
# 本文件不触存储，只做装配。总闸 agent_dispatch 由调用方读取传入。
import os
import shutil
from typing import Any, Callable, Dict, List, Optional, Tuple

from app_types.agent_dispatch_types import AgentSinkConfig
from app_types.mitmproxy_types import CaptureRule
from lib.agent_dispatch.base_sink import BaseAgentSink
from lib.agent_dispatch.devin_acp import DevinAcpSink
from lib.agent_dispatch.devin_cli import DevinCliSink
from lib.agent_dispatch.dispatcher import AgentDispatcher
from lib.logger_lib import APP_LOGGER

# session_locked 退避重试间隔缺省值（秒）：实测 Desktop 锁静默期 ~10min，120s 覆盖且省 spawn
DEFAULT_RETRY_SECONDS = 120.0
# devin_acp 锁占退避缺省（秒）：ACP 锁窗窄（进程死 ≤10s 释 / Desktop 驻留 ~10min），节拍更积极
DEFAULT_ACP_RETRY_SECONDS = 60.0
# devin_acp 单回合超时缺省（秒）：超时走 session/cancel 优雅取消（替代 spawn 600s 硬杀）
DEFAULT_PROMPT_TIMEOUT = 300.0
# 驻留队列上限缺省值（条）
DEFAULT_QUEUE_CAP = 50
# devin 系执行体类型：共用同一 devin.exe 二进制（devin -r / devin acp 两子命令）
DEVIN_SINK_TYPES = ('devin_cli', 'devin_acp')

# devin_acp 自建会话回写钩签名：(sink_code, session_id) → 任意（装配层注入 DAO 写）
OnSessionCreated = Callable[[str, str], Any]


# devin.exe 自动探测候选：devin_path 空 / PATH 未装时的兜底（Windsurf 捆绑位）
def _devin_candidates() -> List[str]:
  suffix = os.path.join(
    'Windsurf', 'resources', 'app', 'extensions', 'windsurf', 'devin', 'bin', 'devin.exe')
  roots = [
    os.environ.get('ProgramFiles', ''),
    os.environ.get('ProgramFiles(x86)', ''),
    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs'),
  ]
  return [os.path.join(root, suffix) for root in roots if root]


# 解析 devin 可执行文件：显式配置 → PATH → 常见安装位；
# 返回 (路径, 来源 'configured'|'path_env'|'candidate')，全灭 (None, None)；code 仅作日志标签。
# 模块级导出供 sink 装配与 UI probe_devin 探测共用同链。
def resolve_devin_path(configured: str, code: str = '') -> Tuple[Optional[str], Optional[str]]:
  if configured:
    if os.path.isfile(configured):
      return configured, 'configured'
    APP_LOGGER.warning(
      'agent sink {} devin_path 指向文件不存在（{}），回落自动探测'.format(code, configured))
  found = shutil.which('devin') or shutil.which('devin.exe')
  if found:
    return found, 'path_env'
  for candidate in _devin_candidates():
    if os.path.isfile(candidate):
      return candidate, 'candidate'
  APP_LOGGER.warning('agent sink {} 未探测到 devin 可执行文件，投递不可用'.format(code))
  return None, None


# 装配 watch 事件 agent 投递器：总闸关 / 无规则引用 / 无可用 sink → None（基建不进场）
# devin_path 为全局环境键（mitmproxy_config.json agent_dispatch.devin_path），
# 装配入口一次解析注入全部 devin 系 sink；探测失败 = devin-* 全体跳过。
# on_session_created：devin_acp 自建会话 id 回写钩（装配层注入 DAO 单列写）。
def create_agent_dispatcher(
    rules: List[CaptureRule],
    sinks: Dict[str, AgentSinkConfig],
    enabled: bool,
    devin_path: str = '',
    on_session_created: Optional[OnSessionCreated] = None,
) -> Optional[AgentDispatcher]:
  if not enabled:
    return None
  rule_sink_map = _build_rule_sink_map(rules)
  if not rule_sink_map:
    return None
  # 只实例化被规则引用的 sink：未被引用的定义不消耗 worker 线程
  referenced = {code for codes in rule_sink_map.values() for code in codes}
  # devin 系执行体共用同一二进制：被引用 sink 含 devin-* 才解析一次（warn 也一次）
  needs_devin = any(
    (sinks.get(c) or {}).get('type') in DEVIN_SINK_TYPES for c in referenced)
  devin_resolved = resolve_devin_path(devin_path)[0] if needs_devin else None
  built: Dict[str, BaseAgentSink] = {}
  for code in sorted(referenced):
    config = sinks.get(code)
    if config is None:
      APP_LOGGER.warning('规则引用了未定义的 agent sink（{}），相关事件不投递'.format(code))
      continue
    if not config.get('enabled', True):
      continue  # 停用的 sink 按用户意图静默跳过（非异常）
    sink = _build_sink(code, config, devin_resolved, on_session_created)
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
# devin_path 为装配层已解析路径；None = 探测失败（warn 装配层已打，此处静默跳过）
def _build_sink(
    code: str,
    config: AgentSinkConfig,
    devin_path: Optional[str],
    on_session_created: Optional[OnSessionCreated] = None,
) -> Optional[BaseAgentSink]:
  sink_type = config.get('type')
  if sink_type == 'devin_cli':
    return _build_devin_cli(code, config, devin_path)
  if sink_type == 'devin_acp':
    return _build_devin_acp(code, config, devin_path, on_session_created)
  APP_LOGGER.warning('agent sink {} 类型不支持（{}），跳过'.format(code, sink_type))
  return None


# devin_cli sink 装配：session_id 必填（借用户会话），spawn cwd = workdir
def _build_devin_cli(
    code: str,
    config: AgentSinkConfig,
    devin_path: Optional[str],
) -> Optional[DevinCliSink]:
  if devin_path is None:
    return None
  session_id = config.get('session_id') or ''
  workdir = config.get('workdir') or ''
  if not session_id:
    APP_LOGGER.warning('agent sink {} 缺 session_id，跳过'.format(code))
    return None
  if not os.path.isdir(workdir):
    APP_LOGGER.warning('agent sink {} workdir 不存在（{}），跳过'.format(code, workdir))
    return None
  return DevinCliSink(
    code=code,
    session_id=session_id,
    workdir=workdir,
    devin_path=devin_path,
    retry_seconds=_opt_positive(config, 'retry_seconds', DEFAULT_RETRY_SECONDS, code),
    queue_cap=int(_opt_positive(config, 'queue_cap', DEFAULT_QUEUE_CAP, code)),
  )


# devin_acp sink 装配：session_id 可空（空 = 首事件自建专用会话并回写）；workdir 必填
def _build_devin_acp(
    code: str,
    config: AgentSinkConfig,
    devin_path: Optional[str],
    on_session_created: Optional[OnSessionCreated],
) -> Optional[DevinAcpSink]:
  if devin_path is None:
    return None
  session_id = config.get('session_id')
  if not isinstance(session_id, str):
    if session_id is not None:
      APP_LOGGER.warning('agent sink {} session_id 非法（{}），按空处理'.format(code, session_id))
    session_id = ''
  workdir = config.get('workdir') or ''
  if not os.path.isdir(workdir):
    APP_LOGGER.warning('agent sink {} workdir 不存在（{}），跳过'.format(code, workdir))
    return None
  return DevinAcpSink(
    code=code,
    session_id=session_id,
    workdir=workdir,
    devin_path=devin_path,
    retry_seconds=_opt_positive(config, 'retry_seconds', DEFAULT_ACP_RETRY_SECONDS, code),
    queue_cap=int(_opt_positive(config, 'queue_cap', DEFAULT_QUEUE_CAP, code)),
    prompt_timeout=_opt_positive(config, 'prompt_timeout', DEFAULT_PROMPT_TIMEOUT, code),
    on_session_created=on_session_created,
  )


# sink 共享标量校验：正数回落类型默认（非法 warn 不拒建）
def _opt_positive(
    config: AgentSinkConfig,
    key: str,
    default: float,
    code: str,
) -> float:
  value = config.get(key, default)
  if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
    APP_LOGGER.warning(
      'agent sink {} {} 非法（{}），回落默认 {}'.format(code, key, value, default))
    return default
  return value
