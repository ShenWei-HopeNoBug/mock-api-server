# -*- coding: utf-8 -*-
import queue
from multiprocessing import Event

import pytest

from app_types.db_types import ApiQuery
from app_types.mitmproxy_types import CaptureRule
from config.work_file import DB_DATA_PATH, MITMPROXY_CONFIG_PATH
from lib.capture import (
  DEFAULT_FLUSH_BATCH_SIZE,
  ApiRecordConsumer,
  RuleMatchConsumer,
  StaticAssetConsumer,
)
from lib.db import MockDB
from lib.utils_lib import JsonFormat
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
  _close_rec(rec)


def _close_rec(rec: RequestRecorder) -> None:
  """teardown 关库守卫：watch-only/双关会话 mock_db 未建"""
  if rec.mock_db is not None:
    rec.mock_db.close()


def _api_consumer(rec: RequestRecorder) -> ApiRecordConsumer:
  return rec.dispatcher.consumers[0]


def _static_consumer(rec: RequestRecorder) -> StaticAssetConsumer:
  return rec.dispatcher.consumers[1]


def _db_reader(work_dir: str) -> MockDB:
  """同一 db 文件新连一个 MockDB 用于 done() 关库后的回读校验"""
  return MockDB(f'{work_dir}{DB_DATA_PATH}')


def _write_config(tmp_work_dir: str, config: dict) -> None:
  config_path = f'{tmp_work_dir}{MITMPROXY_CONFIG_PATH}'
  with open(config_path, 'w', encoding='utf-8') as fl:
    fl.write(JsonFormat.dumps(config))


