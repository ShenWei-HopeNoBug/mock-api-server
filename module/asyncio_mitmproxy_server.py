# -*- coding: utf-8 -*-
import asyncio
from multiprocessing import Process
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Event as EventType
from typing import Optional

from mitmproxy.options import Options
from mitmproxy.tools.dump import DumpMaster

from app_types.mitmproxy_types import MitmproxyRunConfig
from lib.logger_lib import CATCH_LOGGER, configure_logging, get_log_queue
from module.request_catch import RequestRecorder


# 轮询停止信号的后台任务
async def _stop_signal_watcher(stop_event: EventType, master: DumpMaster) -> None:
  """每 0.5s 检查 stop_event，检测到后调用 master.shutdown() 优雅关闭"""
  while not stop_event.is_set():
    await asyncio.sleep(0.5)
  CATCH_LOGGER.info('收到停止信号，正在关闭 mitmproxy 服务...')
  master.shutdown()


# 启动抓包服务task
async def mitmproxy_task(
    mitmproxy_config: MitmproxyRunConfig,
    ready_event: Optional[EventType] = None,
    stop_event: Optional[EventType] = None,
    event_queue: Optional[Queue] = None,
) -> None:
  """配置 mitmproxy 参数与启动"""
  CATCH_LOGGER.info(f'mitmproxy_config: {mitmproxy_config}')
  host = mitmproxy_config.get('host', '0.0.0.0')
  port = mitmproxy_config.get('port', 8080)
  work_dir = mitmproxy_config.get('work_dir', '.')
  mitmproxy_log = mitmproxy_config.get('mitmproxy_log', False)
  options = Options(listen_host=host, listen_port=port)
  request_recorder = RequestRecorder(
    work_dir=work_dir,
    stop_event=stop_event,
    ready_event=ready_event,
    session_id=mitmproxy_config.get('session_id') or '',
    event_queue=event_queue,
    capture_rules=mitmproxy_config.get('capture_rules'),
  )
  addons = [request_recorder]

  # 创建 DumpMaster 实例
  master = DumpMaster(options, with_termlog=mitmproxy_log, with_dumper=mitmproxy_log)
  master.addons.add(*addons)
  # 把 master 实例挂在脚本实例上，用于内部条件触发关闭 master 服务
  request_recorder.mitmproxy_master = master

  CATCH_LOGGER.info('启动 mitmproxy 主循环...')

  # 启动停止信号轮询任务
  watcher_task: Optional[asyncio.Task] = None
  if stop_event is not None:
    watcher_task = asyncio.ensure_future(_stop_signal_watcher(stop_event, master))

  try:
    # 启动 mitmproxy 主循环
    await master.run()
  except Exception as e:
    CATCH_LOGGER.error(f'mitmproxy_task: 启动抓包服务失败！{e}')
    raise
  finally:
    if watcher_task is not None and not watcher_task.done():
      watcher_task.cancel()
    CATCH_LOGGER.info('mitmproxy 主循环结束！')


# 启动抓包服务
def run_mitmproxy(
    share_dict: MitmproxyRunConfig,
    ready_event: Optional[EventType] = None,
    stop_event: Optional[EventType] = None,
    log_queue: Optional[Queue] = None,
    event_queue: Optional[Queue] = None,
) -> None:
  """运行 mitmproxy"""
  try:
    configure_logging('child', log_queue)
  except Exception:
    pass  # 日志通道初始化失败不拖死服务进程
  loop = asyncio.new_event_loop()
  asyncio.set_event_loop(loop)
  try:
    loop.run_until_complete(mitmproxy_task(
      mitmproxy_config=share_dict,
      ready_event=ready_event,
      stop_event=stop_event,
      event_queue=event_queue,
    ))
  except BaseException as e:
    # SystemExit（端口绑定失败经 errorcheck 退出）与 Exception 一并记录后原样抛出
    CATCH_LOGGER.error(f'mitmproxy 子进程退出：{type(e).__name__} {e}', exc_info=True)
    raise
  finally:
    loop.close()


def start_mitmproxy(
    share_dict: MitmproxyRunConfig,
    stop_event: Optional[EventType] = None,
    ready_event: Optional[EventType] = None,
    event_queue: Optional[Queue] = None
) -> Process:
  """启动 mitmproxy"""
  CATCH_LOGGER.info("Start Mitmproxy")
  mitmproxy_process = Process(
    target=run_mitmproxy, args=(share_dict, ready_event, stop_event, get_log_queue(), event_queue),
    name='mitmproxy', daemon=True,
  )
  mitmproxy_process.start()
  CATCH_LOGGER.info("Mitmproxy is running")
  return mitmproxy_process
