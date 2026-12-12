# -*- coding: utf-8 -*-
import json
import queue

import pytest

import module.capture_consumers as consumers_module
from app_types.db_types import ApiQuery, ApiRecord
from app_types.mitmproxy_types import CapturePhase, CaptureRule
from config.enum.BIZ_CODE import BIZ_SUCCESS
from module.capture_consumers import (
  ApiRecordConsumer,
  FlowDispatcher,
  RuleMatchConsumer,
  StaticAssetConsumer,
)

INCLUDE_DOMAIN = r'api\.example\.com'
STATIC_DOMAIN = r'static\.example\.com'
SESSION_ID = 'capture-20261202-120000-ab12'


@pytest.fixture()
def api_consumer(mock_db):
  return ApiRecordConsumer(
    mock_db=mock_db, include_path=[INCLUDE_DOMAIN], incremental_save=True, session_id=SESSION_ID)


@pytest.fixture()
def static_consumer(mock_db):
  return StaticAssetConsumer(
    mock_db=mock_db, static_include_path=[STATIC_DOMAIN], incremental_save=True, session_id=SESSION_ID)


@pytest.fixture()
def api_consumer_off(mock_db):
  """关态消费者：incremental_save=False = 旧语义（done() 一次入库，无上限/阈值刷写）"""
  return ApiRecordConsumer(
    mock_db=mock_db, include_path=[INCLUDE_DOMAIN], incremental_save=False, session_id=SESSION_ID)


@pytest.fixture()
def static_consumer_off(mock_db):
  return StaticAssetConsumer(
    mock_db=mock_db, static_include_path=[STATIC_DOMAIN], incremental_save=False, session_id=SESSION_ID)


def _cached_records(consumer: ApiRecordConsumer) -> list:
  """摊平消费者双层 pending 缓存为 ApiRecord 列表"""
  return [r for group in consumer.pending.values() for r in group.values()]


class TestApiRecordConsumerHandle:
  def test_json_hit_cached(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/users'))
    assert len(_cached_records(api_consumer)) == 1

  def test_request_phase_ignored(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.REQUEST, make_flow('https://api.example.com/users'))
    assert api_consumer.pending == {}

  def test_include_miss_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://other.com/api'))
    assert api_consumer.pending == {}

  def test_file_request_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/lib.js'))
    assert api_consumer.pending == {}

  def test_non_json_response_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/page', resp_headers={'Content-Type': 'text/html'}))
    assert api_consumer.pending == {}

  def test_none_response_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/x', resp_body=None))
    assert api_consumer.pending == {}

  def test_get_query_params_extracted(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1&b=2'))
    record = _cached_records(api_consumer)[0]
    assert json.loads(record['params']) == {'a': '1', 'b': '2'}
    assert record['method'] == 'GET'
    assert record['request_content_type'] == 'NONE'
    assert record['type'] == 'MITMPROXY'

  def test_record_stamps_session_id(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    assert _cached_records(api_consumer)[0]['capture_session_id'] == SESSION_ID

  def test_post_json_params_extracted(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/o', method='POST',
      req_headers={'content-type': 'application/json'}, req_content=b'{"b": 2, "a": 1}'))
    record = _cached_records(api_consumer)[0]
    assert json.loads(record['params']) == {'a': 1, 'b': 2}
    assert record['request_content_type'] == 'APPLICATION_JSON'

  def test_post_form_params_extracted(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/o', method='POST',
      req_headers={'content-type': 'application/x-www-form-urlencoded'}, req_content=b'a=1&b=2'))
    record = _cached_records(api_consumer)[0]
    assert json.loads(record['params']) == {'a': '1', 'b': '2'}
    assert record['request_content_type'] == 'APPLICATION_X_WWW_FORM_URLENCODED'

  def test_post_multipart_params_extracted(self, api_consumer, make_flow):
    body = b'--BOUND\r\nContent-Disposition: form-data; name="a"\r\n\r\n1\r\n--BOUND--\r\n'
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/up', method='POST',
      req_headers={'content-type': 'multipart/form-data; boundary=BOUND'}, req_content=body))
    record = _cached_records(api_consumer)[0]
    assert json.loads(record['params']) == {'a': '1'}
    assert record['request_content_type'] == 'MULTIPART_FORM_DATA'

  def test_same_key_overwrite_dedup(self, api_consumer, make_flow):
    # 同 url+method+request_content_type 且 params 键序排序后相同 → 同 md5_key，后到覆盖先到
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/o', method='POST',
      req_headers={'content-type': 'application/json'},
      req_content=b'{"b": 2, "a": 1}', resp_body=b'{"v": 1}'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/o', method='POST',
      req_headers={'content-type': 'application/json'},
      req_content=b'{"a": 1, "b": 2}', resp_body=b'{"v": 2}'))
    records = _cached_records(api_consumer)
    assert len(records) == 1
    assert json.loads(records[0]['response']) == {'v': 2}

  def test_same_url_dedup(self, api_consumer, make_flow):
    # 同 URL GET 重复抓取 → 同 search_key+md5_key，去重为一条
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 1}'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 2}'))
    records = _cached_records(api_consumer)
    assert len(records) == 1
    assert json.loads(records[0]['response']) == {'v': 2}

  def test_dead_key_hit_dropped(self, api_consumer, make_flow):
    # 已入库行被外部删除 → key 入 dead_keys → 同 key 再命中直接丢弃不进 pending
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1'))
    api_consumer.flush()
    row_id = api_consumer.mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))[0]['id']
    api_consumer.mock_db.delete_api(row_id)

    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 2}'))
    api_consumer.flush()
    assert api_consumer.dead_keys != set()
    # dead 后同 key 再命中被丢弃
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 3}'))
    assert api_consumer.pending == {}
    assert api_consumer.mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY'])) == []

  def test_pending_cap_drops_new_key(self, api_consumer, make_flow, monkeypatch):
    # 触顶仅丢新 key：已 pending 的 key 覆盖更新不占名额仍放行
    monkeypatch.setattr(consumers_module, 'PENDING_MAX_KEYS', 2)
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/a?x=1'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/b?x=2'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/c?x=3'))
    assert api_consumer.dropped_count == 1
    assert api_consumer._pending_size() == 2
    # 已 pending 的 key 覆盖更新照常放行（不占新增名额）
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/a?x=1', resp_body=b'{"v": 9}'))
    records = {r['url']: r for r in _cached_records(api_consumer)}
    assert json.loads(records['https://api.example.com/a?x=1']['response']) == {'v': 9}


