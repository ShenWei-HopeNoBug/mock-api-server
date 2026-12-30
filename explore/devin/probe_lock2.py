# -*- coding: utf-8 -*-
# 探针 2 批（全自动）：锁释放时机 / -r 反向锁 / 跨目录寻址 / session/delete / v2 协商 / 大 payload
#
#   S1  ACP 持锁释放时机：acp 建会话→杀进程→轮询锁文件→释放后 -r 确认
#   S2  session/delete：ACP 原生删除是否存在（-32601 也是答案）
#   S3  ACP v2 协商：initialize 报 protocolVersion=2 看回落/拒绝
#   S4  -r 反向锁：devin -r 持锁期间 ACP prompt 表现；杀 -r 后测 CLI 锁释放
#   S5  -r 跨 workdir 寻址：错误 cwd 下 devin -r 能否找到会话
#   S6  大 payload：10KB/100KB/1MB prompt 梯度（stdin JSON-RPC 无 argv 上限，测实现层上限）
#
# 版本基线：devin 3000.17.27 探明
import os
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from probe_common import (
  DEVIN_EXE,
  WORK_DIR,
  devin_list_session_ids,
  do_initialize,
  preamble,
  report,
  run_devin,
  spawn_acp,
)

from lib.agent_dispatch.acp_client import AcpError

# devin 会话锁目录（%APPDATA%/devin/cli/session_locks/<id>.lock）
LOCKS_DIR = os.path.join(os.environ.get('APPDATA', ''), 'devin', 'cli', 'session_locks')
# 锁释放探测：锁文件是 PID 文件，进程死后残留≠锁有效（S4a/S5 已证明）——
# 判定以 devin -r 实际探活为准，按密→疏时刻表打点，20min 封顶
_PROBE_SCHEDULE = [10, 30, 60, 120, 240, 420, 660, 900, 1140]  # 秒
POLL_CAP = 20 * 60

_cleanup_sids = []
_poll_threads = []


def _start_poll(sid: str, desc: str) -> None:
  t = threading.Thread(target=_poll_release, args=(sid, desc), daemon=True)
  t.start()
  _poll_threads.append(t)


def _text_prompt(text: str) -> dict:
  return {'prompt': [{'type': 'text', 'text': text}]}


def _new_session(acp) -> str:
  return (acp.request('session/new', {
    'cwd': WORK_DIR, 'mcpServers': [],
  }, timeout=30) or {}).get('sessionId', '')


def _lock_path(sid: str) -> str:
  return os.path.join(LOCKS_DIR, f'{sid}.lock')


def _dump_lockfile(sid: str, tag: str) -> None:
  path = _lock_path(sid)
  if os.path.exists(path):
    try:
      with open(path, 'r', encoding='utf-8', errors='replace') as fl:
        content = fl.read(300)
      report('INFO', f'{tag} | 锁文件存在 mtime={time.ctime(os.path.getmtime(path))} 内容={content!r}')
    except OSError as e:
      report('INFO', f'{tag} | 锁文件存在但读失败：{e}')
  else:
    report('INFO', f'{tag} | 无锁文件')


def _cli_unlocked_probe(sid: str) -> str:
  """单次 devin -r 探测锁态：返回 'unlocked'/'locked'/其他描述"""
  code, out = run_devin(
    ['--respect-workspace-trust', 'false', '-r', sid, '-p', '回 OK'],
    cwd=WORK_DIR, timeout=120)
  if 'session_locked' in out:
    return 'locked'
  return f'unlocked(exit={code})'


# 锁释放轮询线程：按时刻表发 -r 探活（失败快返回），锁文件消失只记时间点
def _poll_release(sid: str, desc: str) -> None:
  lockpath = _lock_path(sid)
  t0 = time.monotonic()
  file_gone = False
  probes = list(_PROBE_SCHEDULE)
  while True:
    elapsed = time.monotonic() - t0
    if elapsed > POLL_CAP:
      report('OBSERVE', f'{desc} | {POLL_CAP}s 内未解锁 → 长驻锁语义')
      return
    if not file_gone and not os.path.exists(lockpath):
      file_gone = True
      report('INFO', f'{desc} | 锁文件 {elapsed:.0f}s 消失')
    if probes and elapsed >= probes[0]:
      probes.pop(0)
      verdict = _cli_unlocked_probe(sid)
      if verdict == 'locked':
        report('INFO', f'{desc} | {elapsed:.0f}s -r 仍被拒（session_locked）')
      else:
        file_state = '仍在（残留文件不挡事=PID 活性判定）' if os.path.exists(lockpath) else '已消失'
        report('PASS', f'{desc} | {elapsed:.0f}s 后 -r 解锁：{verdict}（锁文件{file_state}）')
        return
    time.sleep(5)


