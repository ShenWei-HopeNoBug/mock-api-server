# -*- coding: utf-8 -*-
# ACP（Agent Client Protocol）最小 stdio 客户端：JSON-RPC 2.0 行分隔消息
#
# 版本基线：devin 3000.17.27 探明（explore/devin/FINDINGS.md）。
# 协议认知以 transcripts/*.jsonl 实测流水为准——方法名/字段形态随 devin 演进时
# 收敛在本文件改，sink 层（devin_acp.py）只感知 AcpError 三段式。
import json
import os
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional


# JSON-RPC 错误返回异常：code/message/data 三段式（ACP -32022 版本协商等场景用 data）
class AcpError(Exception):
  def __init__(self, code: int, message: str, data: Any = None) -> None:
    super().__init__(f'[{code}] {message}' + (f' | data={data}' if data is not None else ''))
    self.code = code
    self.message = message
    self.data = data


# agent→client 请求处理器签名：params → result dict（抛 AcpError 回结构化错误）
RequestHandler = Callable[[Dict[str, Any]], Dict[str, Any]]
NotificationHandler = Callable[[Dict[str, Any]], None]

# 已探明的协议错误码（FINDINGS.md）：
ACP_ERR_PROCESS_DIED = -32000   # 管道关闭/进程退出，fail_all_pending 统一形态
ACP_ERR_LOCKED = -32015         # 会话被占（already open in another process）
ACP_ERR_NOT_LOADED = -32016     # 本进程未加载该会话（须 session/load 补偿）


# session/request_permission 自动批准策略：选第一个 kind 含 allow 的 option，全灭回第一个
def auto_approve_permission(params: Dict[str, Any]) -> Dict[str, Any]:
  options: List[Dict[str, Any]] = params.get('options') or []
  chosen = next((o for o in options if 'allow' in str(o.get('kind', '')).lower()), None)
  if chosen is None and options:
    chosen = options[0]
  if chosen is None:
    return {'outcome': {'outcome': 'cancelled'}}
  return {'outcome': {'outcome': 'selected', 'optionId': chosen.get('optionId', '')}}


# fs/read_text_file 应答（jail 限制在 workdir 子树内，防 agent 读出界）
def make_fs_read_handler(workdir: str) -> RequestHandler:
  jail = os.path.normcase(os.path.abspath(workdir))

  def _handle(params: Dict[str, Any]) -> Dict[str, Any]:
    path = os.path.normcase(os.path.abspath(params.get('path') or ''))
    if not path.startswith(jail):
      raise AcpError(-32602, f'path 越界拒绝读取: {params.get("path")}')
    with open(path, 'r', encoding='utf-8', errors='replace') as fl:
      return {'content': fl.read()}

  return _handle


# fs/write_text_file 应答（同 jail 语义）
def make_fs_write_handler(workdir: str) -> RequestHandler:
  jail = os.path.normcase(os.path.abspath(workdir))

  def _handle(params: Dict[str, Any]) -> Dict[str, Any]:
    path = os.path.normcase(os.path.abspath(params.get('path') or ''))
    if not path.startswith(jail):
      raise AcpError(-32602, f'path 越界拒绝写入: {params.get("path")}')
    with open(path, 'w', encoding='utf-8') as fl:
      fl.write(params.get('content') or '')
    return {}

  return _handle


# 统一 initialize：clientCapabilities 只声明真会应答的（fs 读写真做 jail 应答，
# terminal 不声明——声明了 agent 可能发 terminal/* 反向请求，未注册只回 -32601）
def initialize(acp: 'AcpProcess', client_name: str = 'mock-api-server', timeout: float = 30.0) -> Dict[str, Any]:
  return acp.request('initialize', {
    'protocolVersion': 1,
    'clientCapabilities': {
      'fs': {'readTextFile': True, 'writeTextFile': True},
      'terminal': False,
    },
    'clientInfo': {'name': client_name, 'version': '0.1.0'},
  }, timeout=timeout)


