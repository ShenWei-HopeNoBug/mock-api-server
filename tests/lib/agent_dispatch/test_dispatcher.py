# -*- coding: utf-8 -*-
from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch import AgentDispatcher, DevinCliSink


def _payload(rule_code='test.rule', **kw) -> CaptureEventPayload:
  base: CaptureEventPayload = {
    'event_type': 'test.hit',
    'rule_code': rule_code,
    'rule_name': '测试规则',
    'description': '测试事件',
    'session_id': 'sess-1',
    'method': 'POST',
    'url': 'https://api.example.com/u',
    'status_code': 200,
    'dedupe_key': 'abc123',
    'params_trunc': '{}',
    'resp_md5': 'md5',
    'resp_size': 1,
    'resp_excerpt': '',
    'suppressed_count': 0,
    'hit_at': '2024-01-01 00:00:00.000',
  }
  base.update(kw)
  return base


def _sink(code='s1') -> DevinCliSink:
  # 不 start：dispatch 只入队不起线程；devin_path 用本文件保证 available
  return DevinCliSink(code=code, session_id='s', workdir='.', devin_path=__file__)


class TestAgentDispatcher:
  def test_routes_payload_to_named_sink(self):
    sink = _sink()
    dispatcher = AgentDispatcher(sinks={'inbox': sink}, rule_sink_map={'test.rule': ['inbox']})
    dispatcher.dispatch(_payload())
    assert sink.queue.qsize() == 1
    assert dispatcher.pending_total() == 1

  def test_rule_without_sinks_silently_skips(self):
    sink = _sink()
    dispatcher = AgentDispatcher(sinks={'inbox': sink}, rule_sink_map={'test.rule': ['inbox']})
    dispatcher.dispatch(_payload(rule_code='other.rule'))
    assert sink.queue.qsize() == 0

  def test_unknown_sink_warn_once(self):
    dispatcher = AgentDispatcher(sinks={}, rule_sink_map={'test.rule': ['ghost']})
    dispatcher.dispatch(_payload())
    dispatcher.dispatch(_payload())
    # 同一未知 sink code 只记一次告警节流
    assert dispatcher._unusable_warned == {'ghost'}

  def test_unavailable_sink_skips_and_warns(self, monkeypatch):
    monkeypatch.setattr('lib.agent_dispatch.devin_cli._devin_candidates', lambda: [])
    monkeypatch.setattr('lib.agent_dispatch.devin_cli.shutil.which', lambda name: None)
    sink = DevinCliSink(code='bad', session_id='s', workdir='.', devin_path='Z:\\none\\devin.exe')
    dispatcher = AgentDispatcher(sinks={'inbox': sink}, rule_sink_map={'test.rule': ['inbox']})
    dispatcher.dispatch(_payload())
    assert sink.queue.qsize() == 0
    assert 'inbox' in dispatcher._unusable_warned

  def test_fan_out_to_multiple_sinks(self):
    s1, s2 = _sink('s1'), _sink('s2')
    dispatcher = AgentDispatcher(
      sinks={'a': s1, 'b': s2}, rule_sink_map={'test.rule': ['a', 'b']})
    dispatcher.dispatch(_payload())
    assert s1.queue.qsize() == 1
    assert s2.queue.qsize() == 1
