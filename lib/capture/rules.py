# -*- coding: utf-8 -*-
# watch 域规则与开关：匹配谓词 + capture_watch/agent_dispatch 配置读取（混装一文件，
# 开关读取与规则匹配同域且体量未达独立 config 文件门槛）
#
# 规则源为 capture.db（lib.db.CaptureDB 装配期读库快照，经 share_dict 下传子进程）；
# 本文件不再持有规则集，只保留谓词与开关读取。
import os
from typing import Dict, List

from app_types.mitmproxy_types import CaptureRule
from config.work_file import MITMPROXY_CONFIG_PATH
from lib.logger_lib import APP_LOGGER
from lib.utils_lib import ConfigFileManager, is_url_match


# 单条规则谓词：method → response_status → url_pattern 便宜先行，逐项 AND
def match_capture_rule(rule: CaptureRule, method: str, url: str, status_code: int) -> bool:
  trigger = rule.get('trigger') or {}
  # HTTP 方法（空列表 = 任意）
  methods = trigger.get('method') or []
  if methods and method not in methods:
    return False
  # 响应状态（缺省/空 = 任意；int[] 命中其一）
  status_cond = trigger.get('response_status')
  if status_cond and not _match_status(status_cond, status_code):
    return False
  # url 正则（必填谓词；空 pattern = 不匹配）
  return is_url_match(url, trigger.get('url_pattern') or '')


# 响应状态条件匹配：int[] 命中其一（非 list 形态永不命中——'Nxx'/标量 int/str 均已下线）
def _match_status(cond: List[int], status_code: int) -> bool:
  return isinstance(cond, list) and status_code in cond


# 读取抓包配置中 capture_watch 触发订阅开关（缺失/非法回落 False，is_managed_browser_enabled 同款先例）
def is_capture_watch_enabled(work_dir: str) -> bool:
  value = _read_mitmproxy_switch(work_dir, 'capture_watch')
  if value is None:
    return False
  return value


# 读取抓包配置中 agent_dispatch.enabled 投递总闸（dict 域；非 dict/缺失回落 False：
# 投递是付费副作用，安全向默认）
def is_agent_dispatch_enabled(work_dir: str) -> bool:
  value = _read_mitmproxy_value(work_dir, 'agent_dispatch')
  if value is None:
    return False
  if isinstance(value, dict):
    return value.get('enabled') is True
  APP_LOGGER.warning('agent_dispatch 配置非法（{}），回落默认值 False'.format(value))
  return False


# 读取 agent_dispatch 环境域（devin_path 等机器级键）：devin_* 系执行体共用的
# 全局配置点；非 dict/非法值逐项 warn 回落默认
def get_agent_dispatch_env(work_dir: str) -> Dict[str, str]:
  value = _read_mitmproxy_value(work_dir, 'agent_dispatch')
  if value is not None and not isinstance(value, dict):
    APP_LOGGER.warning('agent_dispatch 配置非法（{}），环境键回落默认'.format(value))
    value = None
  domain = value or {}
  devin_path = domain.get('devin_path', '')
  if not isinstance(devin_path, str):
    APP_LOGGER.warning('agent_dispatch.devin_path 非法（{}），回落自动探测'.format(devin_path))
    devin_path = ''
  return {'devin_path': devin_path}


# mitmproxy_config.json 原值读取（无类型判断）；开关/域各自再校验
def _read_mitmproxy_value(work_dir: str, key: str):
  config_path = os.path.abspath(r'{}{}'.format(work_dir, MITMPROXY_CONFIG_PATH))
  return ConfigFileManager(path=config_path).get(key=key)


# 严格 bool 开关读取：True/False 原样返回，缺失返回 None，非法值 warn 后返回 None
def _read_mitmproxy_switch(work_dir: str, key: str):
  value = _read_mitmproxy_value(work_dir, key)
  if isinstance(value, bool):
    return value
  if value is not None:
    APP_LOGGER.warning('{} 配置非法（{}），回落默认值 False'.format(key, value))
  return None
