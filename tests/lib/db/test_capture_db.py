# -*- coding: utf-8 -*-
import pytest

from app_types.agent_dispatch_types import DevinAcpSinkConfig, DevinCliSinkConfig
from app_types.mitmproxy_types import CaptureRule
from config.enum.BIZ_CODE import (
  BIZ_CONSTRAINT_VIOLATION,
  BIZ_DATA_NOT_FOUND,
  BIZ_PARAM_INVALID,
  BIZ_SUCCESS,
)
from lib.db.capture_db import (
  validate_agent_sink,
  validate_capture_rule,
  validate_event_type,
)


def _etype(code='order.paid', **kw):
  base = {'code': code, 'name': '订单支付', 'description': '支付完成事件', 'enabled': True}
  base.update(kw)
  return base


def _sink(**kw) -> DevinCliSinkConfig:
  base: DevinCliSinkConfig = {
    'type': 'devin_cli', 'enabled': True, 'session_id': 'sess-1', 'workdir': r'B:\work',
    'retry_seconds': 120, 'queue_cap': 50,
  }
  base.update(kw)
  return base


def _acp_sink(**kw) -> DevinAcpSinkConfig:
  base: DevinAcpSinkConfig = {
    'type': 'devin_acp', 'enabled': True, 'session_id': '', 'workdir': r'B:\work',
    'retry_seconds': 60, 'queue_cap': 50, 'prompt_timeout': 300,
  }
  base.update(kw)
  return base


def _rule(rule_code='rule.demo', **kw) -> CaptureRule:
  base: CaptureRule = {
    'code': rule_code, 'name': '演示规则', 'enabled': True,
    'trigger': {'source': 'capture', 'method': ['POST'], 'url_pattern': r'api/order/pay', 'response_status': [200]},
    'event': {'type': 'order.paid', 'description': '命中即通知'},
    'dispatch': {'cooldown_seconds': 10, 'sinks': []},
  }
  base.update(kw)
  return base


def _ready(capture_db):
  """建库就绪态：注册类型 + 一个 sink"""
  capture_db.upsert_event_type(_etype())
  capture_db.upsert_sink('devin_inbox', _sink())


# -------------------
# 库基建
# -------------------

def test_fresh_db_schema_version(capture_db):
  assert capture_db._conn.execute('PRAGMA user_version').fetchone()[0] == 1


def test_foreign_keys_enabled(capture_db):
  assert capture_db._conn.execute('PRAGMA foreign_keys').fetchone()[0] == 1


# -------------------
# 事件类型词表
# -------------------

def test_event_type_upsert_and_get(capture_db):
  assert capture_db.upsert_event_type(_etype())['status_code'] == BIZ_SUCCESS
  t = capture_db.get_event_type('order.paid')
  assert t['name'] == '订单支付' and t['enabled'] is True


def test_event_type_upsert_update(capture_db):
  capture_db.upsert_event_type(_etype())
  capture_db.upsert_event_type(_etype(name='改名', enabled=False))
  t = capture_db.get_event_type('order.paid')
  assert t['name'] == '改名' and t['enabled'] is False


def test_event_type_list_enabled_only(capture_db):
  capture_db.upsert_event_type(_etype('a.on'))
  capture_db.upsert_event_type(_etype('b.off', enabled=False))
  assert {t['code'] for t in capture_db.list_event_types()} == {'a.on', 'b.off'}
  assert {t['code'] for t in capture_db.list_event_types(enabled_only=True)} == {'a.on'}


def test_event_type_bad_code_rejected(capture_db):
  assert capture_db.upsert_event_type(_etype(code='1bad'))['status_code'] == BIZ_PARAM_INVALID
  assert capture_db.upsert_event_type(_etype(code=''))['status_code'] == BIZ_PARAM_INVALID


def test_event_type_bad_enabled_rejected(capture_db):
  assert capture_db.upsert_event_type(_etype(enabled='yes'))['status_code'] == BIZ_PARAM_INVALID


def test_event_type_upsert_enabled_absent_defaults_disabled(capture_db):
  # 缺省语义：INSERT 不带 enabled → 默认停用
  rec = _etype()
  del rec['enabled']
  capture_db.upsert_event_type(rec)
  assert capture_db.get_event_type('order.paid')['enabled'] is False