# session/update 通知收集器：文本增量拼接 + 工具调用/计划/权限计数留痕
class PromptCollector:
  def __init__(self, acp: 'AcpProcess') -> None:
    self.text_parts: List[str] = []
    self.tool_calls: List[Dict[str, Any]] = []
    self.update_kinds: List[str] = []
    self.permission_count: int = 0
    acp.on_notification('session/update', self._on_update)

  def _on_update(self, params: Dict[str, Any]) -> None:
    update = params.get('update') or {}
    kind = update.get('sessionUpdate', '')
    self.update_kinds.append(kind)
    if kind == 'agent_message_chunk':
      content = update.get('content') or {}
      if content.get('type') == 'text':
        self.text_parts.append(content.get('text', ''))
    elif kind in ('tool_call', 'tool_call_update'):
      self.tool_calls.append(update)

  # session/request_permission 应答包装：自动批准 + 计数
  def auto_approve(self, params: Dict[str, Any]) -> Dict[str, Any]:
    self.permission_count += 1
    return auto_approve_permission(params)

  # agent 回复全文（增量拼接）
  @property
  def text(self) -> str:
    return ''.join(self.text_parts)

  # 清屏复用（同一 collector 跨 prompt 时）
  def reset(self) -> None:
    self.text_parts.clear()
    self.tool_calls.clear()
    self.update_kinds.clear()
    self.permission_count = 0


