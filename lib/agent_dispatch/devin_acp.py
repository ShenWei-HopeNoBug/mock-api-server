# -*- coding: utf-8 -*-
# devin_acp sink：watch 事件 → 常驻 devin acp 进程 pinned 专用会话注入
#
# 投递语义（explore/devin/FINDINGS.md，基线 devin 3000.17.27）：
# - 常驻 `devin acp` stdio 进程 + 进程内 loaded-set：会话 load 后持锁到进程死，
#   Desktop 点开撞 "already open" 被挡——push 专用会话的可靠投递主路；
# - session_id 空 = 首事件 session/new 自建专用会话（成功后 on_session_created
#   回写 DB，下次启动直接 load 领养）；非空 = session/load 领养既有会话；
# - 错误面：-32015 锁占 → LockedError 驻留退避；-32016 未加载 → load 补偿重试；
#   -32000/管道死 → 重建 acp 重试；prompt 超时 → session/cancel 优雅取消。
from typing import Any, Callable, Dict, Optional

from lib.agent_dispatch.acp_client import (
  ACP_ERR_LOCKED,
  ACP_ERR_NOT_LOADED,
  ACP_ERR_PROCESS_DIED,
  AcpError,
  AcpProcess,
  PromptCollector,
  initialize,
  make_fs_read_handler,
  make_fs_write_handler,
)
from lib.agent_dispatch.base_sink import BaseAgentSink, DeliveryError, LockedError
from lib.logger_lib import APP_LOGGER

# acp 进程工厂签名：(devin_path, workdir) → AcpProcess；测试注入假实现
AcpFactory = Callable[[str, str], Any]
# 自建会话回写钩：(sink_code, session_id) → 任意（失败只 warn，不阻塞投递）
OnSessionCreated = Callable[[str, str], Any]


# 默认工厂：无 transcript（探针期排查参数保留在 AcpProcess 构造签名上）
def _default_acp_factory(devin_path: str, workdir: str) -> AcpProcess:
  return AcpProcess(devin_exe=devin_path, cwd=workdir)


