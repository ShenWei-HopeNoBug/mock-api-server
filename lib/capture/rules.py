# -*- coding: utf-8 -*-
# watch 域规则与开关：匹配谓词 + capture_watch/agent_dispatch 配置读取（混装一文件，
# 开关读取与规则匹配同域且体量未达独立 config 文件门槛）
#
# 规则源为 capture.db（lib.db.CaptureDB 装配期读库快照，经 share_dict 下传子进程）；
# 本文件不再持有规则集，只保留谓词与开关读取。
import os
from typing import List, Union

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
  # 响应状态（缺省/None = 任意；int/int[] 精确）
  status_cond = trigger.get('response_status')
  if status_cond is not None and not _match_status(status_cond, status_code):
    return False
  # url 正则（必填谓词；空 pattern = 不匹配）
  return is_url_match(url, trigger.get('url_pattern') or '')


# 响应状态条件匹配：int 精确 / int[] 命中其一（'Nxx' 字符串形态已随库存 JSON int 数组下线）
def _match_status(cond: Union[int, List[int]], status_code: int) -> bool:
  if isinstance(cond, bool):
    return False
  if isinstance(cond, int):
    return status_code == cond
  if isinstance(cond, list):
    return status_code in cond
  return False


# 读取抓包配置中 capture_watch 触发订阅开关（缺失/非法回落 False，is_managed_browser_enabled 同款先例）
def is_capture_watch_enabled(work_dir: str) -> bool:
  value = _read_mitmproxy_switch(work_dir, 'capture_watch')
  if value is None:
    return False
  return value


# 读取抓包配置中 agent_dispatch 投递总闸（缺失/非法回落 False：投递是付费副作用，安全向默认）
def is_agent_dispatch_enabled(work_dir: str) -> bool:
  value = _read_mitmproxy_switch(work_dir, 'agent_dispatch')
  if value is None:
    return False
  return value


# 严格 bool 开关读取：True/False 原样返回，缺失返回 None，非法值 warn 后返回 None
def _read_mitmproxy_switch(work_dir: str, key: str):
  config_path = os.path.abspath(r'{}{}'.format(work_dir, MITMPROXY_CONFIG_PATH))
  value = ConfigFileManager(path=config_path).get(key=key)
  if isinstance(value, bool):
    return value
  if value is not None:
    APP_LOGGER.warning('{} 配置非法（{}），回落默认值 False'.format(key, value))
  return None
