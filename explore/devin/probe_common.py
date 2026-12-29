# -*- coding: utf-8 -*-
# 探针共享：常量/版本基线自检/子进程 helper/输出格式
#
# 版本基线：devin 3000.17.27 探明。CLI 协议面随 devin 升级演进，
# 版本漂移时探针打 WARN——结果须先比对版本再采信，防协议变更静默作废。
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from acp_client import (
  AcpProcess,
  auto_approve_permission,
  make_fs_read_handler,
  make_fs_write_handler,
)

# devin 可执行文件（Windsurf 捆绑位；版本基线见 EXPECTED_DEVIN_VERSION）
DEVIN_EXE = r'B:\Windsurf\resources\app\extensions\windsurf\devin\bin\devin.exe'
# 探索基线版本：probe 输出须对齐此版本的协议行为；升级后需复测
EXPECTED_DEVIN_VERSION = '3000.17.27'
# agent 作业目录（与 sink 配置同口径；可 DEVIN_PROBE_WORKDIR 覆盖）
WORK_DIR = os.environ.get('DEVIN_PROBE_WORKDIR', r'B:\project\pycharm\mock-server-workspace')
# transcript 落盘目录（gitignored）
TRANSCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'transcripts')

# mock MCP 服务端点（probe_mcp 用；FastMCP streamable_http_app 默认挂 /mcp）
MOCK_MCP_URL = os.environ.get('MOCK_MCP_URL', 'http://127.0.0.1:8765/mcp')


# 统一观察报告输出：PASS/FAIL/OBSERVE/WARN/SKIP/INFO + 说明
def report(tag: str, message: str) -> None:
  print(f'[{tag}] {message}', flush=True)


# 控制台输出强制 UTF-8：GBK 控制台遇中文/特殊字符会乱码甚至 UnicodeEncodeError
def _fix_console_encoding() -> None:
  for stream in (sys.stdout, sys.stderr):
    try:
      stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
      pass


# 读取 devin 版本并比对基线：漂移只警告不阻断（探针仍跑，结果标注）
def check_devin_version() -> str:
  try:
    proc = subprocess.run(
      [DEVIN_EXE, 'version'],
      capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15,
    )
    raw = (proc.stdout or '') + (proc.stderr or '')
  except Exception as e:
    report('FAIL', f'devin version 执行失败: {e}')
    return ''
  # 输出形如 "devin 3000.17.27 (42de450d5a72)"
  version = ''
  for token in raw.split():
    if token and token[0].isdigit():
      version = token
      break
  if not version:
    report('WARN', f'无法解析 devin 版本: {raw.strip()[:120]}')
  elif version != EXPECTED_DEVIN_VERSION:
    report('WARN', f'devin 版本漂移：基线 {EXPECTED_DEVIN_VERSION} ≠ 当前 {version}（协议行为需复测）')
  else:
    report('INFO', f'devin 版本 {version}（基线一致）')
  return version


# 跑 devin CLI 子命令：(args, cwd) → (退出码, 合并输出)
def run_devin(args: List[str], cwd: str, timeout: float = 60.0) -> Tuple[int, str]:
  try:
    proc = subprocess.Popen(
      [DEVIN_EXE] + args,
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
    out, _ = proc.communicate(timeout=timeout)
    return proc.returncode or 0, out or ''
  except subprocess.TimeoutExpired:
    proc.kill()
    proc.communicate()
    return -2, 'spawn timeout'


# devin list --format json：返回会话 id 集（解析失败回空集 + 原输出供排查）
def devin_list_session_ids(cwd: str) -> Tuple[set, str]:
  code, out = run_devin(['list', '--format', 'json'], cwd=cwd, timeout=30)
  ids: set = set()
  try:
    data = json.loads(out)
    items = data if isinstance(data, list) else data.get('sessions') or data.get('items') or []
    for item in items:
      if isinstance(item, dict):
        sid = item.get('id') or item.get('session_id') or item.get('sessionId') or ''
        if sid:
          ids.add(sid)
  except (json.JSONDecodeError, AttributeError):
    pass
  return ids, out


# transcript 文件路径：transcripts/<脚本名>-<时间戳>.jsonl
def transcript_path(name: str) -> str:
  os.makedirs(TRANSCRIPTS_DIR, exist_ok=True)
  stamp = time.strftime('%Y%m%d-%H%M%S')
  return os.path.join(TRANSCRIPTS_DIR, f'{name}-{stamp}.jsonl')


# 探针公共前置：控制台编码 + banner + 版本自检 + workdir 存在性（失败即退）
def preamble(script_name: str) -> None:
  _fix_console_encoding()
  print(f'===== {script_name} | workdir={WORK_DIR} =====', flush=True)
  check_devin_version()
  if not os.path.isdir(WORK_DIR):
    report('FAIL', f'workdir 不存在: {WORK_DIR}（可 DEVIN_PROBE_WORKDIR 覆盖）')
    sys.exit(2)


# 统一 initialize：clientCapabilities 只声明真会应答的（fs 读写真做，terminal 不声明——
# 声明了 agent 可能发 terminal/* 反向请求，探针只回 -32601）
def do_initialize(acp: AcpProcess, timeout: float = 30.0) -> Dict[str, Any]:
  return acp.request('initialize', {
    'protocolVersion': 1,
    'clientCapabilities': {
      'fs': {'readTextFile': True, 'writeTextFile': True},
      'terminal': False,
    },
    'clientInfo': {'name': 'mas-acp-probe', 'version': '0.1.0'},
  }, timeout=timeout)


# 探针 spawn 快捷封装：transcript 落盘 + fs 应答 + 权限自动批准（计数留痕）
def spawn_acp(
    name: str,
    acp_args: Optional[List[str]] = None,
    permission_handler=None,
) -> Tuple[AcpProcess, 'PromptCollector']:
  acp = AcpProcess(
    devin_exe=os.environ.get('DEVIN_EXE', DEVIN_EXE),
    acp_args=acp_args,
    transcript_path=transcript_path(name),
    cwd=WORK_DIR,
  )
  acp.start()
  collector = PromptCollector(acp)
  acp.on_request('session/request_permission', permission_handler or collector.auto_approve)
  # fs 反向请求：jail 在 workdir 内真读写（声明了能力就要能应答）
  acp.on_request('fs/read_text_file', make_fs_read_handler(WORK_DIR))
  acp.on_request('fs/write_text_file', make_fs_write_handler(WORK_DIR))
  return acp, collector


# session/update 通知收集器：文本增量拼接 + 工具调用/计划/权限计数留痕
class PromptCollector:
  def __init__(self, acp: AcpProcess) -> None:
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
