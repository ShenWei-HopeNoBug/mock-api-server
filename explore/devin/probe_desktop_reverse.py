# -*- coding: utf-8 -*-
# 探针 [人工交互·反向]：Desktop 持有的会话，我方 ACP/-r 能否注入
#   前置：用户在 Desktop 打开会话（Desktop 持锁）→ 本脚本 load+prompt / devin -r 探测
#
# 用法：uv run python explore/devin/probe_desktop_reverse.py <session_id>
# 版本基线：devin 3000.17.27 探明
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import (
  WORK_DIR,
  do_initialize,
  preamble,
  report,
  run_devin,
  spawn_acp,
)

from lib.agent_dispatch.acp_client import AcpError

LOCKS_DIR = os.path.join(os.environ.get('APPDATA', ''), 'devin', 'cli', 'session_locks')


def _lock_state(sid: str) -> str:
  path = os.path.join(LOCKS_DIR, f'{sid}.lock')
  if not os.path.exists(path):
    return '无锁文件'
  try:
    with open(path, 'r', encoding='utf-8', errors='replace') as fl:
      return f'锁文件可读（持有者已死=残留）pid={fl.read(32).strip()!r}'
  except OSError:
    return '锁文件被占用（有活进程持有）'


def main() -> int:
  sid = sys.argv[1] if len(sys.argv) > 1 else ''
  if not sid:
    print('用法：probe_desktop_reverse.py <session_id>')
    return 2
  preamble('probe_desktop_reverse')
  report('INFO', f'目标会话：{sid} | 锁态：{_lock_state(sid)}')
  acp, _collector = spawn_acp('desktop-reverse')
  try:
    do_initialize(acp)
    # ACP 方向：load → prompt
    try:
      acp.request('session/load', {
        'sessionId': sid, 'cwd': WORK_DIR, 'mcpServers': [],
      }, timeout=30)
      report('OBSERVE', 'session/load 成功')
    except AcpError as e:
      report('OBSERVE', f'session/load 被拒：[{e.code}] {e.message}')
    try:
      res = acp.request('session/prompt', {
        'sessionId': sid,
        'prompt': [{'type': 'text', 'text': '请只回复 DESKTOP_HELD_OK'}],
      }, timeout=60)
      report('OBSERVE', f'ACP prompt 成功：stopReason={res.get("stopReason")}')
    except AcpError as e:
      report('OBSERVE', f'ACP prompt 被拒：[{e.code}] {e.message}')
    except (TimeoutError, RuntimeError) as e:
      report('OBSERVE', f'ACP prompt 异常：{e}')
    # CLI 方向：devin -r
    code, out = run_devin(
      ['--respect-workspace-trust', 'false', '-r', sid, '-p', '回 OK'],
      cwd=WORK_DIR, timeout=120)
    verdict = 'session_locked' if 'session_locked' in out else f'exit={code}'
    report('OBSERVE', f'devin -r：{verdict} | {out.strip()[:140]!r}')
    report('INFO', f'结束后锁态：{_lock_state(sid)}')
    return 0
  finally:
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
