# -*- coding: utf-8 -*-
# 探针 [人工交互]：Desktop 打开 ACP 会话的锁交互
#   我方 ACP client 持续持有会话，用户在 Desktop 依次「查看 → 发言 → 切走」，
#   每步回车触发一轮「ACP prompt + devin -r」双探测，看锁归属变化。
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


def _new_session(acp) -> str:
  return (acp.request('session/new', {
    'cwd': WORK_DIR, 'mcpServers': [],
  }, timeout=30) or {}).get('sessionId', '')


def _acp_probe(acp, sid: str, tag: str) -> None:
  try:
    res = acp.request('session/prompt', {
      'sessionId': sid, **_text_prompt('请只回复 LOCK_PROBE_OK'),
    }, timeout=90)
    report('OBSERVE', f'{tag} | ACP prompt 成功：stopReason={res.get("stopReason")}')
  except AcpError as e:
    report('OBSERVE', f'{tag} | ACP prompt 被拒：[{e.code}] {e.message}')
  except (TimeoutError, RuntimeError) as e:
    report('OBSERVE', f'{tag} | ACP prompt 异常：{e}')


def _cli_probe(sid: str, tag: str) -> None:
  code, out = run_devin(
    ['--respect-workspace-trust', 'false', '-r', sid, '-p', '回 OK'],
    cwd=WORK_DIR, timeout=120)
  head = out.strip()[:140] if out else ''
  verdict = 'session_locked' if 'session_locked' in out else f'exit={code}'
  report('OBSERVE', f'{tag} | devin -r：{verdict} | {head!r}')


def main() -> int:
  preamble('probe_desktop_lock')
  acp, _collector = spawn_acp('desktop-lock')
  try:
    do_initialize(acp)
    sid = _new_session(acp)
    # 喂一条让会话在列表里有名有姓（自动命名随首轮 prompt）
    acp.request('session/prompt', {
      'sessionId': sid, **_text_prompt('这是锁测试会话，请只回复 READY'),
    }, timeout=60)
    report('INFO', f'测试会话已建立并由本进程持有：{sid}')
    print('=' * 62, flush=True)
    print('【人工步骤】')
    print(f'  1. 打开 Devin Desktop，在会话列表找到并打开会话：{sid}')
    print('     （归属目录 B:\\project\\pycharm\\mock-server-workspace；')
    print('      列表里找不到 = Desktop 不可见，也是答案）')
    print('  2. 打开查看后回来按 Enter → 探测「查看态」锁归属')
    print('  3. 在会话里发条消息（如「在吗」）等它回完 → 回车 → 「发言后」')
    print('  4. 切走/关闭该会话视图 → 回车 → 「切走后」')
    print('  命令：Enter=双探测  a=仅ACP  r=仅-r  q=退出')
    print('=' * 62, flush=True)
    n = 0
    while True:
      try:
        cmd = input('\n>>> ').strip().lower()
      except EOFError:
        break
      if cmd in ('q', 'quit', 'exit'):
        break
      n += 1
      if cmd == 'a':
        _acp_probe(acp, sid, f'轮{n}')
      elif cmd == 'r':
        _cli_probe(sid, f'轮{n}')
      else:
        _acp_probe(acp, sid, f'轮{n}')
        _cli_probe(sid, f'轮{n}')
    return 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