class TestApiRecordConsumerFlush:
  def test_flush_inserts_and_clears(self, api_consumer, mock_db, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/o?b=2'))
    api_consumer.flush()
    rows = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
    assert len(rows) == 2
    assert api_consumer.pending == {}
    # INSERT 后 key_index 回填 api_id；行携带 capture_session_id
    assert api_consumer.key_index != {}
    assert {r['capture_session_id'] for r in rows} == {SESSION_ID}
    assert api_consumer.batch_seq == 1

  def test_flush_empty_is_noop(self, api_consumer, mock_db):
    api_consumer.flush()
    assert api_consumer.batch_seq == 0
    assert mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY'])) == []

  def test_rehit_after_flush_updates_same_row(self, api_consumer, mock_db, make_flow):
    # 跨批同 key：不新增行，UPDATE 已落库行的 response
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 1}'))
    api_consumer.flush()
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 2}'))
    api_consumer.flush()
    rows = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
    assert len(rows) == 1
    assert json.loads(rows[0]['response']) == {'v': 2}

  def test_update_preserves_user_fields(self, api_consumer, mock_db, make_flow):
    # UPDATE 只写 response：用户对已落库行的 enabled/timeout/operator/session_id 配置不被冲
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1'))
    api_consumer.flush()
    row_id = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))[0]['id']
    mock_db.update_api(ApiRecord(id=row_id, timeout=500, enabled=False, operator='USER'))

    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 2}'))
    api_consumer.flush()
    detail = mock_db.get_api_detail(row_id)
    assert json.loads(detail['response']) == {'v': 2}
    assert detail['timeout'] == 500
    assert detail['enabled'] is False
    assert detail['operator'] == 'USER'
    assert detail['capture_session_id'] == SESSION_ID

  def test_batch_threshold_auto_flush(self, mock_db, make_flow):
    consumer = ApiRecordConsumer(
      mock_db=mock_db, include_path=[INCLUDE_DOMAIN], incremental_save=True, flush_batch_size=3)
    for i in range(3):
      consumer.handle(CapturePhase.RESPONSE, make_flow(f'https://api.example.com/u{i}?a={i}'))
    # 攒满 3 条自动入库，pending 清空
    assert consumer.pending == {}
    assert len(mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))) == 3

  def test_flush_failure_keeps_pending_for_retry(self, api_consumer, mock_db, make_flow, monkeypatch):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1'))

    def _fail_once(records):
      return {'status_code': -1, 'status_msg': 'boom', 'affected_count': 0}

    monkeypatch.setattr(mock_db, 'batch_insert_api', _fail_once)
    api_consumer.flush()
    # 失败保留 pending，key_index 不回填
    assert api_consumer._pending_size() == 1
    assert api_consumer.key_index == {}
    monkeypatch.undo()
    # 重试成功入库
    api_consumer.flush()
    assert len(mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))) == 1

  def test_mixed_failure_retry_no_duplicate_insert(self, api_consumer, mock_db, make_flow, monkeypatch):
    # INSERT 已提交但 UPDATE 失败：重试时已入库 key 走 UPDATE，不重复插行
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 1}'))
    api_consumer.flush()
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 2}'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/o?b=2'))

    monkeypatch.setattr(mock_db, 'batch_update_api_response', lambda updates: {
      'status_code': -1, 'status_msg': 'boom', 'affected_count': 0})
    api_consumer.flush()
    monkeypatch.undo()
    # 新 key 已 INSERT 入库，pending 整体保留待重试
    assert len(mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))) == 2

    api_consumer.flush()
    rows = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
    # 无重复行：/u?a=1 行被 UPDATE 为最新响应
    assert len(rows) == 2
    u_row = next(r for r in rows if 'u?a=1' in r['url'])
    assert json.loads(u_row['response']) == {'v': 2}