def test_event_type_upsert_enabled_absent_preserves_on_update(capture_db):
  # 缺省语义：UPDATE 不带 enabled → 保留原值（旧 get(...,True) 会静默重启用停用词表）
  capture_db.upsert_event_type(_etype(enabled=False))
  rec = _etype(name='改名')
  del rec['enabled']
  capture_db.upsert_event_type(rec)
  t = capture_db.get_event_type('order.paid')
  assert t['name'] == '改名' and t['enabled'] is False


def test_event_type_upsert_enabled_explicit(capture_db):
  capture_db.upsert_event_type(_etype(enabled=False))
  assert capture_db.get_event_type('order.paid')['enabled'] is False
  capture_db.upsert_event_type(_etype(enabled=True))
  assert capture_db.get_event_type('order.paid')['enabled'] is True


def test_event_type_delete(capture_db):
  capture_db.upsert_event_type(_etype())
  assert capture_db.delete_event_type('order.paid')['status_code'] == BIZ_SUCCESS
  assert capture_db.get_event_type('order.paid') is None


def test_event_type_delete_not_found(capture_db):
  assert capture_db.delete_event_type('none')['status_code'] == BIZ_DATA_NOT_FOUND


def test_event_type_delete_restricted_by_rule(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule())
  r = capture_db.delete_event_type('order.paid')
  assert r['status_code'] == BIZ_CONSTRAINT_VIOLATION
  assert '引用' in r['status_msg']


def test_event_type_code_rename_cascades(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule())
  capture_db._conn.execute("UPDATE capture_event_type SET code='order.done' WHERE code='order.paid'")
  assert capture_db.get_rule('rule.demo')['event']['type'] == 'order.done'


# -------------------
# 规则
# -------------------

def test_rule_round_trip(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule())
  r = capture_db.get_rule('rule.demo')
  assert r['name'] == '演示规则' and r['enabled'] is True
  assert r['trigger'] == {
    'source': 'capture', 'url_pattern': r'api/order/pay',
    'method': ['POST'], 'response_status': [200]}
  assert r['event'] == {'type': 'order.paid', 'description': '命中即通知'}
  assert r['dispatch'] == {'cooldown_seconds': 10.0, 'sinks': []}


def test_rule_upsert_rejects_unregistered_type(capture_db):
  _ready(capture_db)
  capture_db.delete_event_type('order.paid')
  r = capture_db.upsert_rule(_rule())
  assert r['status_code'] == BIZ_DATA_NOT_FOUND
  assert '未注册' in r['status_msg']


def test_rule_upsert_rejects_missing_sink(capture_db):
  _ready(capture_db)
  r = capture_db.upsert_rule(_rule(dispatch={'sinks': ['ghost_sink']}))
  assert r['status_code'] == BIZ_DATA_NOT_FOUND
  assert 'ghost_sink' in r['status_msg']


def test_rule_binds_sinks_sorted(capture_db):
  _ready(capture_db)
  capture_db.upsert_sink('a_sink', _sink())
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox', 'a_sink']}))
  # 集合语义：读回按 code 排序
  assert capture_db.get_rule('rule.demo')['dispatch']['sinks'] == ['a_sink', 'devin_inbox']


