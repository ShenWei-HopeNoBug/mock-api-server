# -*- coding: utf-8 -*-
import html
import json
import os
import textwrap
import threading
import time
from collections import deque
from multiprocessing import Event, Process, Queue
from multiprocessing.synchronize import Event as EventType
from queue import Empty
from typing import Any, Dict, List, Optional, Tuple

import requests
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QResizeEvent
from PySide6.QtWidgets import (
  QApplication,
  QFileDialog,
  QFrame,
  QLabel,
  QMainWindow,
  QMenu,
  QProgressBar,
  QSystemTrayIcon,
  QVBoxLayout,
  QWidget,
)

import app_env
from app_types.agent_dispatch_types import AgentSinkConfig
from app_types.app_gui_types import AppServerRunningData
from app_types.mcp_server_types import McpServerRunConfig
from app_types.mitmproxy_types import CaptureEventPayload, CaptureRule, MitmproxyRunConfig
from config.menu import EDIT, FILE, HELP
from config.theme import qc
from config.work_file import CAPTURE_DB_PATH, DEFAULT_WORK_DIR, STATIC_DIR
from lib.agent_dispatch import AgentDispatcher, create_agent_dispatcher
from lib.app_lib import (
  is_app_server_running,
  open_operation_manual_html,
  set_menu_config,
  set_menu_item_disabled,
)
from lib.capture import (
  WATCH_EVENT_QUEUE_CAP,
  get_agent_dispatch_env,
  is_agent_dispatch_enabled,
  is_capture_watch_enabled,
)
from lib.db import CaptureDB, CaptureDBCache, MockDBCache
from lib.decorate import create_thread, error_catch
from lib.download_lib import download_server_static
from lib.logger_lib import APP_LOGGER, get_log_queue, shutdown_logging
from lib.managed_browser_lib import (
  BROWSER_DISPLAY_NAMES,
  ManagedBrowser,
  build_launch_cmd,
  detect_browser,
  get_managed_browser_kind,
  get_profile_dir,
  is_managed_browser_enabled,
  resolve_spki_pin,
  sweep_orphans,
)
from lib.pet_lib import ensure_pet_model_config, load_pet_model_config
from lib.server_lib import server_process_start
from lib.system_lib import HISTORY_CONFIG_MANAGER
from lib.utils_lib import (
  generate_capture_session_id,
  is_local_port_occupied,
  is_local_server_running,
)
from lib.work_file_lib import check_work_files, create_work_files
from module.asyncio_mitmproxy_server import start_mitmproxy
from module.mcp_server import start_mcp_server
from qt_ui.common_style import CARD_PANEL, OVERLAY, PROGRESS_BAR, TIP_LABEL
from qt_ui.main_win import main_win_style
from qt_ui.main_win.win_ui import Ui_MainWindow
from qt_ui.message_box import msg_error, msg_info, msg_question
from qt_win.about_dialog import AboutDialog
from qt_win.capture_config_edit_dialog import CaptureConfigEditDialog
from qt_win.desktop_pet import DesktopPetWindow
from qt_win.download_config_dialog import DownloadConfigDialog
from qt_win.download_proxy_config_dialog import DownloadProxyConfigDialog
from qt_win.mitmproxy_config_dialog import MitmproxyConfigDialog
from qt_win.mitmproxy_data_edit_dialog import MitmproxyDataEditDialog
from qt_win.output_static_dialog import OutputStaticDialog
from qt_win.pet_shell import apply_pet_menu_style, make_pet_menu_icon
from qt_win.server_config_dialog import ServerConfigDialog


