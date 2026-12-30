# -*- coding: utf-8 -*-
# 探针 Q1：ACP 握手与能力面
# 验证 initialize 协商、agentCapabilities 内容、authMethods 流程
#
# 版本基线：devin 3000.17.27 探明
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import WORK_DIR, preamble, report, transcript_path

from lib.agent_dispatch.acp_client import AcpError, AcpProcess


def main() -> int:
  preamble('probe_capabilities')
  acp = AcpProcess(
    devin_exe=os.environ.get('DEVIN_EXE', r'B:\Windsurf\resources\app\extensions\windsurf\devin\bin\devin.exe'),
    transcript_path=transcript_path('capabilities'),
    cwd=WORK_DIR,
  )
  try:
    acp.start()
    result = acp.request('initialize', {
      'protocolVersion': 1,
      'clientCapabilities': {
        'fs': {'readTextFile': True, 'writeTextFile': True},
        'terminal': False,
      },
      'clientInfo': {'name': 'mas-acp-probe', 'version': '0.1.0'},
    }, timeout=30)
    report('PASS', f'initialize 协商通过：{json.dumps(result, ensure_ascii=False)}')

    negotiated = result.get('protocolVersion')
    if negotiated != 1:
      report('WARN', f'协商版本 {negotiated} ≠ 1（探针按 v1 语义继续，注意 v2 差异）')
    caps = result.get('agentCapabilities') or {}
    report('OBSERVE', f'loadSession={caps.get("loadSession")} promptCapabilities={caps.get("promptCapabilities")} '
                      f'mcpCapabilities={caps.get("mcpCapabilities")}')
    auth_methods = result.get('authMethods') or []
    if auth_methods:
      method_id = (auth_methods[0] or {}).get('id') or ''
      report('OBSERVE', f'authMethods={[m.get("id") for m in auth_methods]}（试第一个 {method_id}）')
      try:
        acp.request('authenticate', {'methodId': method_id}, timeout=30)
        report('PASS', 'authenticate 通过')
      except AcpError as e:
        report('WARN', f'authenticate 失败（已登录态可能免 auth）：{e}')
    else:
      report('OBSERVE', 'authMethods 为空：无 auth 流程')
    return 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'握手失败：{e}')
    return 1
  finally:
    for line in acp.stderr_lines:
      print(f'  [stderr] {line}')
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
