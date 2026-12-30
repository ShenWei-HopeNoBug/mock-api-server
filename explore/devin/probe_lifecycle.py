# -*- coding: utf-8 -*-
# 探针 Q3/Q4/Q2a：会话生命周期
#   Q3  隔离性：同 workdir 两 ACP 会话上下文互不可见（fresh-per-event 前提）
#   Q4  连续性：loadSession/session/resume 能否恢复既有会话
#   Q2a 可见性：ACP 会话是否进 devin list（Desktop 可见性初判）
#
# 版本基线：devin 3000.17.27 探明
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import (
  WORK_DIR,
  devin_list_session_ids,
  do_initialize,
  preamble,
  report,
  spawn_acp,
)

from lib.agent_dispatch.acp_client import AcpError

# 记忆标记数字：隔离/续接判定用（避开常见数，防模型编造命中）
MARKER = '4261'

# 文本块 prompt 封装
def _text_prompt(text: str) -> dict:
  return {'prompt': [{'type': 'text', 'text': text}]}


def main() -> int:
  preamble('probe_lifecycle')
  failures = 0
  acp, collector = spawn_acp('lifecycle')
  try:
    init_result = do_initialize(acp)
    caps = init_result.get('agentCapabilities') or {}
    report('INFO', f"loadSession={caps.get('loadSession')} sessionCaps={init_result.get('agentCapabilities', {}).get('sessionCapabilities')}")

    ids_before, _ = devin_list_session_ids(WORK_DIR)

    # --- 会话 A：种记忆标记 ---
    session_a = (acp.request('session/new', {
      'cwd': WORK_DIR, 'mcpServers': [],
    }, timeout=30) or {}).get('sessionId', '')
    if not session_a:
      report('FAIL', 'session/new 未返回 sessionId')
      return 1
    report('PASS', f'会话 A 建立：{session_a}')

    collector.reset()
    t0 = time.monotonic()
    result_a = acp.request('session/prompt', {
      'sessionId': session_a,
      **_text_prompt(f'记住数字 {MARKER}，只回复 OK，不要别的内容。'),
    }, timeout=300)
    latency = time.monotonic() - t0
    report('OBSERVE', f'A 回合 stopReason={result_a.get("stopReason")} 延迟={latency:.1f}s '
                      f'update流={len(collector.update_kinds)} 条 回复={collector.text[:200]!r}')

    # --- 会话 B：隔离性验证（问 B 是否知道 A 里的数字） ---
    session_b = (acp.request('session/new', {
      'cwd': WORK_DIR, 'mcpServers': [],
    }, timeout=30) or {}).get('sessionId', '')
    report('PASS', f'会话 B 建立：{session_b}')

    collector.reset()
    acp.request('session/prompt', {
      'sessionId': session_b,
      **_text_prompt('我之前有没有给过你一个数字？有就说出数字，没有就回复「没有」。'),
    }, timeout=300)
    text_b = collector.text
    if MARKER in text_b:
      report('FAIL', f'隔离性破坏：B 知道 A 的标记（回复 {text_b[:200]!r}）')
      failures += 1
    else:
      report('PASS', f'隔离性成立：B 不知 A 上下文（回复 {text_b[:200]!r}）')

    # --- Q2a：devin list 可见性 ---
    ids_after, raw_list = devin_list_session_ids(WORK_DIR)
    new_ids = ids_after - ids_before
    seen_a = session_a in ids_after
    seen_b = session_b in ids_after
    if seen_a or seen_b:
      report('OBSERVE', f'ACP 会话进 devin list：A={seen_a} B={seen_b}（Desktop 可见→有锁风险也有观赏性）')
    else:
      report('OBSERVE', f'ACP 会话不进 devin list（新增 {len(new_ids)} 个其他 id；Desktop 不可见→无锁也无观赏性）')
      if not new_ids:
        report('INFO', f'list 原文截断：{raw_list[:300]!r}')

    # --- Q4：loadSession 连续性 ---
    if caps.get('loadSession'):
      collector.reset()
      try:
        acp.request('session/load', {
          'sessionId': session_a, 'cwd': WORK_DIR, 'mcpServers': [],
        }, timeout=60)
        acp.request('session/prompt', {
          'sessionId': session_a,
          **_text_prompt('我之前给你的数字是什么？直接报数字。'),
        }, timeout=300)
        if MARKER in collector.text:
          report('PASS', f'loadSession 连续性成立（回复 {collector.text[:200]!r}）')
        else:
          report('FAIL', f'loadSession 恢复了但上下文丢失（回复 {collector.text[:200]!r}）')
          failures += 1
      except AcpError as e:
        report('FAIL', f'session/load 报错：{e}')
        failures += 1
    else:
      report('SKIP', 'loadSession 能力未宣告，跳过连续性验证')

    # --- 顺手验证 session/fork（矩阵里的新原语，未宣告能力则报错也记录） ---
    try:
      forked = acp.request('session/fork', {
        'sessionId': session_a, 'cwd': WORK_DIR, 'mcpServers': [],
      }, timeout=30)
      report('OBSERVE', f'session/fork 可用：{forked}')
    except AcpError as e:
      report('OBSERVE', f'session/fork 不可用：{e}')

    report('INFO', f'会话留档供 Desktop 人工检视：A={session_a} B={session_b}')
    return 1 if failures else 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    for line in acp.stderr_lines:
      print(f'  [stderr] {line}')
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
