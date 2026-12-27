# -*- coding: utf-8 -*-
# devin_cli sink：watch 事件 → devin CLI 往本地会话注入消息
#
# 投递语义（手工实测）：
# - `devin -r <session_id> -p <msg>` 往既有本地会话追加一回合，退出即放锁；
# - 目标会话被 Desktop 加载期间持锁（关闭视图后 ~15min 自动释放），
#   期间注入报 session_locked（retryable）→ 队首驻留 + retry_seconds 间隔重试；
# - 驻留期新事件并入待发，恢复后聚合为一条 digest 补灌（省 agent 回合）。
import os
import queue
import shutil
import subprocess
import threading
from typing import Callable, List, Optional, Tuple

from app_types.mitmproxy_types import CaptureEventPayload
from lib.agent_dispatch.prompt import render_digest, render_prompt
from lib.logger_lib import APP_LOGGER

# spawn 硬超时（秒）：-p 单回合分钟级，防挂死拖住队列
SPAWN_TIMEOUT_SECONDS = 600
# 非 locked 失败重试上限（成功/locked 复位计数）
MAX_ERROR_RETRIES = 3
# session_locked 判定：输出子串匹配（不依赖退出码）
LOCKED_MARKERS = ('session_locked', 'already open in another process')

# spawn 执行体签名：(args, cwd) → (退出码, 合并输出)；测试注入假实现
SpawnRunner = Callable[[List[str], str], Tuple[int, str]]


# devin.exe 自动探测候选：devin_path 空 / PATH 未装时的兜底（Windsurf 捆绑位）
def _devin_candidates() -> List[str]:
  suffix = os.path.join(
    'Windsurf', 'resources', 'app', 'extensions', 'windsurf', 'devin', 'bin', 'devin.exe')
  roots = [
    os.environ.get('ProgramFiles', ''),
    os.environ.get('ProgramFiles(x86)', ''),
    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs'),
  ]
  return [os.path.join(root, suffix) for root in roots if root]


# 解析 devin 可执行文件：显式配置 → PATH → 常见安装位；
# 返回 (路径, 来源 'configured'|'path_env'|'candidate')，全灭 (None, None)；code 仅作日志标签。
# 模块级导出供 sink 装配与 UI probe_devin 探测共用同链。
def resolve_devin_path(configured: str, code: str = '') -> Tuple[Optional[str], Optional[str]]:
  if configured:
    if os.path.isfile(configured):
      return configured, 'configured'
    APP_LOGGER.warning(
      'agent sink {} devin_path 指向文件不存在（{}），回落自动探测'.format(code, configured))
  found = shutil.which('devin') or shutil.which('devin.exe')
  if found:
    return found, 'path_env'
  for candidate in _devin_candidates():
    if os.path.isfile(candidate):
      return candidate, 'candidate'
  APP_LOGGER.warning('agent sink {} 未探测到 devin 可执行文件，投递不可用'.format(code))
  return None, None