def test_rule_rebind_replaces_sinks(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox']}))
  capture_db.upsert_rule(_rule(dispatch={'sinks': []}))
  assert capture_db.get_rule('rule.demo')['dispatch']['sinks'] == []


def test_rule_duplicate_sink_binding_rejected(capture_db):
  _ready(capture_db)
  r = capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox', 'devin_inbox']}))
  assert r['status_code'] == BIZ_CONSTRAINT_VIOLATION


def test_rule_list_enabled_only(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule('r.on'))
  capture_db.upsert_rule(_rule('r.off', enabled=False))
  assert {r['code'] for r in capture_db.list_rules()} == {'r.on', 'r.off'}
  assert {r['code'] for r in capture_db.list_rules(enabled_only=True)} == {'r.on'}


def test_rule_upsert_enabled_absent_defaults_disabled(capture_db):
  # 缺省语义：INSERT 不带 enabled → 默认停用
  _ready(capture_db)
  rule = _rule('r.new')
  del rule['enabled']
  capture_db.upsert_rule(rule)
  assert capture_db.get_rule('r.new')['enabled'] is False


def test_rule_upsert_enabled_absent_preserves_on_update(capture_db):
  # 缺省语义：UPDATE 不带 enabled → 保留原值（编辑表单不携带 enabled）
  _ready(capture_db)
  capture_db.upsert_rule(_rule('r.keep', enabled=True))
  rule = _rule('r.keep', name='改名')
  del rule['enabled']
  capture_db.upsert_rule(rule)
  r = capture_db.get_rule('r.keep')
  assert r['name'] == '改名' and r['enabled'] is True


def test_rule_upsert_enabled_explicit(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule('r.off', enabled=False))
  assert capture_db.get_rule('r.off')['enabled'] is False
  capture_db.upsert_rule(_rule('r.off', enabled=True))
  assert capture_db.get_rule('r.off')['enabled'] is True


def test_rule_empty_description_stays_empty(capture_db):
  # 单一来源：规则级备注空即空，不回落词表释义
  _ready(capture_db)
  capture_db.upsert_rule(_rule(event={'type': 'order.paid', 'description': ''}))
  assert capture_db.get_rule('rule.demo')['event']['description'] == ''


def test_rule_rows_carry_timestamps(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule())
  r = capture_db.get_rule('rule.demo')
  assert r['created_at'] and r['updated_at']


def test_rule_delete_cascades_bindings(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox']}))
  assert capture_db.delete_rule('rule.demo')['status_code'] == BIZ_SUCCESS
  assert capture_db._conn.execute(
    "SELECT COUNT(*) FROM rule_sink WHERE rule_code='rule.demo'").fetchone()[0] == 0


def test_rule_delete_not_found(capture_db):
  assert capture_db.delete_rule('ghost')['status_code'] == BIZ_DATA_NOT_FOUND


def test_rule_status_scalar_rejected(capture_db):
  # 标量 int 形态已下线：拒写（契约收窄 List[int]，空=任意）
  _ready(capture_db)
  r = capture_db.upsert_rule(_rule(trigger={'url_pattern': 'x', 'response_status': 200}))
  assert r['status_code'] == BIZ_PARAM_INVALID


def test_rule_status_list_round_trip(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule(trigger={'url_pattern': 'x', 'response_status': [200]}))
  assert capture_db.get_rule('rule.demo')['trigger']['response_status'] == [200]
  capture_db.upsert_rule(_rule(trigger={'url_pattern': 'x', 'response_status': [200, 404]}))
  assert capture_db.get_rule('rule.demo')['trigger']['response_status'] == [200, 404]


def test_rule_status_empty_list_is_any_and_rewrite_idempotent(capture_db):
  # 空数组 = 任意：合法写入；且整行回写幂等（列表页启停同款全量回传路径）
  _ready(capture_db)
  r = capture_db.upsert_rule(_rule(trigger={'url_pattern': 'x', 'response_status': []}))
  assert r['status_code'] == BIZ_SUCCESS
  row = capture_db.get_rule('rule.demo')
  assert row['trigger']['response_status'] == []
  assert capture_db.upsert_rule(row)['status_code'] == BIZ_SUCCESS


def test_rule_status_nxx_rejected(capture_db):
  _ready(capture_db)
  r = capture_db.upsert_rule(_rule(trigger={'url_pattern': 'x', 'response_status': '2xx'}))
  assert r['status_code'] == BIZ_PARAM_INVALID


def test_rule_optional_fields_default(capture_db):
  _ready(capture_db)
  minimal: CaptureRule = {'code': 'rule.min', 'trigger': {'url_pattern': 'x'}, 'event': {'type': 'order.paid'}}
  assert capture_db.upsert_rule(minimal)['status_code'] == BIZ_SUCCESS
  r = capture_db.get_rule('rule.min')
  assert r['trigger']['method'] == [] and r['trigger']['response_status'] == []
  assert r['dispatch']['cooldown_seconds'] == 0 and r['dispatch']['sinks'] == []


def test_rule_bad_json_column_warn_skip(capture_db, caplog):
  _ready(capture_db)
  capture_db.upsert_rule(_rule())
  capture_db._conn.execute(
    "UPDATE capture_rule SET trigger_method='{bad' WHERE code='rule.demo'")
  assert capture_db.get_rule('rule.demo')['trigger']['method'] == []


# -------------------
# 规则校验函数（写边界）
# -------------------

@pytest.mark.parametrize('kw', [
  {'code': ''}, {'code': '中文'}, {'enabled': 'yes'}, {'name': 1},
])
def test_validate_rule_top_fields(kw):
  assert validate_capture_rule(_rule(**kw)) is not None


@pytest.mark.parametrize('trigger', [
  {'url_pattern': ''},
  {'url_pattern': '([bad'},
  {'url_pattern': 'x', 'source': 'timer'},
  {'url_pattern': 'x', 'method': 'POST'},
  {'url_pattern': 'x', 'method': ['']},
  {'url_pattern': 'x', 'response_status': True},
  {'url_pattern': 'x', 'response_status': 99},
  {'url_pattern': 'x', 'response_status': 200},
  {'url_pattern': 'x', 'response_status': '200'},
])
def test_validate_rule_trigger(trigger):
  assert validate_capture_rule(_rule(trigger=trigger)) is not None


@pytest.mark.parametrize('dispatch', [
  {'cooldown_seconds': -1}, {'cooldown_seconds': True}, {'sinks': 'x'}, {'sinks': ['']},
])
def test_validate_rule_dispatch(dispatch):
  assert validate_capture_rule(_rule(dispatch=dispatch)) is not None


def test_validate_rule_missing_event_type():
  assert validate_capture_rule(_rule(event={'type': ''})) is not None


# -------------------
# sink
# -------------------

def test_sink_round_trip(capture_db):
  capture_db.upsert_sink('devin_inbox', _sink())
  s = capture_db.get_sink('devin_inbox')
  assert s['type'] == 'devin_cli' and s['session_id'] == 'sess-1'
  assert s['retry_seconds'] == 120 and s['queue_cap'] == 50 and s['enabled'] is True


def test_sink_list_keyed_by_code(capture_db):
  capture_db.upsert_sink('b', _sink())
  capture_db.upsert_sink('a', _sink(enabled=False))
  sinks = capture_db.list_sinks()
  assert list(sinks.keys()) == ['a', 'b']
  assert {k for k in capture_db.list_sinks(enabled_only=True)} == {'b'}


def test_sink_upsert_enabled_absent_defaults_disabled(capture_db):
  # 缺省语义：INSERT 不带 enabled → 默认停用
  s = _sink()
  del s['enabled']
  capture_db.upsert_sink('s.new', s)
  assert capture_db.get_sink('s.new')['enabled'] is False


def test_sink_upsert_enabled_absent_preserves_on_update(capture_db):
  # 缺省语义：UPDATE 不带 enabled → 保留原值（编辑表单不携带 enabled）
  capture_db.upsert_sink('s.keep', _sink(enabled=False))
  s = _sink(session_id='sess-2')
  del s['enabled']
  capture_db.upsert_sink('s.keep', s)
  r = capture_db.get_sink('s.keep')
  assert r['session_id'] == 'sess-2' and r['enabled'] is False


def test_sink_upsert_enabled_explicit(capture_db):
  capture_db.upsert_sink('s', _sink(enabled=False))
  assert capture_db.get_sink('s')['enabled'] is False
  capture_db.upsert_sink('s', _sink(enabled=True))
  assert capture_db.get_sink('s')['enabled'] is True


def test_sink_update_preserves_binding(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox']}))
  capture_db.upsert_sink('devin_inbox', _sink(session_id='sess-2'))
  assert capture_db.get_rule('rule.demo')['dispatch']['sinks'] == ['devin_inbox']
  assert capture_db.get_sink('devin_inbox')['session_id'] == 'sess-2'


def test_sink_delete_unbinds_rules(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox']}))
  assert capture_db.delete_sink('devin_inbox')['status_code'] == BIZ_SUCCESS
  assert capture_db.get_rule('rule.demo')['dispatch']['sinks'] == []
  # 类型参数行随删
  assert capture_db._conn.execute(
    "SELECT COUNT(*) FROM agent_sink_devin_cli WHERE code='devin_inbox'").fetchone()[0] == 0


def test_sink_rename_cascades(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox']}))
  assert capture_db.rename_sink('devin_inbox', 'new_inbox')['status_code'] == BIZ_SUCCESS
  assert capture_db.get_sink('devin_inbox') is None
  assert capture_db.get_sink('new_inbox')['session_id'] == 'sess-1'
  assert capture_db.get_rule('rule.demo')['dispatch']['sinks'] == ['new_inbox']


def test_sink_rename_to_existing_rejected(capture_db):
  _ready(capture_db)
  capture_db.upsert_sink('other', _sink())
  assert capture_db.rename_sink('devin_inbox', 'other')['status_code'] == BIZ_CONSTRAINT_VIOLATION


def test_sink_rename_not_found(capture_db):
  assert capture_db.rename_sink('ghost', 'new')['status_code'] == BIZ_DATA_NOT_FOUND


def test_sink_unknown_type_row_warn_skip(capture_db, caplog):
  # 直接 SQL 塞入未知类型行（前向兼容：读侧跳过而非炸）
  capture_db._conn.execute(
    "INSERT INTO agent_sink (code, type) VALUES ('wh', 'webhook')")
  assert 'wh' not in capture_db.list_sinks()


def test_sink_required_fields(capture_db):
  assert capture_db.upsert_sink('s', _sink(session_id=''))['status_code'] == BIZ_PARAM_INVALID
  assert capture_db.upsert_sink('s', _sink(workdir=''))['status_code'] == BIZ_PARAM_INVALID
  assert capture_db.upsert_sink('s', _sink(type='webhook'))['status_code'] == BIZ_PARAM_INVALID


@pytest.mark.parametrize('cfg', [
  {'retry_seconds': 0}, {'retry_seconds': 'x'}, {'queue_cap': -1}, {'queue_cap': True},
])
def test_validate_sink_numeric_fields(cfg):
  assert validate_agent_sink('s', _sink(**cfg)) is not None


def test_validate_sink_bad_code():
  assert validate_agent_sink('', _sink()) is not None
  assert validate_agent_sink('1x', _sink()) is not None


# -------------------
# devin_acp sink（类型参数子表分派）
# -------------------

def test_acp_sink_round_trip(capture_db):
  assert capture_db.upsert_sink('acp_inbox', _acp_sink())['status_code'] == BIZ_SUCCESS
  s = capture_db.get_sink('acp_inbox')
  assert s['type'] == 'devin_acp' and s['session_id'] == ''
  assert s['retry_seconds'] == 60 and s['queue_cap'] == 50 and s['prompt_timeout'] == 300


def test_acp_sink_in_list_and_page(capture_db):
  capture_db.upsert_sink('acp_inbox', _acp_sink())
  capture_db.upsert_sink('cli_inbox', _sink())
  sinks = capture_db.list_sinks()
  # 双 LEFT JOIN 互斥命中：两类型同表共存不串列
  assert sinks['acp_inbox'] == {
    'type': 'devin_acp', 'enabled': True, 'session_id': '', 'workdir': r'B:\work',
    'retry_seconds': 60, 'queue_cap': 50, 'prompt_timeout': 300,
  }
  assert 'prompt_timeout' not in sinks['cli_inbox']
  rows = {r['code']: r for r in capture_db.list_sinks_page({})}
  assert rows['acp_inbox']['prompt_timeout'] == 300
  assert rows['cli_inbox']['retry_seconds'] == 120


def test_acp_sink_update_overwrites_type_params(capture_db):
  capture_db.upsert_sink('a', _acp_sink(prompt_timeout=100))
  capture_db.upsert_sink('a', _acp_sink(prompt_timeout=200, session_id='s9', retry_seconds=30))
  s = capture_db.get_sink('a')
  assert s['prompt_timeout'] == 200 and s['session_id'] == 's9' and s['retry_seconds'] == 30


def test_acp_sink_validate_matrix(capture_db):
  # session_id 可空（自建）；workdir/prompt_timeout/session_id 形态非法拒写
  assert capture_db.upsert_sink('a', _acp_sink(session_id=''))['status_code'] == BIZ_SUCCESS
  assert capture_db.upsert_sink('b', _acp_sink(workdir=''))['status_code'] == BIZ_PARAM_INVALID
  assert capture_db.upsert_sink('c', _acp_sink(prompt_timeout=0))['status_code'] == BIZ_PARAM_INVALID
  assert capture_db.upsert_sink('d', _acp_sink(session_id=7))['status_code'] == BIZ_PARAM_INVALID
  assert validate_agent_sink('e', _acp_sink()) is None


def test_update_sink_session_id(capture_db):
  capture_db.upsert_sink('acp_inbox', _acp_sink())
  assert capture_db.update_sink_session_id('acp_inbox', 'sid-9')['status_code'] == BIZ_SUCCESS
  assert capture_db.get_sink('acp_inbox')['session_id'] == 'sid-9'
  # 不存在 / 非 acp 类型行：rowcount=0 → DATA_NOT_FOUND
  assert capture_db.update_sink_session_id('ghost', 'x')['status_code'] == BIZ_DATA_NOT_FOUND
  capture_db.upsert_sink('cli_inbox', _sink())
  assert capture_db.update_sink_session_id('cli_inbox', 'x')['status_code'] == BIZ_DATA_NOT_FOUND


def test_acp_sink_delete_cascades(capture_db):
  capture_db.upsert_sink('acp_inbox', _acp_sink())
  assert capture_db.delete_sink('acp_inbox')['status_code'] == BIZ_SUCCESS
  assert capture_db._conn.execute(
    "SELECT COUNT(*) FROM agent_sink_devin_acp WHERE code='acp_inbox'").fetchone()[0] == 0


# -------------------
# 分页查询（UI 管理面读面）
# -------------------

def test_event_type_page_ref_count(capture_db):
  _ready(capture_db)
  capture_db.upsert_event_type(_etype('order.done', name='订单完成'))
  capture_db.upsert_rule(_rule())
  rows = capture_db.list_event_types_page({})
  by_code = {t['code']: t for t in rows}
  assert by_code['order.paid']['ref_count'] == 1
  assert by_code['order.done']['ref_count'] == 0
  assert capture_db.get_event_type_count({}) == 2


def test_event_type_page_filters(capture_db):
  capture_db.upsert_event_type(_etype('a.alpha', name='阿尔法'))
  capture_db.upsert_event_type(_etype('b.beta', name='贝塔', enabled=False))
  assert [t['code'] for t in capture_db.list_event_types_page({'code_like': 'alpha'})] == ['a.alpha']
  assert [t['code'] for t in capture_db.list_event_types_page({'name_like': '贝'})] == ['b.beta']
  assert [t['code'] for t in capture_db.list_event_types_page({'enabled': False})] == ['b.beta']
  assert capture_db.get_event_type_count({'enabled': True}) == 1


def test_rule_page_order_and_count(capture_db):
  _ready(capture_db)
  for rid in ('rule.a', 'rule.b', 'rule.c'):
    capture_db.upsert_rule(_rule(rid))
  # 固定 created_at 保序确定性（同毫秒内插值撞秒时按 code 次级序）
  capture_db._conn.execute("UPDATE capture_rule SET created_at='2024-01-01 10:00:00.000' WHERE code='rule.a'")
  capture_db._conn.execute("UPDATE capture_rule SET created_at='2024-01-03 10:00:00.000' WHERE code='rule.b'")
  capture_db._conn.execute("UPDATE capture_rule SET created_at='2024-01-02 10:00:00.000' WHERE code='rule.c'")
  # 创建时间倒序：最新在前
  assert [r['code'] for r in capture_db.list_rules_page({})] == ['rule.b', 'rule.c', 'rule.a']
  assert [r['code'] for r in capture_db.list_rules_page({}, page_num=2, page_size=2)] == ['rule.a']
  assert capture_db.get_rule_count({}) == 3


def test_rule_page_filters(capture_db):
  _ready(capture_db)
  capture_db.upsert_event_type(_etype('order.done'))
  capture_db.upsert_rule(_rule('rule.pay', name='支付规则',
    trigger={'url_pattern': 'api/pay', 'method': ['POST']}))
  capture_db.upsert_rule(_rule('rule.done', name='完成规则',
    trigger={'url_pattern': 'api/done', 'method': ['GET']},
    event={'type': 'order.done'}, dispatch={'sinks': ['devin_inbox']}))
  capture_db.upsert_rule(_rule('rule.off', enabled=False,
    trigger={'url_pattern': 'api/off', 'method': ['PUT']}))
  assert [r['code'] for r in capture_db.list_rules_page({'code_like': 'rule.pa'})] == ['rule.pay']
  assert [r['code'] for r in capture_db.list_rules_page({'name_like': '完成'})] == ['rule.done']
  assert {r['code'] for r in capture_db.list_rules_page({'event_type': 'order.paid'})} == {'rule.pay', 'rule.off'}
  assert [r['code'] for r in capture_db.list_rules_page({'sink_code': 'devin_inbox'})] == ['rule.done']
  assert [r['code'] for r in capture_db.list_rules_page({'enabled': False})] == ['rule.off']
  assert [r['code'] for r in capture_db.list_rules_page({'url_like': 'api/pay'})] == ['rule.pay']
  # method 走 json_each 值包含（防 instr 误判 POSTS 形态）
  assert [r['code'] for r in capture_db.list_rules_page({'method': 'POST'})] == ['rule.pay']
  assert capture_db.get_rule_count({'method': 'GET'}) == 1


def test_rule_page_create_time_range(capture_db):
  _ready(capture_db)
  capture_db.upsert_rule(_rule('rule.old'))
  capture_db.upsert_rule(_rule('rule.new'))
  capture_db._conn.execute("UPDATE capture_rule SET created_at='2020-01-01 00:00:00.000' WHERE code='rule.old'")
  assert [r['code'] for r in capture_db.list_rules_page({'create_start_time': '2024-01-01'})] == ['rule.new']
  assert [r['code'] for r in capture_db.list_rules_page({'create_end_time': '2024-01-01'})] == ['rule.old']


def test_sink_page_ref_count_and_row_shape(capture_db):
  _ready(capture_db)
  capture_db.upsert_sink('a_sink', _sink(enabled=False))
  capture_db.upsert_rule(_rule(dispatch={'sinks': ['devin_inbox']}))
  rows = capture_db.list_sinks_page({})
  by_code = {s['code']: s for s in rows}
  # 行形态 = code + config 摊平 + ref_count + 时间戳（区别于全量版 code→config dict）
  assert by_code['devin_inbox']['ref_count'] == 1
  assert by_code['a_sink']['ref_count'] == 0
  assert by_code['devin_inbox']['session_id'] == 'sess-1'
  assert by_code['a_sink']['enabled'] is False
  assert by_code['a_sink']['created_at'] and by_code['a_sink']['updated_at']
  assert capture_db.get_sink_count({}) == 2


def test_sink_page_filters(capture_db):
  capture_db.upsert_sink('devin_inbox', _sink())
  capture_db.upsert_sink('other_box', _sink(enabled=False))
  assert [s['code'] for s in capture_db.list_sinks_page({'code_like': 'devin'})] == ['devin_inbox']
  assert [s['code'] for s in capture_db.list_sinks_page({'enabled': False})] == ['other_box']
  assert capture_db.get_sink_count({'type': 'devin_cli'}) == 2
  assert capture_db.get_sink_count({'type': 'webhook'}) == 0


# -------------------
# 校验函数直测
# -------------------

def test_validate_event_type_ok():
  assert validate_event_type(_etype()) is None


def test_validate_rule_ok():
  assert validate_capture_rule(_rule()) is None


def test_validate_sink_ok():
  assert validate_agent_sink('devin_inbox', _sink()) is None


def test_closed_db_noop(capture_db):
  capture_db.close()
  assert capture_db.list_rules() == []
  assert capture_db.get_rule('x') is None
  r = capture_db.upsert_event_type(_etype())
  assert r['status_code'] != BIZ_SUCCESS
