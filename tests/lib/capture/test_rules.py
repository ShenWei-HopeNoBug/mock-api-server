# -*- coding: utf-8 -*-
from app_types.mitmproxy_types import CaptureRule
from config.work_file import MITMPROXY_CONFIG_PATH
from lib.capture import (
  get_agent_dispatch_env,
  is_agent_dispatch_enabled,
  is_capture_watch_enabled,
  match_capture_rule,
)
from lib.utils_lib import JsonFormat


def _rule(trigger: dict) -> CaptureRule:
  """构造单条测试规则：trigger 按需覆盖，其余字段齐备"""
  return {
    'code': 'test.rule',
    'name': '测试规则',
    'enabled': True,
    'trigger': {'source': 'capture', 'url_pattern': r'api\.example\.com', **trigger},
    'event': {'type': 'test.hit', 'description': '测试事件'},
    'dispatch': {'cooldown_seconds': 0},
  }


def _write_mitmproxy_config(work_dir: str, data: dict) -> None:
  path = f'{work_dir}{MITMPROXY_CONFIG_PATH}'
  with open(path, 'w', encoding='utf-8') as fl:
    fl.write(JsonFormat.dumps(data))


class TestMatchCaptureRule:
  def test_method_empty_allows_any(self):
    rule = _rule({'method': []})
    assert match_capture_rule(rule, 'POST', 'https://api.example.com/u', 200)

  def test_method_match_and_miss(self):
    rule = _rule({'method': ['POST', 'PUT']})
    assert match_capture_rule(rule, 'POST', 'https://api.example.com/u', 200)
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 200)

  def test_status_single_element_list(self):
    rule = _rule({'response_status': [200]})
    assert match_capture_rule(rule, 'GET', 'https://api.example.com/u', 200)
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 201)

  def test_status_list(self):
    rule = _rule({'response_status': [200, 204]})
    assert match_capture_rule(rule, 'GET', 'https://api.example.com/u', 204)
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 500)

  def test_status_str_form_dropped(self):
    # 'Nxx' 通配/数字字符串形态已随库存 JSON int 数组下线：str 输入永不命中
    rule = _rule({'response_status': '2xx'})
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 204)
    rule = _rule({'response_status': '404'})
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 404)

  def test_status_scalar_form_dropped(self):
    # 标量 int 形态已下线：非 list 条件永不命中
    rule = _rule({'response_status': 200})
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 200)

  def test_status_default_allows_any(self):
    # 缺省/空 response_status = 任意响应
    rule = _rule({})
    assert match_capture_rule(rule, 'GET', 'https://api.example.com/u', 500)
    rule = _rule({'response_status': []})
    assert match_capture_rule(rule, 'GET', 'https://api.example.com/u', 500)

  def test_url_pattern_required(self):
    # url_pattern 必填谓词：空 = 不匹配
    rule = _rule({'url_pattern': ''})
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 200)

  def test_all_conditions_and(self):
    rule = _rule({'method': ['POST'], 'response_status': [200]})
    assert match_capture_rule(rule, 'POST', 'https://api.example.com/u', 200)
    assert not match_capture_rule(rule, 'GET', 'https://api.example.com/u', 200)
    assert not match_capture_rule(rule, 'POST', 'https://api.example.com/u', 500)
    assert not match_capture_rule(rule, 'POST', 'https://other.example.com/u', 200)


class TestIsCaptureWatchEnabled:
  def test_missing_falls_back_false(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {})
    assert is_capture_watch_enabled(tmp_work_dir) is False

  def test_true_and_false(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {'capture_watch': True})
    assert is_capture_watch_enabled(tmp_work_dir) is True
    _write_mitmproxy_config(tmp_work_dir, {'capture_watch': False})
    assert is_capture_watch_enabled(tmp_work_dir) is False

  def test_invalid_falls_back_false(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {'capture_watch': 'yes'})
    assert is_capture_watch_enabled(tmp_work_dir) is False


class TestIsAgentDispatchEnabled:
  def test_missing_falls_back_false(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {})
    assert is_agent_dispatch_enabled(tmp_work_dir) is False

  def test_enabled_dict(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': {'enabled': True}})
    assert is_agent_dispatch_enabled(tmp_work_dir) is True
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': {'enabled': False}})
    assert is_agent_dispatch_enabled(tmp_work_dir) is False

  def test_non_dict_falls_back_false(self, tmp_work_dir):
    # 严格读：非 dict 域（含旧 bool 形态）一律回落 False
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': True})
    assert is_agent_dispatch_enabled(tmp_work_dir) is False
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': 'yes'})
    assert is_agent_dispatch_enabled(tmp_work_dir) is False


class TestGetAgentDispatchEnv:
  def test_reads_devin_path(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {
      'agent_dispatch': {'enabled': True, 'devin_path': r'B:\bin\devin.exe'}})
    assert get_agent_dispatch_env(tmp_work_dir) == {'devin_path': r'B:\bin\devin.exe'}

  def test_missing_or_empty_falls_back(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {})
    assert get_agent_dispatch_env(tmp_work_dir) == {'devin_path': ''}
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': {'enabled': True}})
    assert get_agent_dispatch_env(tmp_work_dir) == {'devin_path': ''}

  def test_non_str_or_non_dict_falls_back(self, tmp_work_dir):
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': {'devin_path': 7}})
    assert get_agent_dispatch_env(tmp_work_dir) == {'devin_path': ''}
    _write_mitmproxy_config(tmp_work_dir, {'agent_dispatch': 'yes'})
    assert get_agent_dispatch_env(tmp_work_dir) == {'devin_path': ''}
