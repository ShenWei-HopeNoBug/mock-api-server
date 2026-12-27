# -*- coding: utf-8 -*-
"""
watch 事件 agent 投递（sinks）相关的类型定义
"""
from typing import TypedDict, Union


class DevinCliSinkConfig(TypedDict, total=False):
  """
  devin_cli sink 配置（单个 sink）

  来源为 capture.db agent_sink(+agent_sink_devin_cli) 表，
  CaptureDB.list_sinks 读出 code → config 字典（键即 code）。
  """
  type: str  # 执行体类型，当前仅 'devin_cli'
  enabled: bool  # sink 启用开关（存储位 agent_sink.enabled；装配侧过滤不实例化；写入缺省=停用，见 upsert_sink COALESCE）
  session_id: str  # 目标 Devin 本地会话 id（须 Desktop 亲生；CLI 自建的 Desktop 打不开）
  workdir: str  # spawn cwd = 会话工作目录 = agent 作业目录
  devin_path: str  # devin 可执行文件绝对路径；空 = 自动探测（PATH → 常见安装位）
  retry_seconds: Union[int, float]  # session_locked 退避重试间隔（秒），默认 120
  queue_cap: int  # 驻留队列上限（条），满则丢最旧，默认 50
