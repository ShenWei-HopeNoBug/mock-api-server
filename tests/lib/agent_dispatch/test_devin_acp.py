# -*- coding: utf-8 -*-
import time

import pytest

from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch.acp_client import (
  ACP_ERR_LOCKED,
  ACP_ERR_NOT_LOADED,
  ACP_ERR_PROCESS_DIED,
  AcpError,
)
from lib.agent_dispatch.base_sink import DeliveryError, LockedError
from lib.agent_dispatch.devin_acp import DevinAcpSink


def _payload(**kw) -> CaptureEventPayload:
  base: CaptureEventPayload = {
    'event_type': 'test.hit',
    'rule_code': 'test.rule',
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


# 假 ACP 进程：方法默认应答，script 覆写「同名方法下次调用」的结果
# script 项 (method, outcome)；outcome = result dict / Exception / 'die'（进程死+32000）
class _FakeAcp:
  new_session_id = 'acp-new-sid'
  reply_text = 'agent 回复完成'

  def __init__(self):
    self.alive = False
    self.closed_count = 0
    self.script = []
    self.requests = []          # [(method, params)]，含 '__start__' 桩
    self.notifications = []
    self.request_handlers = {}
    self.notification_handlers = {}

  def start(self):
    self.alive = True
    self.requests.append(('__start__', {}))

  def request(self, method, params=None, timeout=60.0):
    self.requests.append((method, params or {}))
    if self.script and self.script[0][0] == method:
      outcome = self.script.pop(0)[1]
      if outcome == 'die':
        self.alive = False
        raise AcpError(ACP_ERR_PROCESS_DIED, 'ACP 进程已退出（管道关闭）')
      if isinstance(outcome, Exception):
        raise outcome
      return outcome
    if method == 'session/prompt':
      self.emit_agent_text(self.reply_text)
    if method == 'session/new':
      return {'sessionId': self.new_session_id} if self.new_session_id else {}
    return {}

  def notify(self, method, params=None):
    self.notifications.append((method, params or {}))

  def on_request(self, method, handler):
    self.request_handlers[method] = handler

  def on_notification(self, method, handler):
    self.notification_handlers.setdefault(method, []).append(handler)

  # 模拟 agent 推 session/update 文本增量
  def emit_agent_text(self, text):
    for handler in self.notification_handlers.get('session/update', []):
      handler({'update': {
        'sessionUpdate': 'agent_message_chunk',
        'content': {'type': 'text', 'text': text},
      }})

  def is_alive(self):
    return self.alive

  def close(self):
    self.closed_count += 1
    self.alive = False


# acp 进程工厂：按序吐预设 fake，耗尽后自动产新实例
class _FakeAcpFactory:
  def __init__(self, fakes):
    self._fakes = list(fakes)
    self.created = []

  def __call__(self, devin_path, workdir):
    fake = self._fakes.pop(0) if self._fakes else _FakeAcp()
    self.created.append(fake)
    return fake


def _methods(fake) -> list:
  return [m for m, _ in fake.requests]


def _make_sink(factory, session_id='', on_created=None, **kw) -> DevinAcpSink:
  # devin_path 指向本测试文件即视为探测成功，不触真 devin
  return DevinAcpSink(
    code='acp_sink', session_id=session_id, workdir='.', devin_path=__file__,
    acp_factory=factory, on_session_created=on_created, **kw)


def _wait_for(predicate, timeout=5.0) -> bool:
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    if predicate():
      return True
    time.sleep(0.01)
  return False


class TestDevinAcpSinkSessionSetup:
  def test_empty_session_id_creates_and_writes_back(self):
    fake = _FakeAcp()
    factory = _FakeAcpFactory([fake])
    created = []
    sink = _make_sink(factory, on_created=lambda code, sid: created.append((code, sid)))
    sink._deliver('msg')
    assert _methods(fake) == ['__start__', 'initialize', 'session/new', 'session/prompt']
    assert sink.session_id == 'acp-new-sid'
    # 回写钩一次：code + 新 sessionId
    assert created == [('acp_sink', 'acp-new-sid')]
    new_params = dict(fake.requests)['session/new']
    assert new_params['cwd'] == '.' and new_params['mcpServers'] == []

  def test_adopted_session_loads_without_write_back(self):
    fake = _FakeAcp()
    created = []
    sink = _make_sink(
      _FakeAcpFactory([fake]), session_id='exist-sid',
      on_created=lambda code, sid: created.append((code, sid)))
    sink._deliver('msg')
    assert _methods(fake) == ['__start__', 'initialize', 'session/load', 'session/prompt']
    assert created == []
    load_params = dict(fake.requests)['session/load']
    assert load_params['sessionId'] == 'exist-sid' and load_params['cwd'] == '.'

  def test_reverse_request_handlers_registered(self):
    fake = _FakeAcp()
    _make_sink(_FakeAcpFactory([fake]))._deliver('m')
    assert 'session/request_permission' in fake.request_handlers
    assert 'fs/read_text_file' in fake.request_handlers
    assert 'fs/write_text_file' in fake.request_handlers
    # 权限应答 = 自动批准策略
    outcome = fake.request_handlers['session/request_permission'](
      {'options': [{'kind': 'allow_once', 'optionId': 'o1'}]})
    assert outcome['outcome']['outcome'] == 'selected'

  def test_new_missing_session_id_is_delivery_error(self):
    fake = _FakeAcp()
    fake.new_session_id = ''
    sink = _make_sink(_FakeAcpFactory([fake]))
    with pytest.raises(DeliveryError):
      sink._deliver('m')

  def test_load_locked_32015_raises_locked_and_process_kept(self):
    fake = _FakeAcp()
    fake.script = [('session/load', AcpError(ACP_ERR_LOCKED, 'already open in another process'))]
    sink = _make_sink(_FakeAcpFactory([fake]), session_id='exist-sid')
    with pytest.raises(LockedError):
      sink._deliver('m')
    # 进程留活（load 失败不占锁），下一轮重试 load 即通
    assert fake.alive is True
    sink._deliver('m')
    assert _methods(fake).count('session/load') == 2


class TestDevinAcpSinkDeliverErrors:
  def test_prompt_locked_32015_raises_locked(self):
    fake = _FakeAcp()
    fake.script = [('session/prompt', AcpError(ACP_ERR_LOCKED, 'already open in another process'))]
    sink = _make_sink(_FakeAcpFactory([fake]), session_id='exist-sid')
    with pytest.raises(LockedError):
      sink._deliver('m')

  def test_not_loaded_32016_load_compensation(self):
    fake = _FakeAcp()
    fake.script = [('session/prompt', AcpError(ACP_ERR_NOT_LOADED, 'not loaded'))]
    sink = _make_sink(_FakeAcpFactory([fake]), session_id='exist-sid')
    sink._deliver('m')
    # load 补偿重试：load ×2（首 ensure + 补偿）+ prompt ×2
    assert _methods(fake).count('session/load') == 2
    assert _methods(fake).count('session/prompt') == 2

  def test_process_died_respawns_and_retries(self):
    fake1, fake2 = _FakeAcp(), _FakeAcp()
    fake1.script = [('session/prompt', 'die')]
    factory = _FakeAcpFactory([fake1, fake2])
    sink = _make_sink(factory, session_id='exist-sid')
    sink._deliver('m')
    assert len(factory.created) == 2
    assert fake1.closed_count == 1
    # 新进程重走 ensure（loaded-set 重建）+ 重试 prompt
    assert _methods(fake2) == ['__start__', 'initialize', 'session/load', 'session/prompt']

  def test_runtime_error_respawns(self):
    fake1, fake2 = _FakeAcp(), _FakeAcp()
    fake1.script = [('session/prompt', RuntimeError('ACP 进程未启动'))]
    factory = _FakeAcpFactory([fake1, fake2])
    _make_sink(factory, session_id='exist-sid')._deliver('m')
    assert len(factory.created) == 2
    assert _methods(fake2).count('session/prompt') == 1

  def test_prompt_timeout_notifies_cancel(self):
    fake = _FakeAcp()
    fake.script = [('session/prompt', TimeoutError('ACP 请求超时'))]
    sink = _make_sink(_FakeAcpFactory([fake]), session_id='exist-sid', prompt_timeout=1.0)
    with pytest.raises(DeliveryError):
      sink._deliver('m')
    assert fake.notifications == [('session/cancel', {'sessionId': 'exist-sid'})]

  def test_other_acp_error_is_delivery_error(self):
    fake = _FakeAcp()
    fake.script = [('session/prompt', AcpError(-32603, 'boom'))]
    sink = _make_sink(_FakeAcpFactory([fake]), session_id='exist-sid')
    with pytest.raises(DeliveryError):
      sink._deliver('m')

  def test_respawn_retry_also_fails_is_delivery_error(self):
    fake1, fake2 = _FakeAcp(), _FakeAcp()
    fake1.script = [('session/prompt', 'die')]
    fake2.script = [('session/prompt', AcpError(-32603, 'still broken'))]
    factory = _FakeAcpFactory([fake1, fake2])
    sink = _make_sink(factory, session_id='exist-sid')
    with pytest.raises(DeliveryError):
      sink._deliver('m')

  def test_reply_excerpt_returned_on_success(self):
    fake = _FakeAcp()
    fake.reply_text = '最终答复：已记录 3 条事件'
    detail = _make_sink(_FakeAcpFactory([fake]), session_id='exist-sid')._deliver('m')
    assert detail == '最终答复：已记录 3 条事件'


class TestDevinAcpSinkWorkerSmoke:
  def test_put_then_prompt_via_worker_and_teardown(self):
    fake = _FakeAcp()
    sink = _make_sink(_FakeAcpFactory([fake]))
    sink.start()
    sink.put(_payload())
    try:
      assert _wait_for(lambda: 'session/prompt' in _methods(fake))
      assert _wait_for(lambda: sink.queue.qsize() == 0)
      prompt_params = dict(fake.requests)['session/prompt']
      assert prompt_params['sessionId'] == 'acp-new-sid'
      assert prompt_params['prompt'][0]['type'] == 'text'
      assert 'test.hit' in prompt_params['prompt'][0]['text']
    finally:
      sink.stop()
    # _teardown：关 acp 进程放锁
    assert fake.closed_count == 1

  def test_locked_parks_pending_until_unlock(self):
    fake = _FakeAcp()
    fake.script = [('session/prompt', AcpError(ACP_ERR_LOCKED, 'already open in another process'))]
    sink = _make_sink(_FakeAcpFactory([fake]), retry_seconds=0.05)
    sink.start()
    sink.put(_payload())
    try:
      # 首轮 locked → 驻留退避后重试 prompt（script 耗尽默认成功）
      assert _wait_for(lambda: _methods(fake).count('session/prompt') >= 2)
      assert _wait_for(lambda: sink.queue.qsize() == 0)
      assert sink.dropped_count == 0
    finally:
      sink.stop()
