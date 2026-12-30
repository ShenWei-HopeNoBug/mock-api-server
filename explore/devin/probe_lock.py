# -*- coding: utf-8 -*-
# 探针 Q2b/Q7：锁语义与 process-model
#   Q2b ACP 持有会话期间 devin -r 注入是否 session_locked；Desktop 打开会话后 ACP 是否被锁
#   Q7  --process-model daemon 下语义差异 + 会话驻留
#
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


def _text_prompt(text: str) -> dict:
  return {'prompt': [{'type': 'text', 'text': text}]}


# 人工确认：非交互 stdin（EOF）或输入非 y 均视为跳过
def _confirm_manual() -> bool:
  try:
    return input().strip().lower() == 'y'
  except EOFError:
    return False


# 建 ACP 会话 + 一发 ping 回合，返回 session_id
def _new_session(acp, tag: str) -> str:
  sid = (acp.request('session/new', {
    'cwd': WORK_DIR, 'mcpServers': [],
  }, timeout=30) or {}).get('sessionId', '')
  report('INFO', f'{tag} 会话建立：{sid}')
  return sid


# devin -r 注入尝试：回报是否 session_locked
def _cli_inject(session_id: str) -> bool:
  code, out = run_devin(
    ['--respect-workspace-trust', 'false', '-r', session_id, '-p', '回复 PING 即可'],
    cwd=WORK_DIR, timeout=120)
  locked = 'session_locked' in out or 'already open in another process' in out
  report('OBSERVE', f'devin -r 注入：exit={code} locked={locked} 输出={out[:160]!r}')
  return locked


def main() -> int:
  preamble('probe_lock')
  acp, collector = spawn_acp('lock')
  try:
    do_initialize(acp)

    # --- 场景 1：ACP 持有会话 → devin -r 交叉注入 ---
    sid = _new_session(acp, 'in-process')
    acp.request('session/prompt', {
      'sessionId': sid, **_text_prompt('回复 PING 即可'),
    }, timeout=120)
    cli_locked = _cli_inject(sid)
    if cli_locked:
      report('OBSERVE', 'ACP（in-process）持有会话 = devin -r 被拒（共享锁协议，锁面仍在）')
    else:
      report('OBSERVE', 'ACP 持有会话下 devin -r 注入成功（in-process 不持锁/锁已释放）')

    # ACP 再发回合确认自身仍可用
    collector.reset()
    acp.request('session/prompt', {
      'sessionId': sid, **_text_prompt('回复 OK 即可'),
    }, timeout=120)
    report('PASS', f'交叉注入后 ACP 仍可用（回复 {collector.text[:120]!r}）')

    # --- 场景 1.5：session/close 主动放锁 → devin -r 应可注入 ---
    try:
      acp.request('session/close', {'sessionId': sid}, timeout=30)
      cli_locked_after_close = _cli_inject(sid)
      if cli_locked_after_close:
        report('OBSERVE', 'session/close 后 devin -r 仍被拒（锁未释放/会话已 unload 有残留锁）')
      else:
        report('PASS', 'session/close 放锁成功：devin -r 恢复可注入（放锁原语存在）')
    except AcpError as e:
      report('OBSERVE', f'session/close 不可用或报错：{e}')

    # --- 场景 2：[人工] Desktop 打开会话 → ACP prompt ---
    print(f'\n>>> [人工步骤] 请在 Devin Desktop 中打开会话 {sid}，输入 y 回车继续（其他跳过） <<<')
    if _confirm_manual() is not True:
      report('SKIP', '人工步骤跳过：Desktop 锁定下的 ACP 行为未验证')
    else:
      collector.reset()
      try:
        acp.request('session/prompt', {
          'sessionId': sid, **_text_prompt('回复 OK 即可'),
        }, timeout=120)
        report('OBSERVE', f'Desktop 打开下 ACP prompt 成功（回复 {collector.text[:120]!r}）→ ACP 不受 Desktop 锁影响')
      except AcpError as e:
        report('OBSERVE', f'Desktop 打开下 ACP prompt 被拒：{e} → 锁面与 -r 相同')
      print('>>> [人工步骤] 请关闭 Desktop 中该会话视图，然后回车 <<<')
      _confirm_manual()
    acp.close()

    # --- 场景 3：daemon 模式对照 ---
    acp_d, collector_d = spawn_acp('lock-daemon', acp_args=['--process-model', 'daemon'])
    try:
      do_initialize(acp_d)
      sid_d = _new_session(acp_d, 'daemon')
      acp_d.request('session/prompt', {
        'sessionId': sid_d, **_text_prompt('回复 PING 即可'),
      }, timeout=120)
      cli_locked_d = _cli_inject(sid_d)
      if cli_locked_d:
        report('OBSERVE', 'daemon 持有会话 = devin -r 被拒（daemon 同样持锁）')
      else:
        report('OBSERVE', 'daemon 持有会话下 devin -r 成功（daemon 不持锁→锁面解除！）')

      # client 断开后 daemon 会话驻留观察
      acp_d.close()
      code, out = run_devin(['daemon', 'status'], cwd=WORK_DIR, timeout=30)
      report('OBSERVE', f'client 断开后 daemon status：{out.strip()[:200]!r}')
    finally:
      acp_d.close()

    return 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    for line in acp.stderr_lines[-20:]:
      print(f'  [stderr] {line}')
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
