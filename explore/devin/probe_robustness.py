# -*- coding: utf-8 -*-
# 探针 Q8：鲁棒性
#   session/cancel 中断；进程 kill 后在途请求快速失败；session/delete/devin rm GC；
#   stderr 噪音量与 stdout 纯度（行分隔 JSON 边界）
#
# 版本基线：devin 3000.17.27 探明
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import (
  WORK_DIR,
  devin_list_session_ids,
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


def main() -> int:
  preamble('probe_robustness')
  acp, collector = spawn_acp('robustness')
  try:
    do_initialize(acp)

    # --- 场景 1：session/cancel 中断长回合 ---
    sid = _new_session(acp)
    report('INFO', f'会话建立：{sid}')
    prompt_box: dict = {}

    def _run_prompt() -> None:
      try:
        prompt_box['result'] = acp.request('session/prompt', {
          'sessionId': sid,
          **_text_prompt('写一篇 800 字以上的散文，主题随意。'),
        }, timeout=120)
      except Exception as e:
        prompt_box['error'] = e

    t = threading.Thread(target=_run_prompt, daemon=True)
    t0 = time.monotonic()
    t.start()
    time.sleep(2.5)  # 让回合跑起来再 cancel
    acp.notify('session/cancel', {'sessionId': sid})
    t.join(timeout=30)
    if 'result' in prompt_box:
      report('PASS', f'cancel 生效：stopReason={prompt_box["result"].get("stopReason")} '
                     f'延迟={time.monotonic() - t0:.1f}s')
    elif 'error' in prompt_box:
      report('OBSERVE', f'cancel 后 prompt 报错：{prompt_box["error"]}')
    else:
      report('WARN', 'cancel 后 prompt 30s 未返回')

    # --- 场景 2：kill 进程 → 在途请求快速失败 ---
    sid2 = _new_session(acp)
    kill_box: dict = {}

    def _run_prompt2() -> None:
      try:
        kill_box['result'] = acp.request('session/prompt', {
          'sessionId': sid2,
          **_text_prompt('写一篇 800 字以上的散文，主题随意。'),
        }, timeout=120)
      except Exception as e:
        kill_box['error'] = e

    t2 = threading.Thread(target=_run_prompt2, daemon=True)
    t2.start()
    time.sleep(2.0)
    t0 = time.monotonic()
    acp.close()  # kill acp 进程
    t2.join(timeout=15)
    elapsed = time.monotonic() - t0
    err = kill_box.get('error')
    if err is not None:
      report('PASS', f'进程死亡在途请求 {elapsed:.1f}s 内失败：{err}')
    else:
      report('WARN', f'进程死亡后在途请求未及时失败（{elapsed:.1f}s 仍挂起）→ sink 需自加看门狗')

    # --- 场景 3：会话 GC——devin rm（CLI CRUD 面） ---
    ids_before, _ = devin_list_session_ids(WORK_DIR)
    victims = sorted(ids_before)[-2:]  # 取最新两个做删除验证
    for vid in victims:
      code, out = run_devin(['rm', '--force', vid], cwd=WORK_DIR, timeout=30)
      report('OBSERVE', f'devin rm {vid}：exit={code} 输出={out[:120]!r}')
    ids_after, _ = devin_list_session_ids(WORK_DIR)
    gone = [v for v in victims if v not in ids_after]
    if gone:
      report('PASS', f'devin rm 删除生效（已删 {len(gone)}/{len(victims)}）')
    else:
      report('OBSERVE', 'devin rm 后会话仍在列表（locked/删除语义待查）')

    # --- 场景 4：噪音统计 ---
    report('OBSERVE', f'stderr 行数={len(acp.stderr_lines)} '
                      f'非 JSON 混入 stdout={sum(1 for line in acp.stderr_lines if line.startswith("[stdout"))}')

    return 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    for line in acp.stderr_lines[-10:]:
      print(f'  [stderr] {line}')
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
