# -*- coding: utf-8 -*-
import os

import pytest

import app_env
from lib import webview_lib
from lib.webview_lib import resolve_webview_url

PAGE_PATH = '/apps/dataManager/index.html'
ROUTE = '#/outputManager'
# 与 app_env.WEBVIEW_BASE_URL_TEMPLATE 默认值同值；测试内自持有，不受本机配置改动影响
PROD_TEMPLATE = 'http://127.0.0.1:{port}/static/web-v3'
DEV_TEMPLATE = 'http://localhost:3000'


def _running_data(port: int = 5050):
  return {'success': True, 'port': port}


def _server_up(monkeypatch):
  monkeypatch.setattr(webview_lib, 'is_app_server_running', lambda _data: True)


def _server_down(monkeypatch):
  monkeypatch.setattr(webview_lib, 'is_app_server_running', lambda _data: False)


def _template(monkeypatch, value: str):
  monkeypatch.setattr(app_env, 'WEBVIEW_BASE_URL_TEMPLATE', value)


def _expected_file_path() -> str:
  return os.path.abspath(f'./appServer/static/web-v3{PAGE_PATH}')


def test_dev_template_bypasses_app_server(monkeypatch):
  # 模板无 {port}：不探测 APP_SERVER，直拼 page_path + route
  calls = []
  monkeypatch.setattr(webview_lib, 'is_app_server_running', lambda data: calls.append(data) or True)
  _template(monkeypatch, DEV_TEMPLATE)

  url = resolve_webview_url(PAGE_PATH, ROUTE, _running_data())

  assert url.toString() == 'http://localhost:3000/apps/dataManager/index.html#/outputManager'
  assert calls == []


def test_prod_template_with_running_server(monkeypatch):
  # {port} 替换为 APP_SERVER 实际端口（5050 起自动扫描，非固定值）
  _template(monkeypatch, PROD_TEMPLATE)
  _server_up(monkeypatch)

  url = resolve_webview_url(PAGE_PATH, ROUTE, _running_data(port=5051))

  assert url.toString() == 'http://127.0.0.1:5051/static/web-v3/apps/dataManager/index.html#/outputManager'


def test_prod_template_without_server_falls_back_to_file(monkeypatch):
  _template(monkeypatch, PROD_TEMPLATE)
  _server_down(monkeypatch)

  url = resolve_webview_url(PAGE_PATH, ROUTE, None)

  assert url.isLocalFile()
  # QUrl.toLocalFile() 返回正斜杠路径，normpath 统一分隔符后比对
  assert os.path.normpath(url.toLocalFile()) == _expected_file_path()
  # lstrip('#') 只去 # 留 /，fragment 为 /outputManager（与原内联实现一致）
  assert url.fragment() == '/outputManager'


def test_port_template_with_server_down_falls_back_to_file(monkeypatch):
  # 自定义含 {port} 模板但 APP_SERVER 未运行：沿用离线兜底语义
  _template(monkeypatch, 'http://127.0.0.1:{port}/foo')
  _server_down(monkeypatch)

  url = resolve_webview_url(PAGE_PATH, ROUTE, _running_data())

  assert url.isLocalFile()
  assert url.fragment() == '/outputManager'


def test_port_template_with_server_up(monkeypatch):
  _template(monkeypatch, 'http://127.0.0.1:{port}/foo')
  _server_up(monkeypatch)

  url = resolve_webview_url(PAGE_PATH, ROUTE, _running_data(port=5052))

  assert url.toString() == 'http://127.0.0.1:5052/foo/apps/dataManager/index.html#/outputManager'


def test_template_trailing_slash_normalized(monkeypatch):
  # 尾斜杠归一化，不产生双斜杠
  _template(monkeypatch, 'http://localhost:3000/')

  url = resolve_webview_url(PAGE_PATH, ROUTE, _running_data())

  assert url.toString() == 'http://localhost:3000/apps/dataManager/index.html#/outputManager'


@pytest.mark.parametrize('route', ['#/outputManager', '#/downloadProxy'])
def test_fragment_variants(monkeypatch, route):
  _template(monkeypatch, DEV_TEMPLATE)

  url = resolve_webview_url(PAGE_PATH, route, None)

  assert url.toString().endswith(route)
