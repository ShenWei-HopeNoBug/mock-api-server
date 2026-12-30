# -*- coding: utf-8 -*-
# 探针 Q5：权限模型
#   agent 调工具时是否回 session/request_permission；程序化 auto-approve 是否走通
#   （无人值守投递的硬前提：不能卡在等批准上）
#
# 版本基线：devin 3000.17.27 探明
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import WORK_DIR, do_initialize, preamble, report, spawn_acp

from lib.agent_dispatch.acp_client import AcpError


def _text_prompt(text: str) -> dict:
  return {'prompt': [{'type': 'text', 'text': text}]}


def main() -> int:
  preamble('probe_permission')
  acp, collector = spawn_acp('permission')
  try:
    do_initialize(acp)
    sid = (acp.request('session/new', {
      'cwd': WORK_DIR, 'mcpServers': [],
    }, timeout=30) or {}).get('sessionId', '')
    report('INFO', f'会话建立：{sid}')

    collector.reset()
    t0 = time.monotonic()
    result = acp.request('session/prompt', {
      'sessionId': sid,
      **_text_prompt('使用终端执行命令 echo ACP_TOOL_OK，并把该命令的输出原文告诉我。'),
    }, timeout=300)
    latency = time.monotonic() - t0

    report('OBSERVE', f'工具回合 stopReason={result.get("stopReason")} 延迟={latency:.1f}s '
                      f'权限请求数={collector.permission_count} '
                      f'tool_call 通知数={len(collector.tool_calls)}')
    if 'ACP_TOOL_OK' in collector.text:
      report('PASS', f'工具调用成功且输出回传（回复 {collector.text[:200]!r}）')
    else:
      report('OBSERVE', f'输出未见 ACP_TOOL_OK（回复 {collector.text[:300]!r}）')

    if collector.permission_count == 0:
      report('OBSERVE', 'agent 未发权限请求即执行（autonomous 语义/工具自带权限）→ 无人值守天然通')
    else:
      report('PASS', f'走 session/request_permission 协议 + auto-approve 应答（{collector.permission_count} 次）')
    return 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    for line in acp.stderr_lines[-15:]:
      print(f'  [stderr] {line}')
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
