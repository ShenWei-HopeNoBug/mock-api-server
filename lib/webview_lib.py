# -*- coding: utf-8 -*-
import math
import os
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPaintEvent, QPen, QShortcut
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

import app_env
from app_types.app_gui_types import AppServerRunningData
from config.theme import c, qc
from lib.app_lib import is_app_server_running
from lib.logger_lib import APP_LOGGER


class SpinnerWidget(QWidget):
  """旋转圆环 loading 动画，纯 QPainter 绘制，无需外部资源"""

  def __init__(self, parent: Optional[QWidget] = None, size: int = 44, color: QColor = qc('SPINNER')) -> None:
    """初始化旋转圆环
    :param parent: 父组件
    :param size: 控件固定尺寸（正方形，像素）
    :param color: 前景旋转弧颜色
    """
    super().__init__(parent)
    self._size: int = size
    self._color: QColor = color
    self._angle: int = 0
    self.setFixedSize(size, size)
    # 定时器驱动旋转，每 40ms 触发一次 _on_tick
    self._timer: QTimer = QTimer(self)
    self._timer.timeout.connect(self._on_tick)

  def start(self) -> None:
    """启动旋转动画"""
    self._timer.start(40)

  def stop(self) -> None:
    """停止旋转动画"""
    self._timer.stop()

  def _on_tick(self) -> None:
    """定时器槽函数：每次递增 12° 并触发重绘，360° 取模实现循环"""
    self._angle = (self._angle + 12) % 360
    self.update()

  def paintEvent(self, _event: QPaintEvent) -> None:
    """绘制圆环：先画完整背景灰环，再叠加前景旋转弧
    Qt drawArc 角度单位为 1/16 度，故需乘以 16
    """
    painter = QPainter(self)
    painter.setRenderHint(QPainter.Antialiasing)
    margin = 4
    rect = self.rect().adjusted(margin, margin, -margin, -margin)
    # 背景灰环（完整 360°）
    painter.setPen(QPen(qc('SPINNER_TRACK'), 4, Qt.SolidLine, Qt.RoundCap))
    painter.drawArc(rect, 0, 360 * 16)
    # 前景旋转弧（约 110°），起始角度随 _angle 变化产生旋转效果
    painter.setPen(QPen(self._color, 4, Qt.SolidLine, Qt.RoundCap))
    painter.drawArc(rect, -self._angle * 16, 110 * 16)
    painter.end()


class WebLoadingWidget(QWidget):
  """webview 加载中占位组件：居中旋转圆环 + 文案"""

  def __init__(self, parent: Optional[QWidget] = None, text: str = '加载中…') -> None:
    super().__init__(parent)
    self.setStyleSheet(f'background-color: {c("LOADING_BG")};')
    layout = QVBoxLayout(self)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(16)
    layout.setAlignment(Qt.AlignCenter)
    self._spinner: SpinnerWidget = SpinnerWidget(self)
    self._spinner.start()
    tip: QLabel = QLabel(text, self)
    tip.setAlignment(Qt.AlignCenter)
    tip.setStyleSheet(f'font-size: 14px; color: {c("TEXT_MUTED")}; border: none; background: transparent;')
    layout.addWidget(self._spinner, alignment=Qt.AlignCenter)
    layout.addWidget(tip, alignment=Qt.AlignCenter)

  def stop(self) -> None:
    self._spinner.stop()


def get_webview_dialog_config() -> dict:
  primary_screen = QApplication.primaryScreen()
  primary_screen_size = primary_screen.size()
  primary_width: int = primary_screen_size.width()
  primary_height: int = primary_screen_size.height()
  vw: int = primary_width
  vh: int = primary_height - 240
  width: int = 1920
  height: int = 1080
  zoom: float = 1
  if width <= vw:
    height = min(height, vh)
    zoom = vw / width
  else:
    width = vw
    height = vh

  width = width - 240
  x0 = math.floor((primary_width - width) * 0.5)
  y0 = math.floor((primary_height - height) * 0.5)

  return {
    "x0": x0,
    "y0": y0,
    "width": width,
    "height": height,
    "zoom": zoom,
  }


def setup_devtools(webview: QWebEngineView, parent: QWidget) -> QWebEngineView:
  """为 QWebEngineView 绑定 F12 快捷键打开 DevTools 窗口

  :param webview: 需要调试的 QWebEngineView 实例
  :param parent: 快捷键绑定的父窗口（通常是所在 Dialog）
  :return: DevTools 的 QWebEngineView 实例，调用方可持有引用以便关闭时清理
  """
  devtools_view = QWebEngineView(None)
  devtools_view.setWindowFlag(Qt.Window)
  devtools_view.setWindowFlag(Qt.WindowStaysOnTopHint)
  webview.page().setDevToolsPage(devtools_view.page())

  def _toggle() -> None:
    if devtools_view.isVisible():
      devtools_view.close()
    else:
      devtools_view.setWindowTitle('DevTools')
      devtools_view.resize(900, 600)
      devtools_view.show()
      devtools_view.raise_()
      devtools_view.activateWindow()
      devtools_view.setFocus()

  shortcut = QShortcut(QKeySequence('F12'), parent)
  shortcut.activated.connect(_toggle)
  return devtools_view


# 离线静态资源根目录与部署前缀：构建产物拷入 appServer/static/web-v3/
WEBVIEW_STATIC_ROOT = './appServer/static'
WEBVIEW_DEPLOY_PREFIX = '/web-v3'


def resolve_webview_url(
    page_path: str,
    route: str,
    app_sever_running_data: Optional[AppServerRunningData] = None,
    tag: str = 'webview',
) -> QUrl:
  """解析 webview 页面完整加载地址

  base url 模板取自 app_env.WEBVIEW_BASE_URL_TEMPLATE（纯常量，跨项目调试改该值即可）。
  优先级：
  1. 模板无 {port}（dev/自定义地址，如 http://localhost:3000）→ 直拼，不探测 APP_SERVER
  2. 模板含 {port} 且 APP_SERVER 运行中 → 替换实际端口后拼接
  3. 其余 → file:// 离线兜底

  :param page_path: 子应用入口路径，形如 /apps/<app>/index.html（不含 /web-v3 前缀）
  :param route: hash 路由，形如 #/outputManager
  :param app_sever_running_data: APP_SERVER 运行数据，仅模板含 {port} 时消费
  :param tag: 日志 tag，区分调用方
  :return: 可直接 page.load 的 QUrl
  """
  template = app_env.WEBVIEW_BASE_URL_TEMPLATE.strip().rstrip('/')
  if '{port}' not in template:
    url = f'{template}{page_path}{route}'
    APP_LOGGER.info(f'[{tag}]以自定义 base url 加载页面: {url}')
    return QUrl(url)
  if is_app_server_running(app_sever_running_data):
    app_server_port = app_sever_running_data.get('port', 5050)
    url = f'{template.replace("{port}", str(app_server_port))}{page_path}{route}'
    APP_LOGGER.info(f'[{tag}]以本地服务方式加载页面: {url}')
    return QUrl(url)
  web_path = os.path.abspath(f'{WEBVIEW_STATIC_ROOT}{WEBVIEW_DEPLOY_PREFIX}{page_path}')
  APP_LOGGER.info(f'[{tag}]以离线文件方式加载页面: {web_path}{route}')
  local_url = QUrl.fromLocalFile(web_path)
  local_url.setFragment(route.lstrip('#'))
  return local_url