class DevinAcpSink(BaseAgentSink):
  """常驻 devin acp 进程 + pinned 专用会话：可靠投递主路（免疫 Desktop 抢锁）"""

  def __init__(
      self,
      code: str,
      session_id: str,
      workdir: str,
      devin_path: str,
      retry_seconds: float = 60.0,
      queue_cap: int = 50,
      prompt_timeout: float = 300.0,
      acp_factory: Optional[AcpFactory] = None,
      on_session_created: Optional[OnSessionCreated] = None,
  ) -> None:
    super().__init__(code, retry_seconds, queue_cap)
    self.session_id = session_id
    self.workdir = workdir
    self._devin_path = devin_path
    self._prompt_timeout = prompt_timeout
    self._acp_factory = acp_factory or _default_acp_factory
    self._on_session_created = on_session_created
    self._acp: Optional[AcpProcess] = None
    self._collector: Optional[PromptCollector] = None
    # 会话是否已进本进程 loaded-set（respawn 后清空须重建）
    self._ready = False

  # 投递原语：ensure 会话就绪 → session/prompt → 错误面分流
  def _deliver(self, message: str) -> Optional[str]:
    acp = self._ensure_ready()
    if self._collector is not None:
      self._collector.reset()
    try:
      self._prompt(acp, message)
    except AcpError as e:
      if e.code == ACP_ERR_LOCKED:
        raise LockedError(str(e))
      if e.code == ACP_ERR_NOT_LOADED:
        # loaded-set 失配（respawn/外部卸载）：load 补偿重试一次
        self._ready = False
      elif e.code == ACP_ERR_PROCESS_DIED or not acp.is_alive():
        # 管道死/进程死：重建 acp（持锁随死即释）重试一次
        self._drop_acp()
      else:
        raise DeliveryError('session/prompt 失败：{}'.format(e))
      acp = self._ensure_ready()
      try:
        self._prompt(acp, message)
      except (AcpError, TimeoutError, RuntimeError) as e2:
        raise DeliveryError('acp 恢复后重试仍失败：{}'.format(e2)) from e2
    except TimeoutError as e:
      # 单回合超时：cancel 优雅取消（实测 ~2.5s），防挂死回合霸占会话
      try:
        acp.notify('session/cancel', {'sessionId': self.session_id})
      except Exception:
        pass
      raise DeliveryError(
        'session/prompt 超时（{}s）已 cancel'.format(self._prompt_timeout)) from e
    except RuntimeError:
      # 管道形态异常（未启动/stdin 关闭）：重建重试一次
      self._drop_acp()
      try:
        acp = self._ensure_ready()
        self._prompt(acp, message)
      except (AcpError, TimeoutError, RuntimeError) as e2:
        raise DeliveryError('acp 恢复后重试仍失败：{}'.format(e2)) from e2
    return self._reply_excerpt()

  def _describe_target(self) -> str:
    return self.session_id

  # stop() 收尾：关 acp 进程——持锁 ≤10s 全释，pinned 会话归还 Desktop 可围观
  def _teardown(self) -> None:
    self._drop_acp()

  # -------------------
  # 内部
  # -------------------

  # 懒建 acp 进程 + 会话就绪（loaded-set）：锁占抛 LockedError，其余抛 DeliveryError
  def _ensure_ready(self) -> Any:
    acp = self._acp
    if acp is not None and not acp.is_alive():
      self._drop_acp()
      acp = None
    if acp is None:
      acp = self._acp_factory(self._devin_path, self.workdir)
      try:
        acp.start()
        initialize(acp)
      except Exception as e:
        try:
          acp.close()
        except Exception:
          pass
        raise DeliveryError('acp 启动/握手失败：{}'.format(e)) from e
      collector = PromptCollector(acp)
      # 权限自动批准（零权限请求实测；注册兜底防版本漂移突现请求）
      acp.on_request('session/request_permission', collector.auto_approve)
      # fs 能力声明即 jail 应答（读写限 workdir 子树）
      acp.on_request('fs/read_text_file', make_fs_read_handler(self.workdir))
      acp.on_request('fs/write_text_file', make_fs_write_handler(self.workdir))
      self._acp, self._collector = acp, collector
      self._ready = False
    if self._ready:
      return acp
    if self.session_id:
      # 领养既有会话：锁占 -32015 进程留活（下轮重试 load）
      try:
        acp.request('session/load', {
          'sessionId': self.session_id, 'cwd': self.workdir, 'mcpServers': [],
        }, timeout=30)
      except AcpError as e:
        if e.code == ACP_ERR_LOCKED:
          raise LockedError(str(e))
        raise DeliveryError('session/load 失败：{}'.format(e)) from e
      except (TimeoutError, RuntimeError) as e:
        raise DeliveryError('session/load 失败：{}'.format(e)) from e
    else:
      # 自建专用会话：成功后回写 DB（下次启动直接 load 领养，孤儿零产生）
      try:
        res = acp.request('session/new', {
          'cwd': self.workdir, 'mcpServers': [],
        }, timeout=30)
      except (AcpError, TimeoutError, RuntimeError) as e:
        raise DeliveryError('session/new 失败：{}'.format(e)) from e
      self.session_id = str((res or {}).get('sessionId') or '')
      if not self.session_id:
        raise DeliveryError('session/new 返回缺 sessionId')
      APP_LOGGER.info('agent sink {} 自建专用会话 {}'.format(self.code, self.session_id))
      if self._on_session_created is not None:
        try:
          self._on_session_created(self.code, self.session_id)
        except Exception as e:
          APP_LOGGER.warning('agent sink {} session_id 回写失败：{}'.format(self.code, e))
    self._ready = True
    return acp

  def _prompt(self, acp: Any, message: str) -> Any:
    return acp.request('session/prompt', self._prompt_params(message), timeout=self._prompt_timeout)

  def _prompt_params(self, message: str) -> Dict[str, Any]:
    return {'sessionId': self.session_id, 'prompt': [{'type': 'text', 'text': message}]}

  # 进程/会话态丢弃：关 acp + 清 loaded-set 标记（respawn 路径统一走这里）
  def _drop_acp(self) -> None:
    acp = self._acp
    self._acp = None
    self._collector = None
    self._ready = False
    if acp is not None:
      try:
        acp.close()
      except Exception:
        pass

  # agent 回复末段摘要（session/update 流白捡）：单行截 ~80 字进成功日志
  def _reply_excerpt(self) -> Optional[str]:
    if self._collector is None:
      return None
    text = ' '.join((self._collector.text or '').split())
    return text[-80:] if text else None
