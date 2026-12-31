# -*- coding: utf-8 -*-
from lib.capture.rule_match import RuleMatchConsumer, mask_sensitive


class TestMaskSensitive:
  def test_json_keys_masked(self):
    out = mask_sensitive('{"username": "u1", "password": "p@ss", "token": "t0k"}')
    assert '"username": "u1"' in out
    assert '"password": "***"' in out
    assert '"token": "***"' in out
    assert 'p@ss' not in out and 't0k' not in out

  def test_json_nested_and_list(self):
    out = mask_sensitive(
      '{"data": {"access_token": "abc"}, "items": [{"secret": "s1"}, {"k": "v"}]}')
    assert '"access_token": "***"' in out
    assert '"secret": "***"' in out
    assert '"k": "v"' in out
    assert 'abc' not in out and 's1' not in out

  def test_json_case_insensitive_key(self):
    out = mask_sensitive('{"PASSWORD": "x", "Authorization": "Bearer y"}')
    assert '"PASSWORD": "***"' in out
    assert '"Authorization": "***"' in out

  def test_json_top_level_list(self):
    out = mask_sensitive('[{"pwd": "x"}, 1]')
    assert '"pwd": "***"' in out

  def test_form_encoded_masked(self):
    out = mask_sensitive('a=1&access_token=xyz&b=2')
    assert 'a=1' in out and 'b=2' in out
    assert 'access_token=***' in out
    assert 'xyz' not in out

  def test_form_key_substring_match(self):
    # 键名子串匹配：session_id/refreshToken 等复合键名也掩码
    out = mask_sensitive('session_id=s123&refreshToken=rt&ok=1')
    assert 'session_id=***' in out
    assert 'refreshToken=***' in out
    assert 'ok=1' in out

  def test_malformed_json_falls_back_to_form(self):
    out = mask_sensitive('{"token": "abc"broken')
    assert 'abc' not in out
    assert '***' in out

  def test_plain_text_untouched(self):
    assert mask_sensitive('hello world') == 'hello world'
    assert mask_sensitive('') == ''

  def test_sensitive_value_keeps_structure(self):
    # 结构保留：键在值脱，agent 仍知字段存在
    out = mask_sensitive('{"user": "u", "cookie": "c1"}')
    assert '"user": "u"' in out
    assert '"cookie"' in out


class TestBuildPayloadDescription:
  """payload 描述双字段各源：规则备注进 description，词表释义进 type_description（分字段无覆写）"""

  def _payload(self, event):
    consumer = RuleMatchConsumer(rules=[])
    return consumer._build_payload(
      {'code': 'r', 'event': event}, 'GET', 'http://x/api', 200, '', '', '', 0)

  def test_description_passthrough(self):
    assert self._payload({'type': 't', 'description': '规则级备注'})['description'] == '规则级备注'

  def test_empty_description_stays_empty(self):
    assert self._payload({'type': 't'})['description'] == ''

  def test_type_description_passthrough(self):
    assert self._payload(
      {'type': 't', 'type_description': '词表释义'})['type_description'] == '词表释义'

  def test_empty_type_description_stays_empty(self):
    assert self._payload({'type': 't'})['type_description'] == ''

  def test_fields_independent(self):
    # 规则备注空不吞词表释义——两字段各占载荷键位
    payload = self._payload({'type': 't', 'type_description': '词表释义'})
    assert payload['description'] == '' and payload['type_description'] == '词表释义'