# 默认 spawn 执行体：stdout+stderr 合并读回，超时强杀
def _default_runner(args: List[str], cwd: str) -> Tuple[int, str]:
  try:
    proc = subprocess.Popen(
      args,
      cwd=cwd,
      stdout=subprocess.PIPE,
      stderr=subprocess.STDOUT,
      text=True,
      encoding='utf-8',
      errors='replace',
      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
  except OSError as e:
    return -1, str(e)
  try:
    out, _ = proc.communicate(timeout=SPAWN_TIMEOUT_SECONDS)
    return proc.returncode or 0, out or ''
  except subprocess.TimeoutExpired:
    proc.kill()
    proc.communicate()
    return -2, 'spawn timeout'


class DevinCliSink:
  """单 sink 待发队列 + worker 线程：串行 spawn `devin -r <id> -p` 注入"""

  def __init__(
      self,
      code: str,
      session_id: str,
      workdir: str,
      devin_path: str = '',
      retry_seconds: float = 120.0,
      queue_cap: int = 50,
      runner: Optional[SpawnRunner] = None,
  ) -> None:
    # 稳定标识（agent_sink.code）：日志标签兼身份
    self.code = code
    self.session_id = session_id
    self.workdir = workdir
    self.retry_seconds = retry_seconds
    # 驻留队列（存原始 payload，发送时才渲染）
    self.queue: queue.Queue = queue.Queue(maxsize=max(1, queue_cap))
    # 队列溢出/重试耗尽丢弃计数（节流告警用）
    self.dropped_count: int = 0
    self._stopping = threading.Event()
    self._runner = runner or _default_runner
    self._devin_path = resolve_devin_path(devin_path, self.code)[0]
    # devin 可执行文件探测失败 = sink 不可用：装配照建但 worker 不进场
    self.available: bool = self._devin_path is not None
    self._thread: Optional[threading.Thread] = None

  # 启动 worker 线程（幂等；不可用 sink 不进场）
  def start(self) -> None:
    if not self.available or self._thread is not None:
      return
    self._thread = threading.Thread(
      target=self._run, daemon=True, name='agent-sink-{}'.format(self.code))
    self._thread.start()

  # 事件入队：满则丢最旧腾位（驻留旧事件时效最差），告警节流同款
  def put(self, payload: CaptureEventPayload) -> None:
    try:
      self.queue.put_nowait(payload)
      return
    except queue.Full:
      pass
    try:
      self.queue.get_nowait()
    except queue.Empty:
      pass
    try:
      self.queue.put_nowait(payload)
    except queue.Full:
      pass
    self.dropped_count += 1
    # 节流告警：首次及每满百次丢弃打一次，防刷日志
    if self.dropped_count == 1 or self.dropped_count % 100 == 0:
      APP_LOGGER.warning('agent sink {} 队列溢出丢最旧事件（累计 {}）'.format(self.code, self.dropped_count))

  # 停 worker（幂等）：置位后短 join 即返；在途 spawn 与残余待发随线程消亡丢弃
  def stop(self) -> None:
    self._stopping.set()
    thread = self._thread
    self._thread = None
    if thread is not None:
      thread.join(timeout=3)
    leftover = self.queue.qsize()
    if leftover:
      APP_LOGGER.info('agent sink {} 停止，丢弃待发 {} 条'.format(self.code, leftover))

  # 当前待发数（队列内；worker 手上的批不计，观测近似够用）
  def pending_count(self) -> int:
    return self.queue.qsize()

  # worker 主循环：取队首 → 攒批渲染 → spawn → 按结果分流
  def _run(self) -> None:
    pending: List[CaptureEventPayload] = []
    error_retries = 0
    locked = False
    while not self._stopping.is_set():
      if not pending:
        try:
          pending.append(self.queue.get(timeout=0.5))
        except queue.Empty:
          continue
      # 发送前并入驻留期新到事件：下一次 spawn 聚合发送
      pending.extend(self._drain_queue())
      message = render_digest(pending) if len(pending) > 1 else render_prompt(pending[0])
      exit_code, output = self._spawn(message)
      if exit_code == 0:
        APP_LOGGER.info(
          'agent sink {} → {} 投递成功（{} 条）'.format(self.code, self.session_id, len(pending)))
        pending.clear()
        error_retries = 0
        locked = False
        continue
      if self._is_locked(output):
        # session_locked：队首驻留无硬超时（实测静默期 ~15min），退避后重试
        if not locked:
          locked = True
          APP_LOGGER.info(
            'agent sink {} 目标会话被占用（session_locked），驻留每 {}s 重试'.format(
              self.code, self.retry_seconds))
        self._stopping.wait(self.retry_seconds)
        continue
      error_retries += 1
      if error_retries >= MAX_ERROR_RETRIES:
        self.dropped_count += len(pending)
        APP_LOGGER.warning(
          'agent sink {} 投递连续失败 {} 次，丢弃待发 {} 条（exit {}）'.format(
            self.code, error_retries, len(pending), exit_code))
        pending.clear()
        error_retries = 0
        continue
      APP_LOGGER.warning(
        'agent sink {} 投递失败（exit {}），第 {}/{} 次重试'.format(
          self.code, exit_code, error_retries, MAX_ERROR_RETRIES))
      self._stopping.wait(min(30.0, self.retry_seconds))

  # 排空当前队列快照（有界：get_nowait 到空即止）
  def _drain_queue(self) -> List[CaptureEventPayload]:
    items: List[CaptureEventPayload] = []
    while True:
      try:
        items.append(self.queue.get_nowait())
      except queue.Empty:
        return items

  # 组装 devin CLI 参数交给执行体（--respect-workspace-trust 非交互目录必需）
  def _spawn(self, message: str) -> Tuple[int, str]:
    args = [
      str(self._devin_path),
      '--respect-workspace-trust', 'false',
      '-r', self.session_id,
      '-p', message,
    ]
    return self._runner(args, self.workdir)

  @staticmethod
  def _is_locked(output: str) -> bool:
    return any(marker in output for marker in LOCKED_MARKERS)
