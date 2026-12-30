# -*- coding: utf-8 -*-
# 探针 Q6：MCP 挂载——被唤醒 agent 能否自带 mock 工具手
#   A 路径：devin 全局 mcp_config.json 已配 mock-api-server，验证空 mcpServers 会话是否天然可见
#   B 路径：session/new mcpServers 显式挂载（ACP 声明 mcpCapabilities http+sse）
#
# 版本基线：devin 3000.17.27 探明
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import (
  MOCK_MCP_URL,
  WORK_DIR,
  do_initialize,
  preamble,
  report,
  spawn_acp,
)

from lib.agent_dispatch.acp_client import AcpError

# mock 服务 /ping 探活路径（mcp_server.py 自带路由）
PING_URL = 'http://127.0.0.1:8765/ping'


def _text_prompt(text: str) -> dict:
  return {'prompt': [{'type': 'text', 'text': text}]}


# 单场景：建会话 → 让 agent 调 list_mock_apis → 判定工具调用痕迹与回答
def _try_mcp_session(acp, collector, mcp_servers: list, tag: str) -> bool:
  sid = (acp.request('session/new', {
    'cwd': WORK_DIR, 'mcpServers': mcp_servers,
  }, timeout=30) or {}).get('sessionId', '')
  report('INFO', f'{tag} 会话建立：{sid}')

  collector.reset()
  acp.request('session/prompt', {
    'sessionId': sid,
    **_text_prompt('调用 list_mock_apis 工具查询 mock 接口列表，只回复接口总数这一个数字，不要其他内容。'),
  }, timeout=300)
  tool_names = {
    (tc.get('title') or tc.get('name') or '') for tc in collector.tool_calls
  }
  hit_tool = any('mock' in n.lower() or 'list_mock' in n.lower() for n in tool_names)
  report('OBSERVE', f'{tag} 回复={collector.text[:200]!r} 观察到的工具调用={sorted(tool_names)}')
  if hit_tool and any(ch.isdigit() for ch in collector.text):
    report('PASS', f'{tag}：agent 真实调用 mock 工具并回报数字 → 抓手闭环成立')
    return True
  if hit_tool:
    report('OBSERVE', f'{tag}：工具调用了但回复未含数字，人工复核')
    return True
  return False


def main() -> int:
  preamble('probe_mcp')
  # 前置：mock MCP 服务需在跑（app 内启动 MCP 服务）
  try:
    with urllib.request.urlopen(PING_URL, timeout=5) as resp:
      report('INFO', f'mock MCP 探活 {PING_URL} → {resp.status} {resp.read()[:80]!r}')
  except Exception as e:
    report('SKIP', f'mock MCP 未在运行（{e}）——请先在 app 内启动 MCP 服务再跑本探针')
    return 2

  acp, collector = spawn_acp('mcp')
  try:
    init_result = do_initialize(acp)
    caps = init_result.get('agentCapabilities') or {}
    report('INFO', f"mcpCapabilities={caps.get('mcpCapabilities')}")

    # A 路径：空 mcpServers——验证全局 mcp_config.json 的 mock-api-server 是否天然可达
    if _try_mcp_session(acp, collector, [], 'A(全局配置)'):
      return 0
    report('OBSERVE', 'A 路径未命中 → 试 B 路径显式挂载')

    # B 路径：session/new mcpServers 显式挂 streamable-http
    mcp_servers = [{
      'name': 'mock-api-server',
      'type': 'http',
      'url': MOCK_MCP_URL,
      'headers': [],
    }]
    try:
      if _try_mcp_session(acp, collector, mcp_servers, 'B(显式挂载)'):
        return 0
      report('FAIL', 'B 路径也未命中（查 transcript 中 mcpServers 装载日志）')
      return 1
    except AcpError as e:
      report('FAIL', f'B 路径 session/new 报错：{e}')
      return 1
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    for line in acp.stderr_lines[-15:]:
      print(f'  [stderr] {line}')
    acp.close()


if __name__ == '__main__':
  sys.exit(main())