class TestRequestRecorderShell:
  def test_config_loaded_into_consumers(self, recorder):
    assert recorder.include_path == [INCLUDE_DOMAIN]
    assert recorder.static_include_path == [STATIC_DOMAIN]
    assert _api_consumer(recorder).include_path == [INCLUDE_DOMAIN]
    assert _static_consumer(recorder).static_include_path == [STATIC_DOMAIN]

  def test_response_dispatched_to_api_consumer(self, recorder, make_flow):
    recorder.response(make_flow('https://api.example.com/users?a=1'))
    assert _api_consumer(recorder)._pending_size() == 1
    assert _static_consumer(recorder).pending_static == {}

  def test_request_dispatched_to_static_consumer(self, recorder, make_flow):
    recorder.request(make_flow('https://static.example.com/app.js'))
    assert len(_static_consumer(recorder).pending_static) == 1
    assert _api_consumer(recorder).pending == {}

  def test_stop_event_blocks_dispatch(self, tmp_work_dir, make_flow):
    stop_event = Event()
    _write_config(tmp_work_dir, {'include_path': [INCLUDE_DOMAIN], 'static_include_path': []})
    rec = RequestRecorder(work_dir=tmp_work_dir, stop_event=stop_event)
    try:
      stop_event.set()
      rec.response(make_flow('https://api.example.com/users'))
      rec.request(make_flow('https://api.example.com/app.js'))
      assert rec.mitmproxy_stop_signal is True
      assert _api_consumer(rec).pending == {}
      assert _static_consumer(rec).pending_static == {}
    finally:
      _close_rec(rec)

  def test_running_sets_ready_event(self, tmp_work_dir):
    ready_event = Event()
    rec = RequestRecorder(work_dir=tmp_work_dir, ready_event=ready_event)
    try:
      rec.running()
      assert ready_event.is_set()
    finally:
      _close_rec(rec)

  def test_done_flushes_consumers_and_closes_db(self, recorder, tmp_work_dir, make_flow):
    recorder.response(make_flow('https://api.example.com/users?a=1'))
    recorder.request(make_flow('https://static.example.com/app.js'))
    # 默认配置无 incremental_save → 关态：done() 前 DB 无写入
    assert recorder.incremental_save is False
    assert recorder.mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY'])) == []
    recorder.done()

    assert _api_consumer(recorder).pending == {}
    assert _static_consumer(recorder).pending_static == {}
    assert recorder.mock_db._closed is True

    reader = _db_reader(tmp_work_dir)
    try:
      rows = reader.get_api_list(ApiQuery(api_types=['MITMPROXY']))
      assert len(rows) == 1
      assert rows[0]['url'] == 'https://api.example.com/users?a=1'
      # 抓包来源行携带会话 id
      assert rows[0]['capture_session_id'] == recorder.session_id
      static_rows = reader.get_static_list()
      assert len(static_rows) == 1
      assert static_rows[0]['url'] == 'https://static.example.com/app.js'
      assert static_rows[0]['capture_session_id'] == recorder.session_id
    finally:
      reader.close()

  def test_done_empty_cache_keeps_behavior(self, recorder):
    # 空 pending flush 为 no-op，done() 照常关库
    recorder.done()
    assert recorder.mock_db._closed is True

  def test_session_id_self_minted_when_missing(self, recorder):
    # 未注入 session_id 时 init 自铸兜底，且与消费者一致
    assert recorder.session_id.startswith('capture-')
    assert _api_consumer(recorder).session_id == recorder.session_id
    assert _static_consumer(recorder).session_id == recorder.session_id

  def test_session_id_injected(self, tmp_work_dir):
    _write_config(tmp_work_dir, {'include_path': [INCLUDE_DOMAIN], 'static_include_path': []})
    rec = RequestRecorder(work_dir=tmp_work_dir, session_id='capture-test-xx')
    try:
      assert rec.session_id == 'capture-test-xx'
      assert _api_consumer(rec).session_id == 'capture-test-xx'
    finally:
      _close_rec(rec)

  def test_incremental_rows_visible_before_done(self, tmp_work_dir, make_flow):
    # micro-batch 开态：攒批入库的数据在 done() 前即可被同库连接读到
    _write_config(tmp_work_dir, {
      'include_path': [INCLUDE_DOMAIN],
      'static_include_path': [],
      'incremental_save': True,
      'flush_batch_size': 2,
    })
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      rec.response(make_flow('https://api.example.com/u1?a=1'))
      rec.response(make_flow('https://api.example.com/u2?a=2'))
      rows = rec.mock_db.get_api_list(ApiQuery(api_types=['MITMPROXY']))
      assert len(rows) == 2
    finally:
      _close_rec(rec)

  @pytest.mark.parametrize('bad_value', ['true', 'x', 1, 0, {'a': 1}, [True]])
  def test_incremental_save_invalid_falls_back(self, tmp_work_dir, bad_value):
    _write_config(tmp_work_dir, {
      'include_path': [INCLUDE_DOMAIN],
      'static_include_path': [],
      'incremental_save': bad_value,
    })
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert rec.incremental_save is False
      assert _api_consumer(rec).incremental_save is False
      assert _static_consumer(rec).incremental_save is False
    finally:
      _close_rec(rec)

  @pytest.mark.parametrize('bad_value', [0, -5, 'x', 1.5, True])
  def test_flush_batch_size_invalid_falls_back(self, tmp_work_dir, bad_value):
    _write_config(tmp_work_dir, {
      'include_path': [INCLUDE_DOMAIN],
      'static_include_path': [],
      'incremental_save': True,
      'flush_batch_size': bad_value,
    })
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert rec.flush_batch_size == DEFAULT_FLUSH_BATCH_SIZE
      assert _api_consumer(rec).flush_batch_size == DEFAULT_FLUSH_BATCH_SIZE
    finally:
      _close_rec(rec)

  def test_flush_batch_size_ignored_when_incremental_off(self, tmp_work_dir):
    # 关态：flush_batch_size 不读取不校验，非法值静默回落默认
    _write_config(tmp_work_dir, {
      'include_path': [INCLUDE_DOMAIN],
      'static_include_path': [],
      'incremental_save': False,
      'flush_batch_size': 'bad',
    })
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert rec.incremental_save is False
      assert rec.flush_batch_size == DEFAULT_FLUSH_BATCH_SIZE
    finally:
      _close_rec(rec)

  def test_flush_batch_size_custom_value(self, tmp_work_dir):
    _write_config(tmp_work_dir, {
      'include_path': [INCLUDE_DOMAIN],
      'static_include_path': [],
      'incremental_save': True,
      'flush_batch_size': 7,
    })
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert rec.flush_batch_size == 7
      assert _api_consumer(rec).flush_batch_size == 7
      assert _static_consumer(rec).flush_batch_size == 7
    finally:
      _close_rec(rec)