def scene_acp_release() -> None:
  """S1：ACP 进程持锁 → 杀进程 → 测释放时机（后台先跑，释放可能要分钟级）"""
  acp_hold, _ = spawn_acp('lock2-hold')
  do_initialize(acp_hold)
  sid = _new_session(acp_hold)
  _cleanup_sids.append(sid)
  report('INFO', f'S1 持锁会话：{sid}（acp 进程将强杀）')
  _dump_lockfile(sid, 'S1')
  acp_hold.close()  # terminate→kill，模拟 sink 崩溃
  _dump_lockfile(sid, 'S1-kill 后')
  _start_poll(sid, 'S1 ACP持锁')


def scene_session_delete(acp) -> None:
  """S2：session/delete ACP 原生删除"""
  sid = _new_session(acp)
  _cleanup_sids.append(sid)
  try:
    res = acp.request('session/delete', {'sessionId': sid}, timeout=15)
    ids, _ = devin_list_session_ids(WORK_DIR)
    gone = sid not in ids
    report('PASS' if gone else 'OBSERVE',
           f'S2 session/delete 返回 {res!r} → devin list 中{"已消失" if gone else "仍在"}')
  except AcpError as e:
    report('OBSERVE', f'S2 session/delete：[{e.code}] {e.message} → GC 仍走 devin rm')


def scene_v2() -> None:
  """S3：protocolVersion=2 协商"""
  acp2, _ = spawn_acp('lock2-v2')
  try:
    res = acp2.request('initialize', {
      'protocolVersion': 2,
      'clientCapabilities': {'fs': {'readTextFile': True, 'writeTextFile': True}, 'terminal': False},
      'clientInfo': {'name': 'mas-acp-probe', 'version': '0.1.0'},
    }, timeout=30)
    report('OBSERVE', f'S3 v2 协商成功 → 返回 protocolVersion={res.get("protocolVersion")} '
                      f'agentInfo={res.get("agentInfo")}')
  except AcpError as e:
    report('OBSERVE', f'S3 v2 协商被拒：[{e.code}] {e.message}（devin 仅 v1）')
  finally:
    acp2.close()


def scene_cli_session() -> str:
  """S4a：devin -p 建独立会话（无 ACP 持有方），供 -r 反向锁/跨目录测试"""
  before, _ = devin_list_session_ids(WORK_DIR)
  code, out = run_devin(
    ['--respect-workspace-trust', 'false', '-p', '请只回复 INIT_OK'],
    cwd=WORK_DIR, timeout=180)
  after, _ = devin_list_session_ids(WORK_DIR)
  new_ids = sorted(after - before)
  if not new_ids:
    report('WARN', f'S4a devin -p 建会话失败 exit={code}：{out.strip()[:140]!r}')
    return ''
  sid = new_ids[0]
  _cleanup_sids.append(sid)
  report('INFO', f'S4a CLI 建会话：{sid}（devin -p 退出后锁态见下）')
  _dump_lockfile(sid, 'S4a')
  return sid


def scene_cross_workdir(sid: str) -> None:
  """S5：错误 cwd 下 devin -r —— 寻址按 cwd 还是全局 id"""
  foreign = tempfile.mkdtemp(prefix='devin-foreign-')
  code, out = run_devin(
    ['--respect-workspace-trust', 'false', '-r', sid, '-p', '回 OK'],
    cwd=foreign, timeout=120)
  head = out.strip()[:160] if out else ''
  if 'session_locked' in out:
    report('PASS', f'S5 跨目录 -r：寻址成功但锁拒（-r 不受 cwd 过滤）| {head!r}')
  elif code != 0:
    report('OBSERVE', f'S5 跨目录 -r：exit={code}（疑寻址失败→workdir 是寻址键）| {head!r}')
  else:
    report('OBSERVE', f'S5 跨目录 -r：成功执行（寻址与注入均跨目录）| {head!r}')


