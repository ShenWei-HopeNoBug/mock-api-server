# -*- coding: utf-8 -*-
# devin_cli sink：watch 事件 → devin CLI 往本地会话注入消息
#
# 投递语义（手工实测）：
# - `devin -r <session_id> -p <msg>` 往既有本地会话追加一回合，退出即放锁；
# - 目标会话被 Desktop 加载期间持锁（关闭视图后 ~10min 自动释放），
#   期间注入报 session_locked（retryable）→ 基类按 LockedError 驻留重试；
# - 驻留期新事件并入待发，恢复后聚合为一条 digest 补灌（省 agent 回合）。
import subprocess
from typing import Callable, List, Optional, Tuple

from lib.agent_dispatch.base_sink import (  # noqa: F401  MAX_ERROR_RETRIES 再导出（既有测试/调用面稳定）
  MAX_ERROR_RETRIES,
  BaseAgentSink,
  DeliveryError,
  LockedError,
)

# spawn 硬超时（秒）：-p 单回合分钟级，防挂死拖住队列
SPAWN_TIMEOUT_SECONDS = 600
# session_locked 判定：输出子串匹配（不依赖退出码）
LOCKED_MARKERS = ('session_locked', 'already open in another process')

# spawn 执行体签名：(args, cwd) → (退出码, 合并输出)；测试注入假实现
SpawnRunner = Callable[[List[str], str], Tuple[int, str]]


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


class DevinCliSink(BaseAgentSink):
  """per-事件 spawn `devin -r <id> -p` 瞬时注入：借用户会话的叙事模式"""

  def __init__(
      self,
      code: str,
      session_id: str,
      workdir: str,
      devin_path: str,
      retry_seconds: float = 120.0,
      queue_cap: int = 50,
      runner: Optional[SpawnRunner] = None,
  ) -> None:
    super().__init__(code, retry_seconds, queue_cap)
    self.session_id = session_id
    self.workdir = workdir
    self._runner = runner or _default_runner
    # devin 可执行路径由装配层统一解析注入（探测失败时本 sink 不会被装配）
    self._devin_path = devin_path

  # 投递原语：spawn 一次注入；exit 0 成功，locked 文案 LockedError，其余 DeliveryError
  def _deliver(self, message: str) -> Optional[str]:
    exit_code, output = self._spawn(message)
    if exit_code == 0:
      return None
    if self._is_locked(output):
      raise LockedError('exit {}: {}'.format(exit_code, output[-200:]))
    raise DeliveryError('exit {}: {}'.format(exit_code, output[-200:]))

  def _describe_target(self) -> str:
    return self.session_id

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