class TestCaptureSwitches:
  def test_default_assembly_record_only(self, recorder):
    # 默认：record 开 watch 关 = 旧语义两消费者，管线新基建不进场
    assert recorder.capture_record is True
    assert recorder.capture_watch is False
    assert len(recorder.dispatcher.consumers) == 2
    assert isinstance(recorder.dispatcher.consumers[0], ApiRecordConsumer)
    assert isinstance(recorder.dispatcher.consumers[1], StaticAssetConsumer)

  def test_watch_only_assembly(self, tmp_work_dir):
    _write_config(tmp_work_dir, {'capture_record': False, 'capture_watch': True})
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert len(rec.dispatcher.consumers) == 1
      assert isinstance(rec.dispatcher.consumers[0], RuleMatchConsumer)
      # E2：watch-only 会话零 DB 接触，mock_db 不建
      assert rec.mock_db is None
    finally:
      _close_rec(rec)

  def test_both_on_assembly(self, tmp_work_dir):
    # 边录边触发：两 recorder + 触发消费者并排派发互不干扰
    _write_config(tmp_work_dir, {'capture_record': True, 'capture_watch': True})
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert len(rec.dispatcher.consumers) == 3
      assert isinstance(rec.dispatcher.consumers[2], RuleMatchConsumer)
    finally:
      _close_rec(rec)

  def test_both_off_assembly_warns(self, tmp_work_dir):
    # 双全关兜底：空消费者清单仅 warn，不拦装配
    _write_config(tmp_work_dir, {'capture_record': False, 'capture_watch': False})
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert rec.dispatcher.consumers == []
    finally:
      _close_rec(rec)

  @pytest.mark.parametrize('bad_value', ['true', 'x', 1, 0, {'a': 1}, [True]])
  def test_capture_switches_invalid_fall_back(self, tmp_work_dir, bad_value):
    _write_config(tmp_work_dir, {'capture_record': bad_value, 'capture_watch': bad_value})
    rec = RequestRecorder(work_dir=tmp_work_dir)
    try:
      assert rec.capture_record is True
      assert rec.capture_watch is False
    finally:
      _close_rec(rec)

  def test_watch_event_flows_through(self, tmp_work_dir, make_flow):
    # 端到端：注入规则（= 父进程 capture.db 快照形态）命中 → 事件经 addon 装配进 queue
    q = queue.Queue()
    _write_config(tmp_work_dir, {'capture_record': False, 'capture_watch': True})
    rule: CaptureRule = {
      'code': 'test.demo.api',
      'name': '演示规则',
      'enabled': True,
      'trigger': {
        'source': 'capture',
        'method': ['POST'],
        'url_pattern': r'api\.example\.com/user/v1/login',
        'response_status': [200],
      },
      'event': {'type': 'demo.hit', 'description': '测试事件'},
      'dispatch': {'cooldown_seconds': 0},
    }
    rec = RequestRecorder(work_dir=tmp_work_dir, event_queue=q, capture_rules=[rule])
    try:
      rec.response(make_flow('https://api.example.com/user/v1/login', method='POST'))
      item = q.get_nowait()
      assert item['event_type'] == 'demo.hit'
      assert item['rule_code'] == 'test.demo.api'
      assert item['session_id'] == rec.session_id
    finally:
      _close_rec(rec)

  def test_done_pushes_sentinel(self, tmp_work_dir):
    # done() 收尾往事件 queue 推 None 哨兵，reader 据以排空退出
    q = queue.Queue()
    _write_config(tmp_work_dir, {'capture_record': False, 'capture_watch': True})
    rec = RequestRecorder(work_dir=tmp_work_dir, event_queue=q)
    rec.done()
    assert q.get_nowait() is None

  def test_done_without_queue_no_crash(self, recorder):
    # 无 queue 时 done() 跳过哨兵，照常收尾
    recorder.done()
    assert recorder.mock_db._closed is True