class TestApiRecordConsumerIncrementalOff:
  """incremental_save=False 关态：严格旧语义——全量攒内存、done() 一次入库、无上限无阈值刷写"""

  def test_hits_over_threshold_no_write_until_flush(self, api_consumer_off, mock_db, make_flow):
    for i in range(5):
      api_consumer_off.handle(CapturePhase.RESPONSE, make_flow(f'https://api.example.com/u{i}?a={i}'))
    # 超过默认阈值 20 之前也不写库（阈值门控关态不生效）
    assert api_consumer_off._pending_size() == 5
    assert api_consumer_off.key_index == {}
    assert mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY'])) == []

  def test_done_equivalent_flush_inserts_all(self, api_consumer_off, mock_db, make_flow):
    for i in range(3):
      api_consumer_off.handle(CapturePhase.RESPONSE, make_flow(f'https://api.example.com/u{i}?a={i}'))
    api_consumer_off.flush()
    rows = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
    assert len(rows) == 3
    assert {r['capture_session_id'] for r in rows} == {SESSION_ID}

  def test_pending_cap_not_applied_when_off(self, api_consumer_off, mock_db, make_flow, monkeypatch):
    # 关态不设内存保险丝：超过 PENDING_MAX_KEYS 仍全部攒留（严格旧语义）
    monkeypatch.setattr(consumers_module, 'PENDING_MAX_KEYS', 3)
    for i in range(5):
      api_consumer_off.handle(CapturePhase.RESPONSE, make_flow(f'https://api.example.com/u{i}?a={i}'))
    assert api_consumer_off._pending_size() == 5
    assert api_consumer_off.dropped_count == 0

  def test_same_key_still_dedups_when_off(self, api_consumer_off, mock_db, make_flow):
    # pending 覆盖语义与开关无关，同 key 仍去重为一条
    api_consumer_off.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 1}'))
    api_consumer_off.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1', resp_body=b'{"v": 2}'))
    api_consumer_off.flush()
    rows = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
    assert len(rows) == 1
    assert json.loads(rows[0]['response']) == {'v': 2}


