# -*- coding: utf-8 -*-
from multiprocessing import Event

import pytest

from app_types.db_types import ApiQuery
from config.work_file import DB_DATA_PATH, MITMPROXY_CONFIG_PATH
from lib.db import MockDB
from lib.utils_lib import JsonFormat
from module.capture_consumers import ApiRecordConsumer, StaticAssetConsumer
from module.request_catch import RequestRecorder

INCLUDE_DOMAIN = r'api\.example\.com'
STATIC_DOMAIN = r'static\.example\.com'


@pytest.fixture()
def recorder(tmp_work_dir):
  """tmp work_dir 下自写抓包配置后装配的 RequestRecorder；teardown 关库"""
  config_path = f'{tmp_work_dir}{MITMPROXY_CONFIG_PATH}'
  with open(config_path, 'w', encoding='utf-8') as fl:
    fl.write(JsonFormat.dumps({
      'include_path': [INCLUDE_DOMAIN],
      'static_include_path': [STATIC_DOMAIN],
    }))
  rec = RequestRecorder(work_dir=tmp_work_dir)
  yield rec
  rec.mock_db.close()


def _api_consumer(rec: RequestRecorder) -> ApiRecordConsumer:
  return rec.dispatcher.consumers[0]


def _static_consumer(rec: RequestRecorder) -> StaticAssetConsumer:
  return rec.dispatcher.consumers[1]


def _db_reader(work_dir: str) -> MockDB:
  """同一 db 文件新连一个 MockDB 用于 done() 关库后的回读校验"""
  return MockDB(f'{work_dir}{DB_DATA_PATH}')


class TestRequestRecorderShell:
  def test_config_loaded_into_consumers(self, recorder):
    assert recorder.include_path == [INCLUDE_DOMAIN]
    assert recorder.static_include_path == [STATIC_DOMAIN]
    assert _api_consumer(recorder).include_path == [INCLUDE_DOMAIN]
    assert _static_consumer(recorder).static_include_path == [STATIC_DOMAIN]

  def test_response_dispatched_to_api_consumer(self, recorder, make_flow):
    recorder.response(make_flow('https://api.example.com/users?a=1'))
    assert len(_api_consumer(recorder).response_cache_dict) == 1
    assert _static_consumer(recorder).static_cache_dict == {}

  def test_request_dispatched_to_static_consumer(self, recorder, make_flow):
    recorder.request(make_flow('https://static.example.com/app.js'))
    assert len(_static_consumer(recorder).static_cache_dict) == 1
    assert _api_consumer(recorder).response_cache_dict == {}

  def test_stop_event_blocks_dispatch(self, tmp_work_dir, make_flow):
    stop_event = Event()
    config_path = f'{tmp_work_dir}{MITMPROXY_CONFIG_PATH}'
    with open(config_path, 'w', encoding='utf-8') as fl:
      fl.write(JsonFormat.dumps({'include_path': [INCLUDE_DOMAIN], 'static_include_path': []}))
    rec = RequestRecorder(work_dir=tmp_work_dir, stop_event=stop_event)
    try:
      stop_event.set()
      rec.response(make_flow('https://api.example.com/users'))
      rec.request(make_flow('https://api.example.com/app.js'))
      assert rec.mitmproxy_stop_signal is True
      assert _api_consumer(rec).response_cache_dict == {}
      assert _static_consumer(rec).static_cache_dict == {}
    finally:
      rec.mock_db.close()

  def test_running_sets_ready_event(self, tmp_work_dir):
    ready_event = Event()
    rec = RequestRecorder(work_dir=tmp_work_dir, ready_event=ready_event)
    try:
      rec.running()
      assert ready_event.is_set()
    finally:
      rec.mock_db.close()

  def test_done_flushes_consumers_and_closes_db(self, recorder, tmp_work_dir, make_flow):
    recorder.response(make_flow('https://api.example.com/users?a=1'))
    recorder.request(make_flow('https://static.example.com/app.js'))
    recorder.done()

    assert _api_consumer(recorder).response_cache_dict == {}
    assert _static_consumer(recorder).static_cache_dict == {}
    assert recorder.mock_db._closed is True

    reader = _db_reader(tmp_work_dir)
    try:
      rows = reader.get_api_list(ApiQuery(api_types=['MITMPROXY']))
      assert len(rows) == 1
      assert rows[0]['url'] == 'https://api.example.com/users?a=1'
      static_rows = reader.get_static_list()
      assert len(static_rows) == 1
      assert static_rows[0]['url'] == 'https://static.example.com/app.js'
    finally:
      reader.close()

  def test_done_empty_cache_keeps_behavior(self, recorder):
    # 空缓存照常 flush + 关库（与原 done() 空表照调批量接口一致）
    recorder.done()
    assert recorder.mock_db._closed is True