class AcpProcess:
  """devin acp 子进程封装：spawn + 行分隔 JSON-RPC 派发 + 双向 transcript 落盘"""

  def __init__(
      self,
      devin_exe: str,
      acp_args: Optional[List[str]] = None,
      transcript_path: str = '',
      cwd: Optional[str] = None,
  ) -> None:
    self.devin_exe = devin_exe
    self.acp_args = acp_args or []
    self.transcript_path = transcript_path
    self.cwd = cwd
    self._proc: Optional[subprocess.Popen] = None
    self._next_id: int = 0
    self._pending: Dict[int, Dict[str, Any]] = {}
    self._pending_lock = threading.Lock()
    self._write_lock = threading.Lock()
    self._request_handlers: Dict[str, RequestHandler] = {}
    self._notification_handlers: Dict[str, List[NotificationHandler]] = {}
    self._transcript: Optional[Any] = None
    # stderr 全量收集（死进程时打日志用）
    self.stderr_lines: List[str] = []
    self._closed = threading.Event()

  # 注册 agent→client 请求处理器
  def on_request(self, method: str, handler: RequestHandler) -> None:
    self._request_handlers[method] = handler

  # 注册 agent→client 通知处理器（同方法可挂多个）
  def on_notification(self, method: str, handler: NotificationHandler) -> None:
    self._notification_handlers.setdefault(method, []).append(handler)

  # 启动子进程与收发线程
  def start(self) -> None:
    if self.transcript_path:
      os.makedirs(os.path.dirname(self.transcript_path), exist_ok=True)
      self._transcript = open(self.transcript_path, 'a', encoding='utf-8')
    self._proc = subprocess.Popen(
      [self.devin_exe, 'acp'] + self.acp_args,
      stdin=subprocess.PIPE,
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
      cwd=self.cwd,
      text=True,
      encoding='utf-8',
      errors='replace',
      bufsize=1,
      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    threading.Thread(target=self._reader_loop, daemon=True, name='acp-reader').start()
    threading.Thread(target=self._stderr_loop, daemon=True, name='acp-stderr').start()

  # 发送 JSON-RPC 请求并阻塞等 result（超时抛 TimeoutError）
  def request(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 60.0) -> Any:
    self._next_id += 1
    req_id = self._next_id
    box: Dict[str, Any] = {'event': threading.Event(), 'result': None, 'error': None}
    with self._pending_lock:
      self._pending[req_id] = box
    self._send({'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params or {}})
    if not box['event'].wait(timeout):
      with self._pending_lock:
        self._pending.pop(req_id, None)
      raise TimeoutError(f'ACP 请求超时（{timeout}s）：{method}')
    if box['error'] is not None:
      err = box['error']
      raise AcpError(err.get('code', -1), err.get('message', ''), err.get('data'))
    return box['result']

  # 发送通知（无 id，无应答）
  def notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
    self._send({'jsonrpc': '2.0', 'method': method, 'params': params or {}})

  # 子进程是否存活
  def is_alive(self) -> bool:
    return self._proc is not None and self._proc.poll() is None

  # 关闭：terminate → kill 兜底（幂等）
  def close(self) -> None:
    if self._closed.is_set():
      return
    self._closed.set()
    proc = self._proc
    self._proc = None
    if proc is not None and proc.poll() is None:
      try:
        proc.terminate()
        proc.wait(timeout=3)
      except Exception:
        try:
          proc.kill()
          proc.wait(timeout=3)
        except Exception:
          pass
    if self._transcript is not None:
      try:
        self._transcript.close()
      except Exception:
        pass
      self._transcript = None

  # -------------------
  # 内部
  # -------------------

  def _send(self, msg: Dict[str, Any]) -> None:
    line = json.dumps(msg, ensure_ascii=False)
    self._log_transcript('→', line)
    proc = self._proc
    if proc is None or proc.stdin is None:
      raise RuntimeError('ACP 进程未启动')
    with self._write_lock:
      proc.stdin.write(line + '\n')
      proc.stdin.flush()

  def _reader_loop(self) -> None:
    proc = self._proc
    if proc is None or proc.stdout is None:
      return
    for line in proc.stdout:
      line = line.strip()
      if not line:
        continue
      self._log_transcript('←', line)
      try:
        msg = json.loads(line)
      except json.JSONDecodeError:
        # 非 JSON 行（横幅/日志泄漏）：记 stderr 旁录不炸解析
        self.stderr_lines.append(f'[stdout 非 JSON] {line}')
        continue
      if 'id' in msg and ('result' in msg or 'error' in msg):
        self._resolve_pending(msg)
      elif 'method' in msg and 'id' in msg:
        self._handle_incoming_request(msg)
      elif 'method' in msg:
        self._handle_incoming_notification(msg)
    # 管道 EOF/进程死亡：fail 全部在途请求，防调用方干等到超时
    self._fail_all_pending(AcpError(ACP_ERR_PROCESS_DIED, 'ACP 进程已退出（管道关闭）'))

  def _resolve_pending(self, msg: Dict[str, Any]) -> None:
    with self._pending_lock:
      box = self._pending.pop(msg.get('id'), None)
    if box is None:
      return
    if 'error' in msg and msg['error'] is not None:
      box['error'] = msg['error']
    else:
      box['result'] = msg.get('result')
    box['event'].set()

  # 进程死亡统一失败在途请求（error 形态对齐 JSON-RPC error 对象）
  def _fail_all_pending(self, err: 'AcpError') -> None:
    with self._pending_lock:
      pending = list(self._pending.values())
      self._pending.clear()
    for box in pending:
      box['error'] = {'code': err.code, 'message': err.message, 'data': err.data}
      box['event'].set()

  # agent→client 请求：已注册走处理器，未注册回 -32601（防 agent 卡死等应答）
  def _handle_incoming_request(self, msg: Dict[str, Any]) -> None:
    method = msg.get('method', '')
    handler = self._request_handlers.get(method)
    try:
      if handler is None:
        raise AcpError(-32601, f'client 未实现该方法: {method}')
      result = handler(msg.get('params') or {})
      self._send({'jsonrpc': '2.0', 'id': msg['id'], 'result': result})
    except AcpError as e:
      self._send({
        'jsonrpc': '2.0', 'id': msg['id'],
        'error': {'code': e.code, 'message': e.message, 'data': e.data},
      })
    except Exception as e:
      self._send({
        'jsonrpc': '2.0', 'id': msg['id'],
        'error': {'code': -32603, 'message': f'client 内部错误: {e}'},
      })

  def _handle_incoming_notification(self, msg: Dict[str, Any]) -> None:
    method = msg.get('method', '')
    for handler in self._notification_handlers.get(method, []):
      try:
        handler(msg.get('params') or {})
      except Exception as e:
        self.stderr_lines.append(f'[通知处理器异常 {method}] {e}')

  def _stderr_loop(self) -> None:
    proc = self._proc
    if proc is None or proc.stderr is None:
      return
    for line in proc.stderr:
      self.stderr_lines.append(line.rstrip('\n'))

  # transcript 落盘：方向箭头 + epoch 毫秒 + 原文行
  def _log_transcript(self, direction: str, line: str) -> None:
    fl = self._transcript
    if fl is None:
      return
    try:
      with self._write_lock:
        fl.write(f'{direction} {int(time.time() * 1000)} {line}\n')
        fl.flush()
    except Exception:
      pass
