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
  type: str  # 执行体类型 'devin_cli'
  enabled: bool  # sink 启用开关（存储位 agent_sink.enabled；装配侧过滤不实例化；写入缺省=停用，见 upsert_sink COALESCE）
  session_id: str  # 目标 Devin 本地会话 id（须 Desktop 亲生；CLI 自建的 Desktop 打不开）
  workdir: str  # spawn cwd = 会话工作目录 = agent 作业目录
  retry_seconds: Union[int, float]  # session_locked 退避重试间隔（秒），默认 120
  queue_cap: int  # 驻留队列上限（条），满则丢最旧，默认 50


class DevinAcpSinkConfig(TypedDict, total=False):
  """
  devin_acp sink 配置（单个 sink）

  来源为 capture.db agent_sink(+agent_sink_devin_acp) 表。
  """
  type: str  # 执行体类型 'devin_acp'
  enabled: bool  # 同 devin_cli
  session_id: str  # 目标会话 id；空 = 每抓包轮次 session/new 自建（仅内存），非空 = 每轮 session/load 领养
  workdir: str  # spawn cwd = session/new·load 的 cwd = agent 作业目录
  retry_seconds: Union[int, float]  # -32015 驻留退避重试间隔（秒），默认 60
  queue_cap: int  # 驻留队列上限（条），默认 50
  prompt_timeout: Union[int, float]  # 单回合超时（秒）→ session/cancel，默认 300


# sink 配置并集：list_sinks/get_sink/upsert_sink 的传输契约（type 判别列分派子表字段）
AgentSinkConfig = Union[DevinCliSinkConfig, DevinAcpSinkConfig]
