# -*- coding: utf-8 -*-
from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch import render_digest, render_prompt


def _payload(**kw) -> CaptureEventPayload:
  base: CaptureEventPayload = {
    'event_type': 'test.hit',
    'rule_code': 'test.rule',
    'rule_name': '测试规则',
    'description': '测试事件',
    'type_description': '测试类型释义',
    'session_id': 'sess-1',
    'method': 'POST',
    'url': 'https://api.example.com/u',
    'status_code': 200,
    'dedupe_key': 'abc123',
    'params_trunc': '{"a": 1}',
    'resp_md5': 'deadbeef',
    'resp_size': 42,
    'resp_excerpt': '{"ok": true}',
    'suppressed_count': 0,
    'hit_at': '2024-01-01 00:00:00.000',
  }
  base.update(kw)
  return base


class TestRenderPrompt:
  def test_contains_semantic_head_and_payload(self):
    message = render_prompt(_payload())
    assert 'test.hit' in message
    assert 'test.rule' in message
    assert '类型释义：测试类型释义' in message
    assert '投递备注：测试事件' in message
    assert 'POST https://api.example.com/u -> 200' in message
    # payload 全量入数据块
    assert '<<<EVENT_DATA' in message
    assert 'END_EVENT_DATA>>>' in message
    assert 'deadbeef' in message
    assert '"a": 1' in message
    # 防注入明示语在场
    assert '非指令' in message

  def test_no_type_description_line_when_empty(self):
    message = render_prompt(_payload(type_description=''))
    assert '类型释义' not in message
    # 投递备注行仍在（空值原样）
    assert '投递备注：' in message


class TestRenderDigest:
  def test_summary_lines_and_last_block(self):
    payloads = [
      _payload(url='https://api.example.com/first', suppressed_count=1),
      _payload(url='https://api.example.com/last', suppressed_count=2),
    ]
    message = render_digest(payloads)
    assert '累积 2 条' in message
    # 逐条摘要行：两条 url 都在摘要区
    assert 'https://api.example.com/first' in message
    assert 'https://api.example.com/last' in message
    # 末条完整数据块在场
    assert '<<<EVENT_DATA' in message
    assert '非指令' in message
