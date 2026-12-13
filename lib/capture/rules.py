# -*- coding: utf-8 -*-
# watch 域规则与开关：内置规则集 + 匹配谓词 + capture_watch 配置读取（混装一文件，
# is_capture_watch_enabled 语义上是开关读取非规则逻辑，体量未达独立 config 文件门槛）
import os
from typing import List, Union

from app_types.mitmproxy_types import CaptureRule
from config.work_file import MITMPROXY_CONFIG_PATH
from lib.logger_lib import APP_LOGGER
from lib.utils_lib import ConfigFileManager, is_url_match

# 内置 watch 触发规则集
#
# v1 规则源写死为代码常量：改规则 = 改代码重启应用。
# 外置 capture_rules.json 为后续迭代——届时本文件即 load_capture_rules 落点，
# 规则结构 / 谓词 / 事件载荷契约均不变，仅来源替换。
BUILTIN_WATCH_RULES: List[CaptureRule] = [
  {
    'id': 'builtin.demo.api',
    'name': '演示规则',
    'enabled': True,
    'trigger': {
      'source': 'capture',
      'method': ['POST'],
      'url_pattern': r'www.dreamshopai.com/dreammirror-admin/user/v1/login',
      'response_status': 200,
    },
    'event': {
      'type': 'demo.hit',
      'description': '链路验证占位规则：命中即产事件，验证触发管线',
    },
    'dispatch': {'cooldown_seconds': 10, 'sinks': ['devin_inbox']},
  },
]


# 单条规则谓词：method → response_status → url_pattern 便宜先行，逐项 AND
def match_capture_rule(rule: CaptureRule, method: str, url: str, status_code: int) -> bool:
  trigger = rule.get('trigger') or {}
  # HTTP 方法（空列表 = 任意）
  methods = trigger.get('method') or []
  if methods and method not in methods:
    return False
  # 响应状态（缺省/None = 任意；int/数组精确；'2xx' 前缀通配）
  status_cond = trigger.get('response_status')
  if status_cond is not None and not _match_status(status_cond, status_code):
    return False
  # url 正则（必填谓词；空 pattern = 不匹配）
  return is_url_match(url, trigger.get('url_pattern') or '')


# 响应状态条件匹配：int/int[] 精确；'2xx' 形态前缀通配；数字字符串兼容
def _match_status(cond: Union[int, List[int], str], status_code: int) -> bool:
  if isinstance(cond, bool):
    return False
  if isinstance(cond, int):
    return status_code == cond
  if isinstance(cond, list):
    return status_code in cond
  if isinstance(cond, str):
    c = cond.strip().lower()
    if len(c) == 3 and c.endswith('xx') and c[0].isdigit():
      return status_code // 100 == int(c[0])
    try:
      return status_code == int(c)
    except ValueError:
      return False
  return False


# 读取抓包配置中 capture_watch 触发订阅开关（缺失/非法回落 False，is_managed_browser_enabled 同款先例）
def is_capture_watch_enabled(work_dir: str) -> bool:
  config_path = os.path.abspath(r'{}{}'.format(work_dir, MITMPROXY_CONFIG_PATH))
  value = ConfigFileManager(path=config_path).get(key='capture_watch')
  if isinstance(value, bool):
    return value
  if value is not None:
    APP_LOGGER.warning('capture_watch 配置非法（{}），回落默认值 False'.format(value))
  return False