# app 主窗口
class MainWindow(QMainWindow, Ui_MainWindow):
  # 抓包服务运行信号
  mitmproxy_server_status_signal: Signal = Signal(str)
  # 下载静态资源信号
  downloading_signal: Signal = Signal(str)
  # mock 服务运行信号
  server_status_signal: Signal = Signal(str)
  # MCP 服务运行信号
  mcp_server_status_signal: Signal = Signal(str)
  # 提示弹窗信号
  message_dialog_signal: Signal = Signal(str, str, str)
  # 托管浏览器运行信号
  managed_browser_status_signal: Signal = Signal(str)
  # watch 触发订阅事件（reader 线程 → 主线程，载荷 dict）
  watch_hit_signal: Signal = Signal(dict)
  # 退出清理完成信号
  cleanup_done_signal: Signal = Signal()
  # 退出清理进度信号
  cleanup_progress_signal: Signal = Signal(str)

  def __init__(self, app_sever_running_data: Optional[AppServerRunningData] = None) -> None:
    super().__init__()
    # 初始化历史数据文件
    HISTORY_CONFIG_MANAGER.init(replace=False)
    # 获取历史工作目录
    work_dir = HISTORY_CONFIG_MANAGER.get(key='work_dir') or DEFAULT_WORK_DIR

    # 服务工作目录
    self.work_dir: str = os.path.abspath(work_dir)
    # 抓包服务端口号
    self.catch_server_port: int = 8080
    # -----------------
    # 抓包服务运行状态
    # READY：待运行
    # START_WAIT：正在开始
    # RUNNING：运行中
    # STOP_WAIT：正在停止
    # -----------------
    self.mitmproxy_server_status: str = 'READY'
    # 下载静态资源是否压缩图片
    self.compress_image: bool = True
    # -----------------
    # 静态资源下载状态
    # READY：待运行
    # DOWNLOAD：下载中
    # STOP_WAIT：正在停止
    # -----------------
    self.download_status: str = 'READY'
    # 下载停止事件（线程间通信，替代文件标志）
    self._download_stop_event: threading.Event = threading.Event()
    # -----------------
    # mock服务运行状态
    # READY：待运行
    # START_WAIT：正在开始
    # RUNNING：运行中
    # STOP_WAIT：正在停止
    # -----------------
    self.server_status: str = 'READY'
    # 下载详情
    self.download_detail: Dict[str, Any] = {}
    # 服务端口号
    self.server_port: int = 5000
    # 接口响应延时
    self.response_delay: int = 0
    # 静态资源请求加载速率
    self.static_load_speed: int = 0
    # 文件菜单对象
    self.file_menu: Optional[QMenu] = None
    # 编辑菜单对象
    self.edit_menu: Optional[QMenu] = None
    # APP 服务启动端口号
    self.app_sever_running_data: Optional[AppServerRunningData] = app_sever_running_data

    # mock 服务子进程引用
    self._mock_server_process: Optional[Process] = None
    # -----------------
    # MCP 服务运行状态
    # READY：待运行
    # START_WAIT：正在开始
    # RUNNING：运行中
    # STOP_WAIT：正在停止
    # -----------------
    self.mcp_server_status: str = 'READY'
    # MCP 服务端口号
    self.mcp_server_port: int = 8765
    # MCP 服务子进程引用
    self._mcp_server_process: Optional[Process] = None
    # MCP 停止信号 Event（跨进程）
    self._mcp_stop_event: Optional[EventType] = None
    # mitmproxy 子进程引用
    self.mitmproxy_process: Optional[Process] = None
    # mitmproxy 停止信号 Event（跨进程）
    self.mitmproxy_stop_event: Optional[EventType] = None
    # mitmproxy 就绪信号 Event（跨进程，子进程 running 钩子触发）
    self.mitmproxy_ready_event: Optional[EventType] = None
    # 当前抓包会话 id（启动抓包时铸造，停止/终止后置空）
    self.mitmproxy_session_id: Optional[str] = None
    # 托管浏览器实例（抓包会话的可拆卸客户端，关窗/强杀不丢会话）
    self._managed_browser: Optional[ManagedBrowser] = None
    # 本次抓包会话的托管浏览器开关快照（启动时读取，会话内不变）
    self._managed_browser_session: bool = False
    # 托管浏览器状态：OFF 未启动 / STARTING 拉起中 / RUNNING 运行中 / EXITED 已关闭
    self._managed_browser_status: str = 'OFF'
    # 实际拉起的浏览器展示名（Chrome/Edge），状态文案用；未启动置空
    self._managed_browser_name: str = ''
    # 本次抓包会话的 watch 触发订阅开关快照（启动时读取，会话内不变）
    self._watch_session: bool = False
    # watch 事件跨进程 queue（仅 watch 会话创建；消费方在抓包子进程）
    self._watch_event_queue: Optional[Queue] = None
    # watch 事件 reader 线程停止标志（哨兵 None 之外的手动停管通道）
    self._watch_reader_stop: bool = False
    # watch 会话环形事件缓冲：徽章 tooltip/将来明细查看的原料，内存不落库
    self._recent_events: deque = deque(maxlen=100)
    # watch 会话累计命中数（徽章文案用）
    self._watch_hit_count: int = 0
    # watch 事件 agent 投递器（规则引用 sink 才装配；None = 管线不进场）
    self._agent_dispatcher: Optional[AgentDispatcher] = None
    # 退出蒙层
    self._exit_overlay: Optional[QFrame] = None
    self._exit_tip_label: Optional[QLabel] = None
    # 退出清理是否已完成（放行 Qt 退出路径派发的关闭事件）
    self._exit_finished: bool = False
    # 区分"点 X 切桌宠"与"桌宠菜单退出"：True 时 closeEvent 走原退出确认流程
    self._force_quit: bool = False
    # 桌宠悬浮窗实例（懒创建，hide/show 复用；Live2D 或占位球两种渲染层）
    self._pet: Optional[QWidget] = None
    # 创建桌宠时的模型配置快照：配置变化时销毁重建（换模型免重启）
    self._pet_cfg_key: str = ''
    # 系统托盘图标（懒创建，仅桌宠模式显示，提供恢复/退出/强制退出兜底）
    self._tray: Optional[QSystemTrayIcon] = None

    self.init_ui()
    self.render_menu_bar()
    self.add_events()

  # -----------------------------------
  # 初始化（窗口实例化后必须手动调用一次）
  # -----------------------------------
  def init(self) -> None:
    # 用户拒绝在历史工作目录创建文件，切到默认工作目录
    if not self.check_and_create_work_files(self.work_dir):
      work_dir = os.path.abspath(DEFAULT_WORK_DIR)
      create_work_files(work_dir)
      # 更新工作目录历史记录
      HISTORY_CONFIG_MANAGER.set(key='work_dir', value=work_dir)
      self.work_dir = work_dir

  # 初始化窗口 UI
  def init_ui(self) -> None:
    self.setupUi(self)
    self.setFixedSize(self.width(), self.height())
    self.setWindowTitle(f'Mock Server {app_env.VERSION}')
    self.setWindowOpacity(0.95)
    self.setStyleSheet(main_win_style.window)
    # 托管浏览器控件初始隐藏：仅「会话开关开 + 抓包 RUNNING」时有意义
    self.managedBrowserStatusLabel.setVisible(False)
    self.reopenManagedBrowserButton.setVisible(False)
    self.watchHitStatusLabel.setVisible(False)

  # 渲染菜单栏
  def render_menu_bar(self) -> None:
    menu_bar = self.menuBar()

    # ---------------------
    # 文件菜单相关初始化
    # ---------------------
    # 打开工作目录
    def open_work_dir():
      if not os.path.exists(self.work_dir):
        return

      os.startfile(os.path.abspath(self.work_dir))

    file_menu = menu_bar.addMenu(FILE.MENU_NAME)
    self.file_menu = file_menu
    set_menu_config(file_menu, [
      {"item": FILE.CHANGE_WORK_DIR, "callback": self.select_work_dir},
      {"item": FILE.OPEN_WORK_DIR, "callback": open_work_dir},
      {"item": FILE.OUTPUT_STATIC_FILE, "callback": self.output_static},
      {"item": FILE.EXIT_APP, "callback": self.quit_app},
    ])
    # 「退出」与功能项之间加分隔符
    file_menu.insertSeparator(file_menu.actions()[-1])

    # ---------------------
    # 编辑菜单相关初始化
    # ---------------------
    def open_mitmproxy_config_dialog():
      mitmproxy_config_dialog = MitmproxyConfigDialog(
        work_dir=self.work_dir,
        app_sever_running_data=self.app_sever_running_data,
        main_window=self,
      )
      mitmproxy_config_dialog.exec()

    def open_download_dialog():
      download_dialog = DownloadConfigDialog(work_dir=self.work_dir)
      download_dialog.exec()

    def open_server_config_dialog():
      server_config_dialog = ServerConfigDialog(work_dir=self.work_dir)
      server_config_dialog.exec()

    # webview 弹窗统一 findChild 复用会话实例：关=hide 后再开复弹，不重复建窗
    # （对齐 open_capture_config_edit；重复建窗会累积隐藏 QWebEngineView 常驻内存）
    def open_mitmproxy_data_edit_dialog():
      mitmproxy_data_dialog = self.findChild(MitmproxyDataEditDialog)
      if mitmproxy_data_dialog is None:
        mitmproxy_data_dialog = MitmproxyDataEditDialog(
          parent=self,
          work_dir=self.work_dir,
          app_sever_running_data=self.app_sever_running_data,
        )
        mitmproxy_data_dialog.setWindowModality(Qt.WindowModal)
      mitmproxy_data_dialog.show()
      mitmproxy_data_dialog.raise_()
      mitmproxy_data_dialog.activateWindow()

    def open_download_proxy_config_dialog():
      download_proxy_dialog = self.findChild(DownloadProxyConfigDialog)
      if download_proxy_dialog is None:
        download_proxy_dialog = DownloadProxyConfigDialog(
          parent=self,
          work_dir=self.work_dir,
          app_sever_running_data=self.app_sever_running_data,
        )
        download_proxy_dialog.setWindowModality(Qt.WindowModal)
      download_proxy_dialog.show()
      download_proxy_dialog.raise_()
      download_proxy_dialog.activateWindow()

    edit_menu = menu_bar.addMenu(EDIT.MENU_NAME)
    self.edit_menu = edit_menu
    set_menu_config(edit_menu, [
      {"item": EDIT.MITMPROXY_EDIT, "callback": open_mitmproxy_config_dialog},
      {"item": EDIT.DOWNLOAD_EDIT, "callback": open_download_dialog},
      {"item": EDIT.SERVER_EDIT, "callback": open_server_config_dialog},
      {"item": EDIT.MITMPROXY_DATA_EDIT, "callback": open_mitmproxy_data_edit_dialog},
      {"item": EDIT.DOWNLOAD_PROXY_EDIT, "callback": open_download_proxy_config_dialog},
    ])

    # ---------------------
    # 帮助菜单相关初始化
    # ---------------------
    def open_about_dialog():
      about_dialog = AboutDialog()
      about_dialog.exec()

    def open_operation_manual():
      result = open_operation_manual_html()
      # 打开失败
      if not result:
        msg_error(self, '异常', '打开操作手册html失败！')

    help_menu = menu_bar.addMenu(HELP.MENU_NAME)
    set_menu_config(help_menu, [
      {"item": HELP.OPERATION_MANUAL, "callback": open_operation_manual},
      {"item": HELP.ABOUT, "callback": open_about_dialog},
    ])

  # 绑定窗口事件
  def add_events(self) -> None:
    # 监听信号变化
    self.server_status_signal.connect(self.server_status_change)
    self.mcp_server_status_signal.connect(self.mcp_server_status_change)
    self.downloading_signal.connect(self.downloading_change)
    self.mitmproxy_server_status_signal.connect(self.mitmproxy_server_status_change)
    self.managed_browser_status_signal.connect(self.managed_browser_status_change)
    self.watch_hit_signal.connect(self._on_watch_hit)
    self.message_dialog_signal.connect(self.show_message_dialog)
    self.cleanup_done_signal.connect(self._on_cleanup_done)
    self.cleanup_progress_signal.connect(self._on_cleanup_progress)
    '''
    按钮事件绑定
    '''

    def catch_server_port_change(value):
      self.catch_server_port = value

    def compress_image_button_click():
      self.compress_image = not self.compress_image

    def static_download_button_click():
      self.download_static()

    def server_port_change(value):
      self.server_port = value

    def mcp_server_port_change(value):
      self.mcp_server_port = value

    def response_delay_change(value):
      self.response_delay = value

    def static_load_speed_change(value):
      self.static_load_speed = value

    # 端口号输入绑定
    self.catchServerPortSpinBox.setValue(self.catch_server_port)
    self.catchServerPortSpinBox.valueChanged.connect(catch_server_port_change)
    self.serverPortSpinBox.setValue(self.server_port)
    self.serverPortSpinBox.valueChanged.connect(server_port_change)
    self.mcpServerPortSpinBox.setValue(self.mcp_server_port)
    self.mcpServerPortSpinBox.valueChanged.connect(mcp_server_port_change)
    self.responseDelaySpinBox.setValue(self.response_delay)
    self.responseDelaySpinBox.valueChanged.connect(response_delay_change)
    self.staticLoadSpeedSpinBox.setValue(self.static_load_speed)
    self.staticLoadSpeedSpinBox.valueChanged.connect(static_load_speed_change)
    # 抓包服务按钮
    self.catchServerButton.clicked.connect(self.catch_server_button_click)
    # 重开托管浏览器按钮
    self.reopenManagedBrowserButton.clicked.connect(self.reopen_managed_browser_click)
    # 压缩静态资源按钮
    self.compressCheckBox.setChecked(self.compress_image)
    self.compressCheckBox.clicked.connect(compress_image_button_click)
    self.staticDownloadButton.clicked.connect(static_download_button_click)
    # mock 服务按钮
    self.serverButton.clicked.connect(self.server_button_click)
    # MCP 服务按钮
    self.mcpServerButton.clicked.connect(self.mcp_server_button_click)

    # 选择服务的工作目录（过长路径末尾省略号展示，tooltip 保留全路径）
    # 布局更新走异步 LayoutRequest，此刻读 width() 是激活前的旧值 → singleShot(0) 延迟到结算后测量
    QTimer.singleShot(0, self._refresh_work_dir_display)

  # 工作目录展示刷新：禁用态 QLineEdit 无原生 elide，用 fontMetrics 末尾省略（web text-overflow: ellipsis 同款）
  def _refresh_work_dir_display(self) -> None:
    edit = self.serverWorkDirLineEdit
    elided = edit.fontMetrics().elidedText(self.work_dir, Qt.ElideRight, max(0, edit.width() - 24))
    edit.setText(elided)
    # tooltip 手动 <br> 换行：富文本 tooltip 配合 app 级 QToolTip 样式，长路径不再单行撑出屏
    edit.setToolTip('<br>'.join(textwrap.wrap(html.escape(self.work_dir), 56)))

  # 「更换工作目录」锁定聚合：任一服务/任务占用 work_dir 即禁用，并集口径防并存时误解锁
  def _refresh_work_dir_menu_state(self) -> None:
    locked = (
      self.server_status != 'READY'
      or self.mitmproxy_server_status != 'READY'
      or self.mcp_server_status != 'READY'
      or self.download_status != 'READY'
    )
    set_menu_item_disabled(self.file_menu, [
      {"action": FILE.CHANGE_WORK_DIR, "disabled": locked},
    ])

  # 主面板三服务按钮可用性聚合：走 _service_enabled 跨服务互斥单源矩阵
  def _refresh_service_button_states(self) -> None:
    self.serverButton.setEnabled(self._service_enabled('mock'))
    self.catchServerButton.setEnabled(self._service_enabled('catch'))
    self.mcpServerButton.setEnabled(self._service_enabled('mcp'))

  # 展示提示弹窗
  def show_message_dialog(self, dialog_type: str = 'critical', title: str = '', message: str = '') -> None:
    if not message:
      return

    if dialog_type == 'critical':
      msg_error(self, title or '异常', message)
    else:
      msg_info(self, title or '提示', message)

  # 选择工作目录
  def select_work_dir(self) -> None:
    directory = QFileDialog.getExistingDirectory(
      self,
      caption='选择工作目录',
      dir=r'./',
    )
    if directory and self.check_and_create_work_files(directory):
      # 更换工作目录后，检查目录文件
      self.work_dir = directory
      self._refresh_work_dir_display()
      # 更新工作目录历史记录
      HISTORY_CONFIG_MANAGER.set(key='work_dir', value=self.work_dir)

  # mock 服务启动状态变化
  def server_status_change(self, text: str) -> None:
    button_text: str = ''
    disabled: bool = False

    if text == 'RUNNING':
      button_text = '停止服务'
      disabled = True
    elif text == 'START_WAIT':
      button_text = '正在启动...'
      disabled = True
    elif text == 'STOP_WAIT':
      button_text = '正在停止...'
      disabled = True
    elif text == 'READY':
      button_text = '启动服务'
      disabled = False

    self.server_status = text

    self.serverButton.setText(button_text)
    self.serverPortSpinBox.setDisabled(disabled)
    self.responseDelaySpinBox.setDisabled(disabled)
    self.staticLoadSpeedSpinBox.setDisabled(disabled)
    self._refresh_work_dir_menu_state()
    set_menu_item_disabled(self.edit_menu, [
      {"action": EDIT.SERVER_EDIT, "disabled": disabled},
    ])
    self._refresh_service_button_states()

  # 下载状态变化
  def downloading_change(self, text: str) -> None:
    # 下载中
    if text == 'DOWNLOAD':
      download_btn_disabled = False
      disabled = True
      current = self.download_detail.get('current', 0)
      total = self.download_detail.get('total', 0)
      if current and total:
        button_text = f'停止下载({current}/{total})'
      else:
        button_text = '停止下载'
    # 正在停止下载
    elif text == 'STOP_WAIT':
      download_btn_disabled = True
      disabled = True
      button_text = '正在停止...'
    # 初始化状态
    else:
      download_btn_disabled = False
      disabled = False
      button_text = '静态资源下载'

    self.download_status = text
    self.staticDownloadButton.setText(button_text)
    self.staticDownloadButton.setDisabled(download_btn_disabled)
    self.compressCheckBox.setDisabled(disabled)

    self._refresh_work_dir_menu_state()
    set_menu_item_disabled(self.edit_menu, [
      {"action": EDIT.SERVER_EDIT, "disabled": disabled},
      {"action": EDIT.DOWNLOAD_EDIT, "disabled": disabled},
      {"action": EDIT.DOWNLOAD_PROXY_EDIT, "disabled": disabled},
    ])

  # 抓包服务启动状态变化
  def mitmproxy_server_status_change(self, text: str) -> None:
    button_text: str = ''
    disabled: bool = False

    if text == 'RUNNING':
      button_text = '停止抓包服务'
      disabled = True
    elif text == 'START_WAIT':
      button_text = '正在启动...'
      disabled = True
    elif text == 'STOP_WAIT':
      button_text = '正在停止...'
      disabled = True
    elif text == 'READY':
      button_text = '启动抓包服务'
      disabled = False

    self.mitmproxy_server_status = text

    self.catchServerButton.setText(button_text)
    self.catchServerPortSpinBox.setDisabled(disabled)

    # 回到 READY 即会话终结：托管浏览器会话快照与状态一并归位
    if text == 'READY':
      self._managed_browser_session = False
      self._managed_browser_status = 'OFF'
      self._managed_browser_name = ''
      # watch 会话同步归位（reader 已由停止路径清尾，这里只收快照状态）
      self._watch_session = False
      self._watch_hit_count = 0
    self._refresh_managed_browser_widgets()
    self._refresh_watch_widgets()

    self._refresh_work_dir_menu_state()
    set_menu_item_disabled(self.edit_menu, [
      {"action": EDIT.MITMPROXY_EDIT, "disabled": disabled},
      {"action": EDIT.MITMPROXY_DATA_EDIT, "disabled": disabled},
    ])
    self._refresh_service_button_states()

  # 点击 mock 服务按钮
  def server_button_click(self) -> None:
    if self.server_status in ('START_WAIT', 'STOP_WAIT'):
      return
    if self.server_status == 'READY':
      self.server_status_signal.emit('START_WAIT')
      self.start_server()
    elif self.server_status == 'RUNNING':
      self.server_status_signal.emit('STOP_WAIT')
      self.stop_server()

  # MCP 服务启动状态变化
  def mcp_server_status_change(self, text: str) -> None:
    button_text: str = ''
    disabled: bool = False

    if text == 'RUNNING':
      button_text = '停止MCP服务'
      disabled = True
    elif text == 'START_WAIT':
      button_text = '正在启动...'
      disabled = True
    elif text == 'STOP_WAIT':
      button_text = '正在停止...'
      disabled = True
    elif text == 'READY':
      button_text = '启动MCP服务'
      disabled = False

    self.mcp_server_status = text
    self.mcpServerButton.setText(button_text)
    self.mcpServerPortSpinBox.setDisabled(disabled)
    self._refresh_work_dir_menu_state()
    self._refresh_service_button_states()

  # 点击 MCP 服务按钮
  def mcp_server_button_click(self) -> None:
    if self.mcp_server_status in ('START_WAIT', 'STOP_WAIT'):
      return
    if self.mcp_server_status == 'READY':
      self.mcp_server_status_signal.emit('START_WAIT')
      self.start_mcp_server()
    elif self.mcp_server_status == 'RUNNING':
      self.mcp_server_status_signal.emit('STOP_WAIT')
      self.stop_mcp_server()

  # 点击抓包服务按钮
  def catch_server_button_click(self) -> None:
    if self.mitmproxy_server_status in ('START_WAIT', 'STOP_WAIT'):
      return
    if self.mitmproxy_server_status == 'READY':
      self.mitmproxy_server_status_signal.emit('START_WAIT')
      self.start_catch_server()
    elif self.mitmproxy_server_status == 'RUNNING':
      self.mitmproxy_server_status_signal.emit('STOP_WAIT')
      self.stop_catch_server()

  # 检查工作目录文件完整性
  def check_and_create_work_files(self, work_dir: str = DEFAULT_WORK_DIR) -> bool:
    # 检查目录文件完整性
    if check_work_files(work_dir):
      return True

    confirmed = msg_question(
      self,
      '消息',
      '应用工作目录文件完整性检查未通过，是否创建工作目录文件？\n当前工作目录：{}'.format(
        os.path.abspath(work_dir),
      ),
    )

    if confirmed:
      # 创建工作文件
      create_work_files(work_dir)
      return True
    else:
      return False

  # 导出静态资源
  def output_static(self) -> None:
    output_dialog = OutputStaticDialog(work_dir=self.work_dir)
    output_dialog.exec()

  # 强制终止 mitmproxy 子进程并清理引用
  def _terminate_mitmproxy_process(self, reason: str, timeout: int = 3) -> None:
    # 托管浏览器随抓包进程一并收编（幂等）
    self._terminate_managed_browser()
    if self.mitmproxy_process is None:
      return
    if self.mitmproxy_process.is_alive():
      APP_LOGGER.warning(f'{reason}，强制终止子进程！port={self.catch_server_port}')
      self.mitmproxy_process.terminate()
      self.mitmproxy_process.join(timeout=timeout)
    self.mitmproxy_process = None
    self.mitmproxy_stop_event = None
    self.mitmproxy_ready_event = None
    self.mitmproxy_session_id = None
    # 强杀路径无 done() 哨兵兜底：手动停 reader + 排空残余
    self._stop_watch_reader()

  # 启动抓包服务
  @create_thread
  def start_catch_server(self) -> None:
    try:
      self._start_catch_server()
    except Exception as e:
      APP_LOGGER.error(f'启动抓包服务异常：{e}', exc_info=True)
      self._terminate_mitmproxy_process(reason='启动抓包服务异常')
      self.message_dialog_signal.emit('critical', '启动失败', '抓包服务启动异常，请检查日志！')
      self.mitmproxy_server_status_signal.emit('READY')

  # 启动抓包服务（同步）
  def _start_catch_server(self) -> None:
    # 抓包服务还在运行中，跳过
    if self.mitmproxy_process is not None and self.mitmproxy_process.is_alive():
      self.mitmproxy_server_status_signal.emit('READY')
      return

    # 托管浏览器会话快照（本次抓包是否自动拉起）+ 残留进程清扫（Job Object 兜底链）
    self._managed_browser_session = is_managed_browser_enabled(self.work_dir)
    if self._managed_browser_session:
      sweep_orphans(get_profile_dir(self.work_dir))

    # watch 触发订阅会话快照：开时才建事件 queue 并读 capture.db，关 = 管线新基建完全不进场
    self._watch_session = is_capture_watch_enabled(self.work_dir)
    capture_rules: List[CaptureRule] = []
    if self._watch_session:
      self._watch_event_queue = Queue(maxsize=WATCH_EVENT_QUEUE_CAP)
      self._watch_hit_count = 0
      self._recent_events.clear()
      # capture.db 装配快照：启用规则 + sink 集（本次会话冻结，改库重启抓包生效）
      capture_rules, sinks = self._load_capture_snapshot()
      # agent 投递装配：总闸关 / 无规则引用 / 无可用 sink 返回 None = 基建不进场
      # devin_path 为全局环境键（agent_dispatch.devin_path），装配层一次解析注入
      self._agent_dispatcher = create_agent_dispatcher(
        capture_rules, sinks, is_agent_dispatch_enabled(self.work_dir),
        devin_path=get_agent_dispatch_env(self.work_dir).get('devin_path', ''),
        # devin_acp 自建会话回写：缓存连接的 DAO 单列写（BaseSQLiteDB 线程锁，worker 线程直调安全）
        on_session_created=CaptureDBCache.get(self.work_dir).update_sink_session_id)

    # 网络监听端口检查
    if is_local_port_occupied(self.catch_server_port):
      self.message_dialog_signal.emit(
        'critical',
        '端口检查',
        f'{self.catch_server_port} 端口已被占用，启动抓包服务失败！',
      )
      self.mitmproxy_server_status_signal.emit('READY')
      return

    # 抓包服务启动配置（session_id 父进程铸造：便于父侧日志/后续 UI 溯源引用）
    self.mitmproxy_session_id = generate_capture_session_id()
    mitmproxy_config: MitmproxyRunConfig = {
      "host": "0.0.0.0",
      "port": self.catch_server_port,
      "work_dir": self.work_dir,
      "mitmproxy_log": app_env.MITMPROXY_LOG,
      "session_id": self.mitmproxy_session_id,
      "capture_rules": capture_rules,
    }

    # 创建跨进程停止信号 Event
    self.mitmproxy_stop_event = Event()
    # 创建跨进程就绪信号 Event（子进程 running 钩子触发后 set）
    self.mitmproxy_ready_event = Event()
    # 启动 mitmproxy 子进程
    self.mitmproxy_process = start_mitmproxy(
      share_dict=mitmproxy_config,
      ready_event=self.mitmproxy_ready_event,
      stop_event=self.mitmproxy_stop_event,
      event_queue=self._watch_event_queue,
    )
    # 双通道轮询：ready_event 置位或子进程死亡任一先到即结束等待，最多 10 秒
    deadline = time.monotonic() + 10
    ready = False
    while time.monotonic() < deadline:
      if self.mitmproxy_ready_event.wait(timeout=0.2):
        ready = True
        break
      if not self.mitmproxy_process.is_alive():
        break

    if ready:
      self.mitmproxy_server_status_signal.emit('RUNNING')
      # 托管浏览器在 ready 后拉起：mitmproxy 首启生成的 CA 此时必然已存在（SPKI pin 依赖）
      if self._managed_browser_session:
        self._launch_managed_browser()
      # watch reader 在 ready 后启动：消费子进程 emit 的事件包
      if self._watch_session:
        self._watch_reader_stop = False
        self._watch_event_reader()
      return

    # 启动失败：子进程已死 或 超时未就绪（仍 alive 的半死进程须终止防孤儿）
    if not self.mitmproxy_process.is_alive():
      APP_LOGGER.error(f'mitmproxy 子进程启动失败退出，exitcode={self.mitmproxy_process.exitcode}')
      fail_reason = '抓包子进程启动失败已退出'
    else:
      APP_LOGGER.error('mitmproxy 服务启动超时（10s），判定启动失败')
      fail_reason = '抓包服务启动超时'
    self._terminate_mitmproxy_process(reason=f'mitmproxy 启动失败（{fail_reason}）')
    self.message_dialog_signal.emit('critical', '启动失败', f'{fail_reason}，请检查日志！port={self.catch_server_port}')
    self.mitmproxy_server_status_signal.emit('READY')

  # 停止抓包服务（同步）
  def _stop_catch_server(self) -> None:
    # 先关托管浏览器再停代理，避免浏览器指死代理的窗口期（幂等）
    self._terminate_managed_browser()

    # 抓包服务未运行，跳过
    if self.mitmproxy_process is None or not self.mitmproxy_process.is_alive():
      self.mitmproxy_server_status_signal.emit('READY')
      return

    # 通过 Event 通知子进程优雅关闭
    if self.mitmproxy_stop_event is not None:
      self.mitmproxy_stop_event.set()

    # 等待子进程优雅退出
    self.mitmproxy_process.join(timeout=30)

    # 超时未退出，强制终止
    if self.mitmproxy_process.is_alive():
      APP_LOGGER.warning('mitmproxy 子进程优雅关闭超时，执行强制终止...')
      self.mitmproxy_process.terminate()
      self.mitmproxy_process.join(timeout=3)

    # 清理引用（watch reader：优雅路径哨兵先走，强杀路径手动停，统一幂等收尾）
    self.mitmproxy_process = None
    self.mitmproxy_stop_event = None
    self.mitmproxy_ready_event = None
    self.mitmproxy_session_id = None
    self._stop_watch_reader()
    self.mitmproxy_server_status_signal.emit('READY')

  # 停止抓包服务
  @create_thread
  def stop_catch_server(self) -> None:
    self._stop_catch_server()

  # -----------------------------------
  # 托管浏览器（发射器）：抓包会话的可拆卸客户端
  # -----------------------------------

  # 拉起托管浏览器（工作线程内执行；任何失败只降级提示，不挡抓包）
  def _launch_managed_browser(self) -> None:
    kind = get_managed_browser_kind(self.work_dir)
    found = detect_browser(kind)
    if found is None:
      # 严格语义：显式档缺失点名提示，不回落另一款
      expect = 'Chrome/Edge' if kind == 'auto' else BROWSER_DISPLAY_NAMES[kind]
      APP_LOGGER.warning('未检测到 {}（档位 {}），托管浏览器拉起取消'.format(expect, kind))
      self.message_dialog_signal.emit('info', '托管浏览器', f'未检测到 {expect}，抓包服务已启动，请手动配置代理！')
      self.managed_browser_status_signal.emit('OFF')
      return
    exe_path, actual_kind = found
    profile_dir = get_profile_dir(self.work_dir, actual_kind)
    # SPKI pin 免证书主路径；CA 缺失/解析失败回落整旗豁免（managed_browser_lib 内 warn）
    spki_pin = resolve_spki_pin()
    browser = ManagedBrowser(
      exe_path=exe_path,
      cmd=build_launch_cmd(exe_path, self.catch_server_port, profile_dir, spki_pin),
      profile_dir=profile_dir,
      browser_kind=actual_kind,
    )
    if not browser.launch():
      self.message_dialog_signal.emit('critical', '托管浏览器', '托管浏览器启动失败，抓包服务不受影响，请手动配置代理！')
      self.managed_browser_status_signal.emit('OFF')
      return
    if self.mitmproxy_server_status != 'RUNNING':
      # 拉起窗口期内抓包已被停止：立即收编防孤儿
      browser.terminate()
      self.managed_browser_status_signal.emit('OFF')
      return
    self._managed_browser = browser
    self._managed_browser_name = BROWSER_DISPLAY_NAMES[actual_kind]
    self.managed_browser_status_signal.emit('RUNNING')
    self._watch_managed_browser(browser)

  # 托管浏览器退出监控：进程结束 → 状态迁移；引用比对只认当前实例（重开后老 watcher 回收不干扰）
  @create_thread(daemon=True)
  def _watch_managed_browser(self, browser: ManagedBrowser) -> None:
    browser.wait_forever()
    if self._managed_browser is browser:
      APP_LOGGER.info('托管浏览器进程已退出')
      self.managed_browser_status_signal.emit('EXITED')

  # 关闭托管浏览器（幂等；先清引用再 terminate，watcher 回收时不误发 EXITED）
  def _terminate_managed_browser(self) -> None:
    browser = self._managed_browser
    self._managed_browser = None
    if browser is not None:
      browser.terminate()
    self._managed_browser_name = ''
    if self._managed_browser_status != 'OFF':
      self.managed_browser_status_signal.emit('OFF')

  # 托管浏览器状态变化
  def managed_browser_status_change(self, text: str) -> None:
    self._managed_browser_status = text
    self._refresh_managed_browser_widgets()

  # 托管浏览器控件可见性/使能矩阵：仅「会话开关开 + 抓包 RUNNING」时出现，重开仅 EXITED/OFF 可点
  def _refresh_managed_browser_widgets(self) -> None:
    show = self._managed_browser_session and self.mitmproxy_server_status == 'RUNNING'
    self.managedBrowserStatusLabel.setVisible(show)
    self.reopenManagedBrowserButton.setVisible(show)
    if not show:
      return
    status_word = {
      'RUNNING': '运行中',
      'EXITED': '已关闭',
      'STARTING': '启动中…',
    }.get(self._managed_browser_status, '未启动')
    # 已探测到浏览器时展示名入文案（如「托管浏览器：Edge 运行中」），未启动则无名
    if self._managed_browser_name:
      status_text = '托管浏览器：{} {}'.format(self._managed_browser_name, status_word)
    else:
      status_text = '托管浏览器：{}'.format(status_word)
    self.managedBrowserStatusLabel.setText(status_text)
    self.reopenManagedBrowserButton.setEnabled(self._managed_browser_status in ('EXITED', 'OFF'))

  # 点击重开托管浏览器
  @create_thread
  def reopen_managed_browser_click(self) -> None:
    if self.mitmproxy_server_status != 'RUNNING':
      return
    self.managed_browser_status_signal.emit('STARTING')
    self._launch_managed_browser()

  # -----------------------------------
  # watch 触发订阅（消费者）：事件 queue reader + sink 分发
  # -----------------------------------

  # watch 事件读取线程：阻塞 get → 日志 sink（穷人版审计）→ 环形缓冲 → 徽章 signal
  @create_thread(daemon=True)
  def _watch_event_reader(self) -> None:
    q = self._watch_event_queue
    if q is None:
      return
    while not self._watch_reader_stop:
      try:
        item = q.get(timeout=0.5)
      except Empty:
        continue
      except (EOFError, OSError):
        # queue 随子进程死亡断裂：直接退出（残余靠 _stop_watch_reader 排空）
        break
      if item is None:
        # 子进程 done() 哨兵：抓包优雅收尾
        break
      self._dispatch_watch_event(item)
    # 退出前排空残余事件（哨兵后可能还有末批 suppressed 补发）
    self._drain_watch_queue()

  # 排空 queue 残余事件（有界：get_nowait 到空即止）
  def _drain_watch_queue(self) -> None:
    q = self._watch_event_queue
    if q is None:
      return
    while True:
      try:
        item = q.get_nowait()
      except (Empty, EOFError, OSError):
        break
      if item is None:
        continue
      self._dispatch_watch_event(item)

  # 读取 capture.db 装配快照：启用规则集 + sink 集（读库异常按空回落 + 告警，不阻塞抓包启动）
  def _load_capture_snapshot(self) -> Tuple[List[CaptureRule], Dict[str, AgentSinkConfig]]:
    try:
      db = CaptureDB(os.path.abspath(f'{self.work_dir}{CAPTURE_DB_PATH}'))
      try:
        return db.list_rules(enabled_only=True), db.list_sinks(enabled_only=True)
      finally:
        db.close()
    except Exception as e:
      APP_LOGGER.error(f'读取 capture.db 配置快照失败：{e}（按空配置装配）', exc_info=True)
      return [], {}

  # 事件 sink 分发：日志行 + 内存缓冲 + 徽章（reader 线程内执行，emit 经 Qt 队列回主线程）
  def _dispatch_watch_event(self, item: Dict) -> None:
    APP_LOGGER.info('watch 命中: {} {} {} -> {}（rule={}）'.format(
      item.get('event_type', ''),
      item.get('method', ''),
      item.get('url', ''),
      item.get('status_code', ''),
      item.get('rule_code', ''),
    ))
    self._recent_events.append(item)
    self.watch_hit_signal.emit(item)
    # agent 投递尾挂：dispatcher 未装配静默跳过；投递经 sink 队列异步消化，不回流主链路
    if self._agent_dispatcher is not None:
      self._agent_dispatcher.dispatch(item)

  # watch 命中槽（主线程）：累计计数 + 徽章文案更新
  def _on_watch_hit(self, item: CaptureEventPayload) -> None:
    self._watch_hit_count += 1
    self._refresh_watch_widgets()

  # watch 徽章可见性/文案矩阵：仅「会话开关开 + 抓包 RUNNING」时显示
  def _refresh_watch_widgets(self) -> None:
    show = self._watch_session and self.mitmproxy_server_status == 'RUNNING'
    self.watchHitStatusLabel.setVisible(show)
    if not show:
      return
    if self._watch_hit_count:
      last_type = (self._recent_events[-1] or {}).get('event_type', '') if self._recent_events else ''
      self.watchHitStatusLabel.setText('监控中 · 命中 {} · 最近 {}'.format(self._watch_hit_count, last_type))
    else:
      self.watchHitStatusLabel.setText('监控中')

  # 停 watch reader：置标志 + 停投递 + 排空 + 清引用（幂等；三条停抓包路径共用）
  def _stop_watch_reader(self) -> None:
    self._watch_reader_stop = True
    # sink worker 先停：管线关闭后残余事件不再投递（投递是会话内基建）
    if self._agent_dispatcher is not None:
      self._agent_dispatcher.stop()
      self._agent_dispatcher = None
    self._drain_watch_queue()
    self._watch_event_queue = None
    self._watch_session = False

  # 更新下载详情
  def update_download_detail(self, detail: Dict[str, Any]) -> None:
    if not isinstance(detail, dict):
      detail = {}
    self.download_detail = detail
    # 更新下下载按钮显示
    self.downloading_signal.emit(self.download_status)

  # 下载静态资源
  @create_thread
  def download_static(self) -> None:
    # 正在下载中，点击触发停止
    if self.download_status == 'DOWNLOAD':
      self.downloading_signal.emit('STOP_WAIT')
      self._download_stop_event.set()
      return

    # 中间态拦截
    if self.download_status == 'STOP_WAIT':
      return

    self.downloading_signal.emit('DOWNLOAD')
    self._download_stop_event.clear()
    # 清空下载详情数据
    self.download_detail = {}
    # 开始下载
    download_server_static(
      work_dir=self.work_dir,
      static_url_path=STATIC_DIR,
      compress=self.compress_image,
      callback=self.update_download_detail,
      stop_event=self._download_stop_event,
    )
    # 下载任务结束后切换按钮显示
    time.sleep(0.5)
    self.downloading_signal.emit('READY')
    # 清空下载详情数据
    self.download_detail = {}

  # 强制终止 mock 服务子进程并清理引用
  def _terminate_mock_process(self, reason: str, timeout: int = 3) -> None:
    if self._mock_server_process is None:
      return
    if self._mock_server_process.is_alive():
      APP_LOGGER.warning(f'{reason}，强制终止子进程！port={self.server_port}')
      self._mock_server_process.terminate()
      self._mock_server_process.join(timeout=timeout)
    self._mock_server_process = None

  # 启动mock服务
  @create_thread
  def start_server(self) -> None:
    # 网络监听端口检查
    if is_local_port_occupied(self.server_port):
      self.message_dialog_signal.emit(
        'critical',
        '端口检查',
        f'{self.server_port} 端口已被占用，启动 mock 服务失败！',
      )
      self.server_status_signal.emit('READY')
      return

    server_config = {
      "work_dir": self.work_dir,
      "port": self.server_port,
      "response_delay": self.response_delay,
      "static_load_speed": self.static_load_speed,
    }
    server_process = Process(
      target=server_process_start,
      args=(server_config, get_log_queue()),
      name='mock_server',
      daemon=True,
    )
    self._mock_server_process = server_process

    server_process.start()
    time.sleep(1)
    result: bool = is_local_server_running(
      port=self.server_port,
      retry=20,
      retry_condition='NOT_RUNNING',
      caller='MOCK_SERVER_START'
    )
    APP_LOGGER.info(f"点击启动 MOCK_SERVER 后检测服务当前是否运行：{result}")
    time.sleep(0.5)
    if result:
      self.server_status_signal.emit('RUNNING')
    else:
      # 启动失败，终止子进程避免孤儿进程阻止主进程退出
      self._terminate_mock_process(reason='MOCK_SERVER 启动检测失败')
      self.message_dialog_signal.emit(
        'critical',
        '启动失败',
        f'MOCK_SERVER 启动失败，请检查日志！port={self.server_port}',
      )
      self.server_status_signal.emit('READY')

  # 停止mock服务（同步）
  def _stop_server(self) -> None:
    @error_catch(log=False)
    def shutdown():
      """这个请求发送到 mock 服务后，会触发关闭服务进程，没有响应一定会报错，这里就不打印捕获错误信息了"""
      requests.post(f'http://127.0.0.1:{self.server_port}/system/shutdown')

    shutdown()
    time.sleep(1)
    result: bool = is_local_server_running(
      port=self.server_port,
      retry=20,
      retry_condition='RUNNING',
      caller='MOCK_SERVER_STOP'
    )
    APP_LOGGER.info(f"点击停止 MOCK_SERVER 后检测服务当前是否运行：{result}")
    time.sleep(0.5)
    if result:
      self.message_dialog_signal.emit(
        'critical',
        '停止失败',
        f'MOCK_SERVER 停止失败，服务仍在运行！port={self.server_port}',
      )
      self.server_status_signal.emit('RUNNING')
    else:
      # 停止成功，清理进程引用
      self._terminate_mock_process(reason='', timeout=3)
      self.server_status_signal.emit('READY')

  # 停止mock服务
  @create_thread
  def stop_server(self) -> None:
    self._stop_server()

  # 启动 MCP 服务
  @create_thread
  def start_mcp_server(self) -> None:
    # 网络监听端口检查
    if is_local_port_occupied(self.mcp_server_port):
      self.message_dialog_signal.emit(
        'critical',
        '端口检查',
        f'{self.mcp_server_port} 端口已被占用，启动 MCP 服务失败！',
      )
      self.mcp_server_status_signal.emit('READY')
      return

    mcp_config: McpServerRunConfig = {
      "port": self.mcp_server_port,
      "work_dir": self.work_dir,
      "mcp_log": app_env.MCP_LOG,
      "app_server_port": self.app_sever_running_data.get('port', 5050),
      "mock_server_port": self.server_port,
    }
    self._mcp_stop_event = Event()
    self._mcp_server_process = start_mcp_server(mcp_config, stop_event=self._mcp_stop_event)
    time.sleep(1)
    result: bool = is_local_server_running(
      port=self.mcp_server_port,
      retry=20,
      retry_condition='NOT_RUNNING',
      caller='MCP_SERVER_START',
    )
    APP_LOGGER.info(f"点击启动 MCP_SERVER 后检测服务当前是否运行：{result}")
    time.sleep(0.5)
    if result:
      self.mcp_server_status_signal.emit('RUNNING')
    else:
      # 启动失败，终止子进程避免孤儿进程
      if self._mcp_server_process is not None and self._mcp_server_process.is_alive():
        APP_LOGGER.warning(f'MCP_SERVER 启动检测失败，强制终止子进程！port={self.mcp_server_port}')
        self._mcp_server_process.terminate()
        self._mcp_server_process.join(timeout=3)
      self._mcp_server_process = None
      self.message_dialog_signal.emit(
        'critical',
        '启动失败',
        f'MCP_SERVER 启动失败，请检查日志！port={self.mcp_server_port}',
      )
      self.mcp_server_status_signal.emit('READY')

  # 停止 MCP 服务（同步）
  def _stop_mcp_server(self) -> None:
    # 设置 stop_event 通知子进程优雅关闭
    if self._mcp_stop_event is not None:
      self._mcp_stop_event.set()

    # 等待子进程退出（带超时兜底）
    if self._mcp_server_process is not None:
      self._mcp_server_process.join(timeout=5)
      if self._mcp_server_process.is_alive():
        # 优雅关闭超时，强制终止
        APP_LOGGER.warning(f'MCP_SERVER 优雅关闭超时，强制终止！port={self.mcp_server_port}')
        self._mcp_server_process.terminate()
        self._mcp_server_process.join(timeout=3)

    # 确认端口已释放
    result: bool = is_local_server_running(
      port=self.mcp_server_port,
      retry=20,
      retry_condition='RUNNING',
      caller='MCP_SERVER_STOP',
    )
    APP_LOGGER.info(f"点击停止 MCP_SERVER 后检测服务当前是否运行：{result}")
    # 清理引用
    self._mcp_stop_event = None
    self._mcp_server_process = None
    if result:
      self.message_dialog_signal.emit(
        'critical',
        '停止失败',
        f'MCP_SERVER 停止失败，服务仍在运行！port={self.mcp_server_port}',
      )
      self.mcp_server_status_signal.emit('RUNNING')
    else:
      self.mcp_server_status_signal.emit('READY')

  # 停止 MCP 服务
  @create_thread
  def stop_mcp_server(self) -> None:
    self._stop_mcp_server()

  # 停止 APP_SERVER 服务（同步）
  def _stop_app_server(self) -> None:
    # 检查 APP_SERVER 是否正常启动
    if not is_app_server_running(self.app_sever_running_data):
      return

    @error_catch(log=False)
    def shutdown():
      app_sever_port = self.app_sever_running_data.get('port', 5050)
      """这个请求发送到 APP_SERVER 服务后，会触发关闭服务进程，没有响应一定会报错，这里就不打印捕获错误信息了"""
      requests.post(f'http://127.0.0.1:{app_sever_port}/system/shutdown')

    shutdown()

  # 停止 APP_SERVER 服务
  @create_thread
  def stop_app_server(self) -> None:
    self._stop_app_server()

  # 显示退出蒙层
  def _show_exit_overlay(self) -> None:
    if self._exit_overlay is not None:
      return
    overlay = QFrame(self)
    overlay.setObjectName('exitOverlay')
    overlay.setStyleSheet(OVERLAY)
    layout = QVBoxLayout(overlay)
    layout.setAlignment(Qt.AlignCenter)

    card = QFrame(overlay)
    card.setStyleSheet(CARD_PANEL)
    card_layout = QVBoxLayout(card)
    card_layout.setContentsMargins(30, 30, 30, 30)
    card_layout.setSpacing(16)

    tip_label = QLabel('正在关闭应用…', card)
    tip_label.setAlignment(Qt.AlignCenter)
    tip_label.setStyleSheet(TIP_LABEL)
    self._exit_tip_label = tip_label

    progress_bar = QProgressBar(card)
    progress_bar.setRange(0, 0)
    progress_bar.setFixedWidth(240)
    progress_bar.setTextVisible(False)
    progress_bar.setStyleSheet(PROGRESS_BAR)

    card_layout.addWidget(tip_label)
    card_layout.addWidget(progress_bar, alignment=Qt.AlignCenter)
    layout.addWidget(card)

    overlay.setGeometry(self.rect())
    overlay.raise_()
    overlay.show()
    self._exit_overlay = overlay

  # 退出清理进度槽（主线程）
  def _on_cleanup_progress(self, tip: str) -> None:
    if self._exit_tip_label is not None:
      self._exit_tip_label.setText(tip)

  # 子线程中执行停止服务（阻塞逻辑不卡 UI）
  def _cleanup_in_thread(self) -> None:
    # 停止下载线程
    if self.download_status in ('DOWNLOAD', 'STOP_WAIT'):
      self.cleanup_progress_signal.emit('正在停止下载…')
      self._download_stop_event.set()
      # 等待下载线程退出循环
      time.sleep(1)
    if self.mitmproxy_server_status == 'RUNNING':
      self.cleanup_progress_signal.emit('正在清理抓包服务…')
      self._stop_catch_server()
    elif self.mitmproxy_process is not None and self.mitmproxy_process.is_alive():
      self.cleanup_progress_signal.emit('正在清理抓包服务…')
      self._terminate_mitmproxy_process(reason='退出清理：检测到 mitmproxy 孤儿子进程仍在运行', timeout=5)
    # 兜底：抓包进程已死但托管浏览器仍存活的边界（Job Object 之外的正常退出路径）
    self._terminate_managed_browser()
    if self.server_status == 'RUNNING':
      self.cleanup_progress_signal.emit('正在清理 Mock 服务…')
      self._stop_server()
    elif self._mock_server_process is not None and self._mock_server_process.is_alive():
      # 启动检测失败但子进程仍在运行（孤儿进程），强制终止
      self.cleanup_progress_signal.emit('正在清理 Mock 服务…')
      self._terminate_mock_process(reason='退出清理：检测到 MOCK_SERVER 孤儿子进程仍在运行', timeout=5)
    if self.mcp_server_status == 'RUNNING':
      self.cleanup_progress_signal.emit('正在清理 MCP 服务…')
      self._stop_mcp_server()
    elif self._mcp_server_process is not None and self._mcp_server_process.is_alive():
      self.cleanup_progress_signal.emit('正在清理 MCP 服务…')
      if self._mcp_stop_event is not None:
        self._mcp_stop_event.set()
      self._mcp_server_process.join(timeout=5)
      if self._mcp_server_process.is_alive():
        self._mcp_server_process.terminate()
        self._mcp_server_process.join(timeout=3)
      self._mcp_stop_event = None
      self._mcp_server_process = None
    if is_app_server_running(self.app_sever_running_data):
      self.cleanup_progress_signal.emit('正在清理 APP 服务…')
      self._stop_app_server()
    # 子进程已清理完毕，停掉日志 listener 排空已入队的子进程记录
    try:
      shutdown_logging()
    except Exception:
      pass
    self.cleanup_progress_signal.emit('正在关闭数据库…')
    time.sleep(0.5)
    # 退出兜底：若事件循环因存活的 WebView 等原因未能退出，超时强制结束进程
    def _force_exit() -> None:
      APP_LOGGER.warning('退出兜底看门狗触发：Qt 事件循环未在限定时间内退出，强制结束进程')
      os._exit(0)
    watchdog = threading.Timer(8, _force_exit)
    watchdog.daemon = True
    watchdog.start()
    self.cleanup_done_signal.emit()

  # 退出清理完成槽（主线程）
  def _on_cleanup_done(self) -> None:
    # 先隐藏托盘图标：进程退出不 hide 会在 Windows 托盘留幽灵图标
    if self._tray is not None:
      self._tray.hide()
    MockDBCache.close_all()
    CaptureDBCache.close_all()
    if self._exit_tip_label is not None:
      self._exit_tip_label.setText('正在退出应用…')
    # 先销毁仍存活的 WebView 弹窗，让 QtWebEngine 在事件循环存活期间有序析构
    for widget in QApplication.topLevelWidgets():
      if isinstance(widget, (MitmproxyDataEditDialog, DownloadProxyConfigDialog, CaptureConfigEditDialog)):
        widget.close()
        widget.deleteLater()
    QApplication.instance().processEvents()
    # 标记清理完成：放行 QApplication.quit() 派发给本窗口的关闭事件
    self._exit_finished = True
    APP_LOGGER.info('退出清理完成，正在退出应用')
    QApplication.quit()

  # 重写弹窗关闭事件
  def closeEvent(self, event: QCloseEvent) -> None:
    # 退出清理已完成：接受 Qt 退出路径派发的关闭事件（否则 ignore 会取消整个 quit）
    if self._exit_finished:
      event.accept()
      return
    # 退出清理进行中：忽略重复关闭请求，避免打断清理流程
    if self._exit_overlay is not None:
      event.ignore()
      return

    # 一次性消费退出标志：普通点 X 切桌宠；置位路径（文件菜单/桌宠菜单退出）走确认流程
    # 读出即清零，避免确认框点"否"后标志残留导致无法再次进入桌宠
    force_quit = self._force_quit
    self._force_quit = False
    if not force_quit:
      event.ignore()
      self.enter_pet_mode()
      return

    confirmed = msg_question(self, '消息', '确定要退出吗？')

    if confirmed:
      event.ignore()
      self._show_exit_overlay()
      threading.Thread(target=self._cleanup_in_thread, daemon=True).start()
    else:
      event.ignore()

  # 蒙层跟随窗口大小变化
  def resizeEvent(self, event: QResizeEvent) -> None:
    super().resizeEvent(event)
    # 同 init：resize 期间子控件布局尚未结算，延迟到下一事件周期量宽
    QTimer.singleShot(0, self._refresh_work_dir_display)
    if self._exit_overlay is not None:
      self._exit_overlay.setGeometry(self.rect())

  # 创建桌宠窗口：模型已配置才走 Live2D 渲染层（参数走 system/pet_model.json）；
  # 未配置直接图标球（beta 收敛：无内嵌兜底，未配置=正常态），已配置但加载失败同样降级
  def _create_pet(self) -> QWidget:
    pet_config = load_pet_model_config()
    if not pet_config.get('model_json'):
      return DesktopPetWindow(
        on_restore=self.exit_pet_mode,
        on_quit=self.quit_from_pet,
        on_build_menu=self._build_pet_service_menu,
      )
    try:
      from qt_win.live2d_pet import Live2DPetWindow
      return Live2DPetWindow(
        on_restore=self.exit_pet_mode,
        on_quit=self.quit_from_pet,
        on_build_menu=self._build_pet_service_menu,
        **pet_config,
      )
    except Exception as e:
      APP_LOGGER.warning(f'Live2D 初始化失败，降级占位球：{e}')
      return DesktopPetWindow(
        on_restore=self.exit_pet_mode,
        on_quit=self.quit_from_pet,
        on_build_menu=self._build_pet_service_menu,
      )

  # 创建托盘图标（懒建，无托盘环境降级跳过）；进程退出前必 hide，防 Windows 幽灵图标
  def _ensure_tray(self) -> None:
    if self._tray is not None or not QSystemTrayIcon.isSystemTrayAvailable():
      return
    tray = QSystemTrayIcon(QIcon(app_env.APP_ICON), self)
    tray.setToolTip('mock-api-server')
    # 持久菜单：每次弹出前 aboutToShow 重建，防服务项快照过期
    menu = QMenu()
    apply_pet_menu_style(menu)
    menu.aboutToShow.connect(self._rebuild_tray_menu)
    tray.setContextMenu(menu)
    tray.activated.connect(self._on_tray_activated)
    QApplication.instance().aboutToQuit.connect(tray.hide)
    self._tray = tray

  # 托盘左键/双击 → 恢复主面板
  def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
    if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
      self.exit_pet_mode()

  # 托盘菜单每次弹出前重建：服务项 + 打开主面板/退出/强制退出
  def _rebuild_tray_menu(self) -> None:
    if self._tray is None:
      return
    menu = self._tray.contextMenu()
    menu.clear()
    self._build_pet_service_menu(menu)
    menu.addSeparator()
    open_action = menu.addAction(make_pet_menu_icon('window'), '打开主面板')
    open_action.triggered.connect(self.exit_pet_mode)
    quit_action = menu.addAction(make_pet_menu_icon('power'), '退出')
    quit_action.triggered.connect(self.quit_from_pet)
    kill_action = menu.addAction(make_pet_menu_icon('kill', qc('ICON_DANGER')), '强制退出')
    kill_action.triggered.connect(self._force_kill)

  # 强制退出：跳过全部确认与清理立即杀死进程（正常流程失效时的最后手段；daemon 子进程随进程消亡）
  def _force_kill(self) -> None:
    os._exit(0)

  # 进入桌宠模式：隐藏主面板并显示桌宠（服务为独立子进程不受影响）
  # 模型配置变化时销毁旧桌宠重建：换模型免重启，GL 重载仅发生在配置真变时
  def enter_pet_mode(self) -> None:
    self.hide()
    self._ensure_tray()
    if self._tray is not None:
      self._tray.show()
    ensure_pet_model_config()
    cfg_key = json.dumps(load_pet_model_config(), sort_keys=True)
    if self._pet is not None and self._pet_cfg_key != cfg_key:
      self._pet.hide()
      self._pet.deleteLater()
      self._pet = None
    if self._pet is None:
      self._pet = self._create_pet()
      self._pet_cfg_key = cfg_key
      self._pet.move_to_corner()
    self._pet.show()
    # Live2D 的 GL 初始化在 show() 时才执行，失败则降级占位球
    if getattr(self._pet, 'init_failed', False):
      APP_LOGGER.warning('Live2D 渲染初始化失败，降级占位球')
      self._pet.hide()
      self._pet.deleteLater()
      self._pet = DesktopPetWindow(
        on_restore=self.exit_pet_mode,
        on_quit=self.quit_from_pet,
        on_build_menu=self._build_pet_service_menu,
      )
      self._pet.move_to_corner()
      self._pet.show()

  # 桌宠菜单服务项定义：(标识, 状态字段, 切换方法, 显示名)
  _PET_SERVICES = (
    ('mock', 'server_status', 'server_button_click', '服务'),
    ('catch', 'mitmproxy_server_status', 'catch_server_button_click', '抓包服务'),
    ('mcp', 'mcp_server_status', 'mcp_server_button_click', 'MCP服务'),
  )

  # 桌宠右键菜单服务项：建 action + 连入口（一次性），初始填充与定时刷新共用刷新函数
  # 菜单开着时服务状态仍会变化（启动/停止是秒级过程），挂 500ms 定时器刷新到菜单关闭
  def _build_pet_service_menu(self, menu: QMenu) -> None:
    actions: Dict[str, QAction] = {}
    for name, _status_attr, handler_name, _label in self._PET_SERVICES:
      action = menu.addAction(make_pet_menu_icon('dot', qc('STATUS_OFF')), '')
      action.triggered.connect(getattr(self, handler_name))
      actions[name] = action
    self._refresh_pet_service_items(actions)
    # timer 父对象为 menu：菜单销毁时随之停止；托盘菜单持久复用，靠 aboutToHide 自清防累积
    timer = QTimer(menu)
    timer.setInterval(500)
    timer.timeout.connect(lambda: self._refresh_pet_service_items(actions))
    menu.aboutToHide.connect(timer.stop)
    menu.aboutToHide.connect(timer.deleteLater)
    timer.start()

  # 刷新服务项的文本/状态点/可用性（文本和禁用态都随状态字段变化）
  def _refresh_pet_service_items(self, actions: Dict[str, QAction]) -> None:
    for name, status_attr, _handler_name, label in self._PET_SERVICES:
      status = getattr(self, status_attr)
      if status == 'RUNNING':
        text, color = f'停止{label}', qc('STATUS_ON')
      elif status == 'START_WAIT':
        text, color = '正在启动...', qc('STATUS_WAIT')
      elif status == 'STOP_WAIT':
        text, color = '正在停止...', qc('STATUS_WAIT')
      else:
        text, color = f'启动{label}', qc('STATUS_OFF')
      action = actions[name]
      action.setText(text)
      action.setIcon(make_pet_menu_icon('dot', color))
      action.setEnabled(self._service_enabled(name))

  # 跨服务禁用矩阵单源：抓包需 mock/MCP 全停；mock、MCP 各需抓包停；自身过渡态一律禁用
  # 主面板按钮（_refresh_service_button_states）与桌宠菜单项共用
  def _service_enabled(self, name: str) -> bool:
    if name == 'mock':
      status = self.server_status
    elif name == 'catch':
      status = self.mitmproxy_server_status
    else:
      status = self.mcp_server_status
    if status in ('START_WAIT', 'STOP_WAIT'):
      return False
    if name == 'catch':
      return self.server_status == 'READY' and self.mcp_server_status == 'READY'
    return self.mitmproxy_server_status == 'READY'

  # 退出桌宠模式：隐藏小球并恢复主面板（Qt 自动还原几何位置）
  def exit_pet_mode(self) -> None:
    if self._pet is not None:
      self._pet.hide()
    if self._tray is not None:
      self._tray.hide()
    self.show()
    self.raise_()
    self.activateWindow()

  # 退出应用：置退出标志并触发关闭，走现有退出流程（确认框 + 清理蒙层）
  def quit_app(self) -> None:
    self._force_quit = True
    self.close()

  # 桌宠菜单"退出"：恢复主面板并走现有退出流程
  def quit_from_pet(self) -> None:
    if self._pet is not None:
      self._pet.hide()
    self.show()
    self.raise_()
    self.activateWindow()
    self.quit_app()
