# -*- coding: utf-8 -*-
"""
watch 事件 agent 投递（sinks）相关的类型定义
"""
from typing import TypedDict, Union


class DevinCliSinkConfig(TypedDict, total=False):
  """
  devin_cli sink 配置（单个具名 sink）

  v1 来源为 lib/agent_dispatch/config.py BUILTIN_AGENT_SINKS 内置常量；
  外置 agent_sinks.json 为后续迭代，结构届时不变仅来源替换。
  """
  type: str  # 执行体类型，当前仅 'devin_cli'
  session_id: str  # 目标 Devin 本地会话 id（须 Desktop 亲生；CLI 自建的 Desktop 打不开）
  workdir: str  # spawn cwd = 会话工作目录 = agent 作业目录
  devin_path: str  # devin 可执行文件绝对路径；空 = 自动探测（PATH → 常见安装位）
  retry_seconds: Union[int, float]  # session_locked 退避重试间隔（秒），默认 120
  queue_cap: int  # 驻留队列上限（条），满则丢最旧，默认 50
