# -*- coding: utf-8 -*-
import time

from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch.devin_cli import MAX_ERROR_RETRIES, DevinCliSink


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


# 假 spawn 执行体：按序返回预设结果，结果耗尽后恒成功；记录全部调用
class _FakeRunner:
  def __init__(self, results):
    self.results = list(results)
    self.calls = []

  def __call__(self, args, cwd):
    self.calls.append((list(args), cwd))
    if self.results:
      return self.results.pop(0)
    return (0, '')


def _wait_for(predicate, timeout=5.0) -> bool:
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    if predicate():
      return True
    time.sleep(0.01)
  return False


def _make_sink(runner, retry_seconds=0.05, queue_cap=50) -> DevinCliSink:
  # devin_path 指向本测试文件即视为探测成功，不触真 devin
  return DevinCliSink(
    code='test_sink',
    session_id='sess-x',
    workdir='.',
    devin_path=__file__,
    retry_seconds=retry_seconds,
    queue_cap=queue_cap,
    runner=runner,
  )


class TestDevinCliSinkWorker:
  def test_put_then_spawn_success(self):
    runner = _FakeRunner([])
    sink = _make_sink(runner)
    sink.start()
    sink.put(_payload())
    try:
      assert _wait_for(lambda: len(runner.calls) >= 1)
      assert _wait_for(lambda: sink.queue.qsize() == 0)
      args, cwd = runner.calls[0]
      # spawn 参数契约：-r 会话 id + -p 消息 + trust 旗标，cwd = workdir
      assert 'sess-x' in args
      assert '--respect-workspace-trust' in args
      assert 'test.hit' in args[-1]
      assert cwd == '.'
    finally:
      sink.stop()

  def test_locked_retries_until_success(self):
    # 首次 locked → 队首驻留退避 → 第二次成功
    runner = _FakeRunner([(1, 'session_locked')])
    sink = _make_sink(runner)
    sink.start()
    sink.put(_payload())
    try:
      assert _wait_for(lambda: len(runner.calls) >= 2)
      assert _wait_for(lambda: sink.queue.qsize() == 0)
      assert sink.dropped_count == 0
    finally:
      sink.stop()

  def test_locked_period_aggregates_into_digest(self):
    # 首次 locked；驻留期间再入一条 → 第二次 spawn 发聚合 digest
    runner = _FakeRunner([(1, 'session_locked')])
    sink = _make_sink(runner, retry_seconds=0.2)
    sink.start()
    sink.put(_payload(url='https://api.example.com/first'))
    try:
      assert _wait_for(lambda: len(runner.calls) >= 1)
      # 驻留窗口内补一条，下一轮 spawn 前应并入待发
      sink.put(_payload(url='https://api.example.com/second'))
      assert _wait_for(lambda: len(runner.calls) >= 2)
      message = runner.calls[1][0][-1]
      assert '静默期聚合' in message
      assert '累积 2 条' in message
    finally:
      sink.stop()

  def test_error_retries_exhaust_then_drop(self):
    runner = _FakeRunner([(1, 'boom')] * MAX_ERROR_RETRIES)
    sink = _make_sink(runner)
    sink.start()
    sink.put(_payload())
    try:
      assert _wait_for(lambda: len(runner.calls) >= MAX_ERROR_RETRIES)
      assert _wait_for(lambda: sink.dropped_count == 1)
      assert sink.queue.qsize() == 0
    finally:
      sink.stop()

  def test_spawn_timeout_counts_as_error(self):
    runner = _FakeRunner([(-2, 'spawn timeout')] * MAX_ERROR_RETRIES)
    sink = _make_sink(runner)
    sink.start()
    sink.put(_payload())
    try:
      assert _wait_for(lambda: sink.dropped_count == 1)
    finally:
      sink.stop()

  def test_stop_idempotent_without_worker(self):
    sink = _make_sink(_FakeRunner([]))
    sink.stop()
    sink.start()
    sink.stop()


class TestDevinCliSinkQueue:
  def test_queue_cap_drops_oldest(self):
    sink = _make_sink(_FakeRunner([]), queue_cap=3)
    for i in range(5):
      sink.put(_payload(url='https://api.example.com/{}'.format(i)))
    assert sink.queue.qsize() == 3
    assert sink.dropped_count == 2
    # 最旧两条已丢：队首应是第 3 条（index 2）
    first = sink.queue.get_nowait()
    assert first['url'].endswith('/2')

  def test_unavailable_sink_not_started(self, monkeypatch):
    # devin_path 无效 + PATH/候选全灭 → 不可用，start 不起线程
    monkeypatch.setattr('lib.agent_dispatch.devin_cli._devin_candidates', lambda: [])
    monkeypatch.setattr('lib.agent_dispatch.devin_cli.shutil.which', lambda name: None)
    sink = DevinCliSink(
      code='bad', session_id='s', workdir='.', devin_path='Z:\\nonexistent\\devin.exe',
      runner=_FakeRunner([]))
    assert sink.available is False
    sink.start()
    assert sink._thread is None