class TestStaticAssetConsumer:
  def test_static_hit_cached(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/app.js'))
    assert len(static_consumer.pending_static) == 1

  def test_response_phase_ignored(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.RESPONSE, make_flow('https://static.example.com/app.js'))
    assert static_consumer.pending_static == {}

  def test_non_file_skipped(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/api'))
    assert static_consumer.pending_static == {}

  def test_include_miss_filtered(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://cdn.other.com/app.js'))
    assert static_consumer.pending_static == {}

  def test_flush_inserts_static_urls(self, static_consumer, mock_db, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/a.js'))
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/b.png'))
    static_consumer.flush()
    urls = [r['url'] for r in mock_db.get_static_list()]
    assert sorted(urls) == ['https://static.example.com/a.js', 'https://static.example.com/b.png']
    assert static_consumer.pending_static == {}
    assert len(static_consumer.static_index) == 2
    # 行携带 capture_session_id
    assert {r['capture_session_id'] for r in mock_db.get_static_list()} == {SESSION_ID}

  def test_rehit_after_flush_no_duplicate(self, static_consumer, mock_db, make_flow):
    # 已落库 url 重复命中：static_index 命中直接跳过，不重复写入
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/a.js'))
    static_consumer.flush()
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/a.js'))
    static_consumer.flush()
    rows = mock_db.get_static_list()
    assert len(rows) == 1

  def test_deleted_row_rehit_stays_skipped(self, static_consumer, mock_db, make_flow):
    # 行被删后 static_index 中 id 失效，但 skip 语义仍尊重删除（不重新抓回）
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/a.js'))
    static_consumer.flush()
    row_id = mock_db.get_static_list()[0]['id']
    # autocommit 连接：DELETE 直执即提交
    mock_db._conn.execute('DELETE FROM static_data WHERE id=?', (row_id,))
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/a.js'))
    assert static_consumer.pending_static == {}

  def test_off_mode_no_write_until_flush(self, static_consumer_off, mock_db, make_flow):
    # 关态：阈值刷写不生效，攒到 flush（done() 等价）一次入库
    for i in range(3):
      static_consumer_off.handle(CapturePhase.REQUEST, make_flow(f'https://static.example.com/{i}.js'))
    assert mock_db.get_static_list() == []
    static_consumer_off.flush()
    assert len(mock_db.get_static_list()) == 3


class _SpyConsumer:
  """记录调用顺序的探针消费者；fail=True 时 handle 抛错"""

  def __init__(self, name: str, order: list, fail: bool = False):
    self.name = name
    self.order = order
    self.fail = fail

  def handle(self, phase, flow):
    if self.fail:
      raise RuntimeError('boom')
    self.order.append(f'handle:{self.name}')

  def flush(self):
    self.order.append(f'flush:{self.name}')


class TestFlowDispatcher:
  def test_dispatch_routes_to_all(self, make_flow):
    order = []
    d = FlowDispatcher([_SpyConsumer('a', order), _SpyConsumer('b', order)])
    d.dispatch(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    assert order == ['handle:a', 'handle:b']

  def test_consumer_exception_isolated(self, make_flow):
    order = []
    d = FlowDispatcher([_SpyConsumer('bad', order, fail=True), _SpyConsumer('good', order)])
    d.dispatch(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    assert order == ['handle:good']

  def test_flush_all_in_registration_order(self):
    order = []
    d = FlowDispatcher([_SpyConsumer('a', order), _SpyConsumer('b', order)])
    d.flush_all()
    assert order == ['flush:a', 'flush:b']

  def test_flush_exception_isolated(self):
    order = []

    class _BadFlush:
      def handle(self, phase, flow):
        pass

      def flush(self):
        raise RuntimeError('boom')

    d = FlowDispatcher([_BadFlush(), _SpyConsumer('good', order)])
    d.flush_all()
    assert order == ['flush:good']


def _watch_rule(rule_id: str = 'test.rule', **trigger_over) -> CaptureRule:
  """构造单条测试触发规则：trigger 按需覆盖"""
  return {
    'id': rule_id,
    'name': '测试规则',
    'enabled': True,
    'trigger': {
      'source': 'capture',
      'method': [],
      'url_pattern': r'api\.example\.com',
      'response_status': 200,
      **trigger_over,
    },
    'event': {'type': 'test.hit', 'description': '测试事件'},
    'dispatch': {'cooldown_seconds': 0},
  }


class TestRuleMatchConsumer:
  def test_hit_emits_event(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q, session_id='s1')
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    item = q.get_nowait()
    assert item['event_type'] == 'test.hit'
    assert item['rule_id'] == 'test.rule'
    assert item['rule_name'] == '测试规则'
    assert item['session_id'] == 's1'
    assert item['method'] == 'GET'
    assert item['url'] == 'https://api.example.com/u'
    assert item['status_code'] == 200
    assert item['dedupe_key']
    assert item['suppressed_count'] == 0
    assert item['hit_at']
    assert q.empty()

  def test_miss_no_event(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://other.example.com/u'))
    assert q.empty()

  def test_request_phase_ignored(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    c.handle(CapturePhase.REQUEST, make_flow('https://api.example.com/u'))
    assert q.empty()

  def test_no_response_ignored(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u', resp_body=None))
    assert q.empty()

  def test_disabled_rule_skipped(self, make_flow):
    q = queue.Queue()
    rule = _watch_rule()
    rule['enabled'] = False
    c = RuleMatchConsumer(rules=[rule], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    assert q.empty()

  def test_multi_rules_multi_events(self, make_flow):
    # 一 flow 多规则命中产多事件；dedupe_key 含 rule_id 不跨规则折叠
    q = queue.Queue()
    c = RuleMatchConsumer(
      rules=[_watch_rule('rule.a'), _watch_rule('rule.b')], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    items = [q.get_nowait(), q.get_nowait()]
    assert {i['rule_id'] for i in items} == {'rule.a', 'rule.b'}
    assert items[0]['dedupe_key'] != items[1]['dedupe_key']

  def test_cooldown_suppress_then_flush_counts(self, make_flow):
    # 窗口内重复命中只计数不 emit；flush() 补发残余，计数带出
    q = queue.Queue()
    rule = _watch_rule()
    rule['dispatch'] = {'cooldown_seconds': 3600}
    c = RuleMatchConsumer(rules=[rule], event_queue=q)
    flow = make_flow('https://api.example.com/u')
    c.handle(CapturePhase.RESPONSE, flow)
    c.handle(CapturePhase.RESPONSE, flow)
    c.handle(CapturePhase.RESPONSE, flow)
    first = q.get_nowait()
    assert first['suppressed_count'] == 0
    assert q.empty()
    c.flush()
    resent = q.get_nowait()
    assert resent['dedupe_key'] == first['dedupe_key']
    assert resent['suppressed_count'] == 2
    assert q.empty()

  def test_cooldown_emit_after_window_carries_backlog(self, make_flow):
    # 出窗后命中 emit，suppressed_count 带出窗口内积压
    q = queue.Queue()
    rule = _watch_rule()
    rule['dispatch'] = {'cooldown_seconds': 60}
    c = RuleMatchConsumer(rules=[rule], event_queue=q)
    flow = make_flow('https://api.example.com/u')
    c.handle(CapturePhase.RESPONSE, flow)
    c.handle(CapturePhase.RESPONSE, flow)
    # 手动回拨 emit 时钟模拟窗口过期
    key = next(iter(c.last_emit_at))
    c.last_emit_at[key] -= 120
    c.handle(CapturePhase.RESPONSE, flow)
    items = [q.get_nowait(), q.get_nowait()]
    assert items[1]['suppressed_count'] == 1
    assert c.suppressed_payloads == {}

  def test_cooldown_zero_always_emits(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    flow = make_flow('https://api.example.com/u')
    c.handle(CapturePhase.RESPONSE, flow)
    c.handle(CapturePhase.RESPONSE, flow)
    assert q.qsize() == 2

  def test_distinct_dedupe_keys_independent_cooldown(self, make_flow):
    # 不同 dedupe_key（不同 url）不互相抑制
    q = queue.Queue()
    rule = _watch_rule()
    rule['dispatch'] = {'cooldown_seconds': 3600}
    c = RuleMatchConsumer(rules=[rule], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u1'))
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u2'))
    assert q.qsize() == 2

  def test_queue_full_drops_and_counts(self, make_flow):
    q = queue.Queue(maxsize=1)
    q.put_nowait({'occupier': True})
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    assert c.dropped_count == 1
    assert q.qsize() == 1

  def test_none_queue_no_crash(self, make_flow):
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=None)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u'))
    c.flush()

  def test_params_in_payload(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?b=2&a=1'))
    item = q.get_nowait()
    assert json.loads(item['params_trunc']) == {'a': '1', 'b': '2'}

  def test_binary_response_excerpt_empty(self, make_flow):
    q = queue.Queue()
    c = RuleMatchConsumer(rules=[_watch_rule()], event_queue=q)
    c.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/u', resp_body=b'\x89PNG\r\n',
      resp_headers={'Content-Type': 'image/png'}))
    item = q.get_nowait()
    assert item['resp_excerpt'] == ''
    assert item['resp_size'] == 6
    assert item['resp_md5']


# BIZ_SUCCESS 引用防误删（批量结果判定依赖该常量）
assert BIZ_SUCCESS == 0
