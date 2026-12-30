# -*- coding: utf-8 -*-
import lib.agent_dispatch.config as cfg
from app_types.mitmproxy_types import CaptureRule
from lib.agent_dispatch.config import (
  DEFAULT_ACP_RETRY_SECONDS,
  DEFAULT_PROMPT_TIMEOUT,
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
  base = {
    'type': 'devin_cli',
    'session_id': 'sess-x',
    'workdir': tmp_work_dir,
  }
  base.update(kw)
  return base


def _acp_config(tmp_work_dir, **kw):
  base = {
    'type': 'devin_acp',
    'session_id': '',
    'workdir': tmp_work_dir,
  }
  base.update(kw)
  return base


# 本测试文件即视为合法 devin 路径：装配传参即解析成功，不触真 devin
DEVIN_PATH = __file__


class TestResolveDevinPath:
  def test_configured_path(self):
    assert cfg.resolve_devin_path(__file__) == (__file__, 'configured')

  def test_configured_missing_falls_back_to_path(self, monkeypatch):
    monkeypatch.setattr(cfg.shutil, 'which', lambda name: 'P:\\devin.exe')
    assert cfg.resolve_devin_path('Z:\\gone\\devin.exe') == ('P:\\devin.exe', 'path_env')

  def test_candidate_fallback(self, monkeypatch):
    monkeypatch.setattr(cfg.shutil, 'which', lambda name: None)
    monkeypatch.setattr(cfg, '_devin_candidates', lambda: [__file__])
    assert cfg.resolve_devin_path('') == (__file__, 'candidate')

  def test_all_fail_returns_none(self, monkeypatch):
    monkeypatch.setattr(cfg.shutil, 'which', lambda name: None)
    monkeypatch.setattr(cfg, '_devin_candidates', lambda: [])
    assert cfg.resolve_devin_path('') == (None, None)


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
    assert create_agent_dispatcher(
      [_rule(sinks=['inbox'])], sinks, enabled=True, devin_path=DEVIN_PATH) is None

  def test_devin_probe_failure_skips_devin_sinks(self, tmp_work_dir, monkeypatch):
    # 探测全灭 → devin 系 sink 全体不建 → 无可用 sink → None
    monkeypatch.setattr(cfg.shutil, 'which', lambda name: None)
    monkeypatch.setattr(cfg, '_devin_candidates', lambda: [])
    sinks = {'inbox': _sink_config(tmp_work_dir)}
    assert create_agent_dispatcher(
      [_rule(sinks=['inbox'])], sinks, enabled=True,
      devin_path='Z:\\gone\\devin.exe') is None

  def test_builds_only_referenced_sinks(self, tmp_work_dir):
    sinks = {
      'inbox': _sink_config(tmp_work_dir),
      'lonely': _sink_config(tmp_work_dir),
    }
    dispatcher = create_agent_dispatcher(
      [_rule(sinks=['inbox'])], sinks, enabled=True, devin_path=DEVIN_PATH)
    try:
      assert dispatcher is not None
      # 未被规则引用的 lonely 不实例化（不占 worker 线程）
      assert set(dispatcher._sinks.keys()) == {'inbox'}
      # 全局路径解析后注入 sink 的 spawn 可执行位
      assert dispatcher._sinks['inbox']._devin_path == DEVIN_PATH
    finally:
      if dispatcher is not None:
        dispatcher.stop()


class TestBuildSinkValidation:
  def test_bad_type_and_missing_fields(self, tmp_work_dir):
    assert cfg._build_sink('x', {'type': 'webhook'}, DEVIN_PATH) is None
    assert cfg._build_sink('x', {'type': 'devin_cli', 'workdir': tmp_work_dir}, DEVIN_PATH) is None
    assert cfg._build_sink(
      'x', {'type': 'devin_cli', 'session_id': 's', 'workdir': 'Z:\\nonexistent\\'},
      DEVIN_PATH) is None

  def test_devin_path_none_skips(self, tmp_work_dir):
    # 探测失败注入 None：devin 系 sink 不建（warn 装配层已打，此处静默）
    assert cfg._build_sink('x', _sink_config(tmp_work_dir), None) is None

  def test_optional_fields_fall_back(self, tmp_work_dir):
    sink = cfg._build_sink(
      'x', _sink_config(tmp_work_dir, retry_seconds='bad', queue_cap=-1), DEVIN_PATH)
    assert sink is not None
    assert sink.retry_seconds == DEFAULT_RETRY_SECONDS
    assert sink.queue.maxsize == DEFAULT_QUEUE_CAP


class TestBuildAcpSink:
  def test_acp_builds_with_empty_session_id(self, tmp_work_dir):
    # devin_acp session_id 可空（首事件自建）：与 devin_cli 必填的差异面
    sink = cfg._build_sink('x', _acp_config(tmp_work_dir), DEVIN_PATH)
    assert sink is not None
    assert sink.session_id == ''
    # acp 类型默认值面：retry 60 / prompt_timeout 300（与 cli 120/无此键 区分）
    assert sink.retry_seconds == DEFAULT_ACP_RETRY_SECONDS
    assert sink._prompt_timeout == DEFAULT_PROMPT_TIMEOUT

  def test_acp_missing_workdir_skips(self, tmp_work_dir):
    assert cfg._build_sink('x', _acp_config(tmp_work_dir, workdir=''), DEVIN_PATH) is None
    assert cfg._build_sink(
      'x', _acp_config(tmp_work_dir, workdir='Z:\\nonexistent\\'), DEVIN_PATH) is None

  def test_acp_devin_path_none_skips(self, tmp_work_dir):
    assert cfg._build_sink('x', _acp_config(tmp_work_dir), None) is None

  def test_acp_illegal_session_id_falls_back_empty(self, tmp_work_dir):
    sink = cfg._build_sink('x', _acp_config(tmp_work_dir, session_id=7), DEVIN_PATH)
    assert sink is not None and sink.session_id == ''

  def test_acp_optional_fields_fall_back(self, tmp_work_dir):
    sink = cfg._build_sink(
      'x', _acp_config(tmp_work_dir, retry_seconds=0, prompt_timeout='x', queue_cap=-3),
      DEVIN_PATH)
    assert sink.retry_seconds == DEFAULT_ACP_RETRY_SECONDS
    assert sink._prompt_timeout == DEFAULT_PROMPT_TIMEOUT
    assert sink.queue.maxsize == DEFAULT_QUEUE_CAP


class TestAcpDispatcherWiring:
  def test_on_session_created_hook_injected(self, tmp_work_dir):
    seen = []
    dispatcher = create_agent_dispatcher(
      [_rule(sinks=['a'])], {'a': _acp_config(tmp_work_dir)},
      enabled=True, devin_path=DEVIN_PATH,
      on_session_created=lambda code, sid: seen.append((code, sid)))
    try:
      assert dispatcher is not None
      sink = dispatcher._sinks['a']
      sink._on_session_created('a', 'sid-9')
      assert seen == [('a', 'sid-9')]
    finally:
      if dispatcher is not None:
        dispatcher.stop()

  def test_mixed_cli_and_acp_sinks_build(self, tmp_work_dir):
    sinks = {'cli': _sink_config(tmp_work_dir), 'acp': _acp_config(tmp_work_dir)}
    dispatcher = create_agent_dispatcher(
      [_rule(sinks=['cli', 'acp'])], sinks, enabled=True, devin_path=DEVIN_PATH)
    try:
      assert dispatcher is not None
      assert set(dispatcher._sinks.keys()) == {'cli', 'acp'}
    finally:
      if dispatcher is not None:
        dispatcher.stop()
