# -*- coding: utf-8 -*-
from config.default import (
  DEFAULT_AUTO_ADJUST_DOWNLOAD_TIMEOUT,
  DEFAULT_DOWNLOAD_CONNECT_TIMEOUT,
  DEFAULT_THROTTLE_STRATEGY,
)

# -------------------------------------------------------------
# APP系统文件工作目录
SYSTEM_DIR = r'./system'

# 桌宠模型目录：app 级全局目录（与 system 同级），用户自放 Live2D 模型，beta 功能
PETS_DIR = r'./pets'

# 历史记录问价路径
HISTORY_CONFIG_PATH = f'{SYSTEM_DIR}/history.json'

# 桌宠模型配置路径
PET_MODEL_CONFIG_PATH = f'{SYSTEM_DIR}/pet_model.json'

# -------------------------------------------------------------
# APP默认工作目录
DEFAULT_WORK_DIR = './server'

# 存放配置文件的目录
CONFIG_DIR = r'/config'
# 抓包配置文件路径
MITMPROXY_CONFIG_PATH = f'{CONFIG_DIR}/mitmproxy_config.json'
# 下载配置文件路径
DOWNLOAD_CONFIG_PATH = f'{CONFIG_DIR}/download_config.json'
# mock服务配置文件路径
MOCK_SERVER_CONFIG_PATH = f'{CONFIG_DIR}/mock_server_config.json'

# 存放数据文件的目录
DATA_DIR = r'/data'

# SQLite 数据库文件名
DB_FILE_NAME = 'mock.db'
# SQLite 数据库文件路径
DB_DATA_PATH = f'{DATA_DIR}/{DB_FILE_NAME}'
# watch 域配置库文件名（规则/sink/事件类型词表；独立于 mock.db 录制数据域）
CAPTURE_DB_FILE_NAME = 'capture.db'
# watch 域配置库文件路径（不进 WORK_FILE_DICT：DB 由 CaptureDB 首连自建，不靠 JSON 播种）
CAPTURE_DB_PATH = f'{DATA_DIR}/{CAPTURE_DB_FILE_NAME}'

# 静态资源目录
STATIC_DIR = r'/static'

# 下载目录
DOWNLOAD_DIR = r'/download'

# 导出目录
OUTPUT_DIR = r'/output'

# -------------------------------------------------------------
# 系统文件字典
SYSTEM_FILE_DICT = {
  "HISTORY_CONFIG": {
    "path": HISTORY_CONFIG_PATH,
    "default": {
      "work_dir": DEFAULT_WORK_DIR,  # app 工作目录
    }
  }
}

# 配置文件夹字典
WORK_DIR_DICT = {
  # 配置目录
  "CONFIG_DIR": {
    "path": CONFIG_DIR
  },
  # 数据目录
  "DATA_DIR": {
    "path": DATA_DIR
  },
  # 静态资源目录
  "STATIC_DIR": {
    "path": STATIC_DIR
  },
  # 下载目录
  "DOWNLOAD_DIR": {
    "path": DOWNLOAD_DIR
  },
  # 导出目录
  "OUTPUT_DIR": {
    "path": OUTPUT_DIR
  }
}

# 工作文件字典
WORK_FILE_DICT = {
  # ---------------------------------------------------
  # mitmproxy 抓包默认配置
  # include_path: 抓包链接要包含的文本内容
  # static_include_path: 抓包静态资源链接要包含的文本内容
  # ---------------------------------------------------
  "MITMPROXY_CONFIG": {
    "path": MITMPROXY_CONFIG_PATH,
    "default": {
      "include_path": ["www.baidu.com"],
      "static_include_path": [],
      "incremental_save": False,
      "flush_batch_size": 20,
      "managed_browser": False,
      "managed_browser_kind": "auto",
      "capture_record": True,
      "capture_watch": False,
      "agent_dispatch": {"enabled": False, "devin_path": ""}
    }
  },
  # ---------------------------------------------------
  # 下载配置
  # include_files: 要匹配的静态资源链接扩展名列表
  # download_timeout: 下载连接超时时间（s）
  # auto_adjust_timeout: 下载中是否自动调整连接超时时间
  # ---------------------------------------------------
  "DOWNLOAD_CONFIG": {
    "path": DOWNLOAD_CONFIG_PATH,
    "default": {
      "include_files": [".png", ".jpg", ".jpeg", ".gif", ".webp"],
      "download_timeout": DEFAULT_DOWNLOAD_CONNECT_TIMEOUT,
      "auto_adjust_timeout": DEFAULT_AUTO_ADJUST_DOWNLOAD_TIMEOUT,
      "download_proxy_list": [],
    }
  },
  # ---------------------------------------------------
  # mock 服务的配置
  # include_files: 启动服务后要动态替换的静态资源链接扩展名列表
  # static_match_route: 动态匹配静态资源请求的路由
  # ---------------------------------------------------
  "MOCK_SERVER_CONFIG": {
    "path": MOCK_SERVER_CONFIG_PATH,
    "default": {
      "include_files": [".png", ".jpg", ".jpeg", ".gif", ".webp"],
      "static_match_route": [],
      "throttle_strategy": DEFAULT_THROTTLE_STRATEGY,
    }
  }
}
