# -*- coding: utf-8 -*-
import json

import pytest

from app_types.db_types import ApiQuery
from app_types.mitmproxy_types import CapturePhase
from module.capture_consumers import (
  ApiRecordConsumer,
  FlowDispatcher,
  StaticAssetConsumer,
)

INCLUDE_DOMAIN = r'api\.example\.com'
STATIC_DOMAIN = r'static\.example\.com'


@pytest.fixture()
def api_consumer(mock_db):
  return ApiRecordConsumer(mock_db=mock_db, include_path=[INCLUDE_DOMAIN])


@pytest.fixture()
def static_consumer(mock_db):
  return StaticAssetConsumer(mock_db=mock_db, static_include_path=[STATIC_DOMAIN])


def _cached_records(consumer: ApiRecordConsumer) -> list:
  """摊平消费者双层缓存为 ApiRecord 列表"""
  return [r for group in consumer.response_cache_dict.values() for r in group.values()]


class TestApiRecordConsumerHandle:
  def test_json_hit_cached(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/users'))
    assert len(_cached_records(api_consumer)) == 1

  def test_request_phase_ignored(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.REQUEST, make_flow('https://api.example.com/users'))
    assert api_consumer.response_cache_dict == {}

  def test_include_miss_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://other.com/api'))
    assert api_consumer.response_cache_dict == {}

  def test_file_request_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/lib.js'))
    assert api_consumer.response_cache_dict == {}

  def test_non_json_response_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow(
      'https://api.example.com/page', resp_headers={'Content-Type': 'text/html'}))
    assert api_consumer.response_cache_dict == {}

  def test_none_response_filtered(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/x', resp_body=None))
    assert api_consumer.response_cache_dict == {}

  def test_get_query_params_extracted(self, api_consumer, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1&b=2'))
    record = _cached_records(api_consumer)[0]
    assert json.loads(record['params']) == {'a': '1', 'b': '2'}
    assert record['method'] == 'GET'
    assert record['request_content_type'] == 'NONE'
    assert record['type'] == 'MITMPROXY'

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


class TestApiRecordConsumerFlush:
  def test_flush_inserts_and_clears(self, api_consumer, mock_db, make_flow):
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/u?a=1'))
    api_consumer.handle(CapturePhase.RESPONSE, make_flow('https://api.example.com/o?b=2'))
    api_consumer.flush()
    rows = mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
    assert len(rows) == 2
    assert api_consumer.response_cache_dict == {}

  def test_flush_empty_keeps_behavior(self, api_consumer, mock_db):
    # 空缓存照调批量接口（与现状一致），不落行
    api_consumer.flush()
    assert mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY'])) == []


class TestStaticAssetConsumer:
  def test_static_hit_cached(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/app.js'))
    assert len(static_consumer.static_cache_dict) == 1

  def test_response_phase_ignored(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.RESPONSE, make_flow('https://static.example.com/app.js'))
    assert static_consumer.static_cache_dict == {}

  def test_non_file_skipped(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/api'))
    assert static_consumer.static_cache_dict == {}

  def test_include_miss_filtered(self, static_consumer, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://cdn.other.com/app.js'))
    assert static_consumer.static_cache_dict == {}

  def test_flush_inserts_static_urls(self, static_consumer, mock_db, make_flow):
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/a.js'))
    static_consumer.handle(CapturePhase.REQUEST, make_flow('https://static.example.com/b.png'))
    static_consumer.flush()
    urls = [r['url'] for r in mock_db.get_static_list()]
    assert sorted(urls) == ['https://static.example.com/a.js', 'https://static.example.com/b.png']
    assert static_consumer.static_cache_dict == {}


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