def scene_reverse_lock(acp, sid: str) -> None:
  """S4b：devin -r 持锁期间 ACP prompt 表现；杀 -r 测 CLI 锁释放"""
  proc = subprocess.Popen(
    [DEVIN_EXE, '--respect-workspace-trust', 'false', '-r', sid, '-p',
     '写一篇 800 字以上的散文，主题随意。'],
    cwd=WORK_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    text=True, encoding='utf-8', errors='replace',
  )
  time.sleep(8)  # 等 -r 加载会话持锁
  _dump_lockfile(sid, 'S4b -r 运行中')
  if proc.poll() is not None:
    out = proc.stdout.read() if proc.stdout else ''
    report('OBSERVE', f'S4b -r 提前退出 exit={proc.returncode}（锁未持住/寻址失败）| {out.strip()[:160]!r}')
    _start_poll(sid, 'S4b CLI')
    return
  try:
    res = acp.request('session/prompt', {
      'sessionId': sid, **_text_prompt('请只回复 REVERSE_OK'),
    }, timeout=30)
    report('OBSERVE', f'S4b -r 持锁中 ACP prompt 成功：stopReason={res.get("stopReason")}（锁不对称？）')
  except AcpError as e:
    report('PASS', f'S4b -r 持锁中 ACP prompt 被拒：[{e.code}] {e.message}（锁双向互斥）')
  except TimeoutError:
    report('OBSERVE', 'S4b -r 持锁中 ACP prompt 30s 未返回（排队语义而非拒绝？）')
    acp.notify('session/cancel', {'sessionId': sid})
  proc.kill()
  proc.communicate(timeout=10)
  # 内联测 CLI 锁释放（+10/+40/+100s -r 探活），释放后 ACP load+prompt 消歧
  # ——顺序不能反：我们的 load 自己会拿锁，先做会污染 -r 测量
  released = False
  for probe_at, wait in ((10, 10), (40, 30), (100, 60)):
    time.sleep(wait)
    verdict = _cli_unlocked_probe(sid)
    if verdict != 'locked':
      released = True
      report('PASS', f'S4b CLI 锁释放 <={probe_at}s：{verdict}')
      break
    report('INFO', f'S4b | +{probe_at}s -r 仍被拒')
  if released:
    _acp_disambiguate(acp, sid)
  else:
    report('OBSERVE', 'S4b | -r 锁 >100s 未释 → 后台轮询接管')
    _start_poll(sid, 'S4b CLI')
    _acp_disambiguate(acp, sid)  # 重试一次：若仍拒则证实锁仍在（不污染轮询）


# 消歧 -32016：锁释放后 session/load + prompt——load 失败=ACP 碰不了外部会话（关键结论）
def _acp_disambiguate(acp, sid: str) -> None:
  try:
    acp.request('session/load', {
      'sessionId': sid, 'cwd': WORK_DIR, 'mcpServers': [],
    }, timeout=30)
  except AcpError as e:
    report('OBSERVE', f'S4c 释放后 session/load：[{e.code}] {e.message} '
                      '→ ACP 进程只能触达自建会话，pinned-sink 必须吃自建会话')
    return
  try:
    res = acp.request('session/prompt', {
      'sessionId': sid, **_text_prompt('请只回复 POST_LOCK_OK'),
    }, timeout=90)
    report('PASS', f'S4c 释放后 load+prompt 成功 → -32016 系锁拒语义 '
                   f'(stopReason={res.get("stopReason")})')
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('OBSERVE', f'S4c load 成功但 prompt 失败：{e}')


def scene_large_payload(acp, sid: str) -> None:
  """S6：prompt 体积梯度"""
  for kb in (10, 100, 1024):
    text = 'x' * (kb * 1024) + '\n\n以上忽略，请只回复 SIZE_OK'
    t0 = time.monotonic()
    try:
      res = acp.request('session/prompt', {'sessionId': sid, **_text_prompt(text)}, timeout=180)
      report('OBSERVE', f'S6 {kb}KB prompt：成功 {time.monotonic()-t0:.1f}s '
                        f'stopReason={res.get("stopReason")}')
    except (AcpError, TimeoutError, RuntimeError) as e:
      report('OBSERVE', f'S6 {kb}KB prompt：失败 {time.monotonic()-t0:.1f}s → {e}')
      break  # 到上限即停


def main() -> int:
  preamble('probe_lock2')
  if not os.path.isdir(LOCKS_DIR):
    report('WARN', f'锁目录不存在：{LOCKS_DIR}（锁文件观测失效，-r 确认仍可用）')
  acp, _collector = spawn_acp('lock2-main')
  try:
    do_initialize(acp)
    scene_acp_release()                    # S1 先踢后台（释放耗时最长）
    scene_session_delete(acp)              # S2
    scene_v2()                             # S3
    sid_lock = scene_cli_session()         # S4a
    if sid_lock:
      scene_cross_workdir(sid_lock)        # S5
      scene_reverse_lock(acp, sid_lock)    # S4b
    sid_main = _new_session(acp)           # S6 专用会话（避开 sid_lock 的锁残留）
    _cleanup_sids.append(sid_main)
    scene_large_payload(acp, sid_main)     # S6
    # 主场景完毕：等后台锁释放轮询跑完再进 finally（提前 rm 会杀掉测量对象）
    report('INFO', '主场景完毕，等后台锁释放轮询（最长 20min）')
    for t in _poll_threads:
      t.join()
    return 0
  except (AcpError, TimeoutError, RuntimeError) as e:
    report('FAIL', f'探针异常：{e}')
    return 1
  finally:
    acp.close()
    for sid in _cleanup_sids:
      code, out = run_devin(['rm', '--force', sid], cwd=WORK_DIR, timeout=30)
      report('INFO', f'GC rm {sid}：exit={code} {out.strip().splitlines()[-1] if out.strip() else ""}')


if __name__ == '__main__':
  sys.exit(main())
