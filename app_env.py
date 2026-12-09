# -*- coding: utf-8 -*-
import os
import sys

# 构建配置由 build.py 在打包时生成 _build_config.py 模块，
# 编译进每个 exe 的 PYZ 中，实现同目录下多个 exe 各自独立配置。
# 开发模式下 _build_config.py 不存在，走默认值。
try:
  from _build_config import MCP_LOG, MITMPROXY_LOG, VERSION
except ImportError:
  MITMPROXY_LOG = True
  MCP_LOG = True
  # 开发模式下版本号与窗口标题口径一致，取自 pyproject.toml
  from config.globals import version
  VERSION = version


def _resource_path(relative: str) -> str:
  """返回资源文件绝对路径，兼容开发模式与 PyInstaller 打包模式"""
  if getattr(sys, 'frozen', False):
    base = sys._MEIPASS
  else:
    base = os.path.dirname(os.path.abspath(__file__))
  return os.path.join(base, relative)


# 应用图标路径
APP_ICON = _resource_path('assets/app.ico')

# webview 页面 base url 模板：{port} 运行时替换为 APP_SERVER 实际端口（5050 起自动扫描）。
# 跨项目调试改为 'http://localhost:3000'（web-v3 vite dev server）即指向 dev 产物；
# 纯常量构建期固化、无运行时注入面；调试改动是单行 diff，提交前注意还原。
WEBVIEW_BASE_URL_TEMPLATE = 'http://127.0.0.1:{port}/static/web-v3'
# WEBVIEW_BASE_URL_TEMPLATE = 'http://localhost:3000'

# MCP agent 文档 base url 模板：{port} 运行时替换为 APP_SERVER 实际端口。
# 文档源入库于 appServer/static/docs/mcp/，由 APP_SERVER 静态路由提供访问。
MCP_DOCS_BASE_URL_TEMPLATE = 'http://127.0.0.1:{port}/static/docs/mcp'
