# -*- coding: utf-8 -*-
import lib.agent_dispatch.config as cfg
from app_types.mitmproxy_types import CaptureRule
from lib.agent_dispatch.config import (
  DEFAULT_QUEUE_CAP,
  DEFAULT_RETRY_SECONDS,
  _build_rule_sink_map,
  create_agent_dispatcher,
)


def _rule(sinks=None, rule_code='test.rule', enabled=True) -> CaptureRule:
  dispatch = {'cooldown_seconds': 0}
  if sinks is not None:
    dispatch['sinks'] = sinks
  return {
    'code': rule_code,
    'name': '测试规则',
    'enabled': enabled,
    'trigger': {'source': 'capture', 'url_pattern': r'api\.example\.com'},
    'event': {'type': 'test.hit', 'description': '测试事件'},
    'dispatch': dispatch,
  }


def _sink_config(tmp_work_dir, **kw):
  # devin_path 用本测试文件保证 available，不触真 devin
  base = {
    'type': 'devin_cli',
    'session_id': 'sess-x',
    'workdir': tmp_work_dir,
    'devin_path': __file__,
  }
  base.update(kw)
  return base


class TestBuildRuleSinkMap:
  def test_extracts_enabled_rules_sinks(self):
    mapping = _build_rule_sink_map([_rule(sinks=['inbox'])])
    assert mapping == {'test.rule': ['inbox']}

  def test_skips_disabled_and_empty(self):
    rules = [
      _rule(sinks=['inbox'], enabled=False),
      _rule(sinks=[], rule_code='r2'),
      _rule(rule_code='r3'),
      _rule(sinks='not-a-list', rule_code='r4'),
    ]
    assert _build_rule_sink_map(rules) == {}

  def test_filters_invalid_code_entries(self):
    mapping = _build_rule_sink_map([_rule(sinks=['inbox', '', 7])])
    assert mapping == {'test.rule': ['inbox']}


class TestCreateAgentDispatcher:
  def test_disabled_gate_returns_none(self):
    assert create_agent_dispatcher([_rule(sinks=['inbox'])], {}, enabled=False) is None

  def test_no_referenced_sinks_returns_none(self):
    assert create_agent_dispatcher([_rule()], {}, enabled=True) is None

  def test_undefined_sink_code_returns_none(self):
    assert create_agent_dispatcher([_rule(sinks=['ghost'])], {}, enabled=True) is None

  def test_disabled_sink_skipped(self, tmp_work_dir):
    sinks = {'inbox': _sink_config(tmp_work_dir, enabled=False)}
    assert create_agent_dispatcher([_rule(sinks=['inbox'])], sinks, enabled=True) is None

  def test_builds_only_referenced_sinks(self, tmp_work_dir):
    sinks = {
      'inbox': _sink_config(tmp_work_dir),
      'lonely': _sink_config(tmp_work_dir),
    }
    dispatcher = create_agent_dispatcher([_rule(sinks=['inbox'])], sinks, enabled=True)
    try:
      assert dispatcher is not None
      # 未被规则引用的 lonely 不实例化（不占 worker 线程）
      assert set(dispatcher._sinks.keys()) == {'inbox'}
    finally:
      if dispatcher is not None:
        dispatcher.stop()


class TestBuildSinkValidation:
  def test_bad_type_and_missing_fields(self, tmp_work_dir):
    assert cfg._build_sink('x', {'type': 'webhook'}) is None
    assert cfg._build_sink('x', {'type': 'devin_cli', 'workdir': tmp_work_dir}) is None
    assert cfg._build_sink(
      'x', {'type': 'devin_cli', 'session_id': 's', 'workdir': 'Z:\\nonexistent\\'}) is None

  def test_optional_fields_fall_back(self, tmp_work_dir):
    sink = cfg._build_sink('x', _sink_config(tmp_work_dir, retry_seconds='bad', queue_cap=-1))
    assert sink is not None
    assert sink.retry_seconds == DEFAULT_RETRY_SECONDS
    assert sink.queue.maxsize == DEFAULT_QUEUE_CAP
