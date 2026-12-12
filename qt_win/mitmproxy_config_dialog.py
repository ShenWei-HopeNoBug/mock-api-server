# -*- coding: utf-8 -*-
import copy
import os
import shutil
from typing import Optional

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QDialog, QListView, QVBoxLayout, QWidget

from config.work_file import DEFAULT_WORK_DIR, MITMPROXY_CONFIG_PATH, WORK_FILE_DICT
from lib.logger_lib import APP_LOGGER
from lib.managed_browser_lib import MANAGED_BROWSER_KINDS, get_profile_dir
from lib.utils_lib import ConfigFileManager
from qt_ui.common_style import COMBO_DROP_VIEW
from qt_ui.list_edit_module.module import ListEditModule
from qt_ui.message_box import msg_error, msg_info, msg_question
from qt_ui.mitmproxy_config_win import mitmproxy_config_win_style
from qt_ui.mitmproxy_config_win.win_ui import Ui_Dialog


# 抓包配置弹窗
class MitmproxyConfigDialog(QDialog, Ui_Dialog):
  def __init__(self, work_dir: str = DEFAULT_WORK_DIR) -> None:
    super().__init__()
    # 当前配置文件地址
    mitmproxy_config_path = os.path.join(r'{}{}'.format(work_dir, MITMPROXY_CONFIG_PATH))
    mitmproxy_config = WORK_FILE_DICT.get('MITMPROXY_CONFIG', {})
    init_config = copy.deepcopy(mitmproxy_config.get("default", {}))
    mitmproxy_config_manager = ConfigFileManager(
      path=mitmproxy_config_path,
      config=init_config,
    )
    mitmproxy_config_manager.init(replace=False)

    # 抓包配置文件读写管理器
    self.mitmproxy_config_manager: ConfigFileManager = mitmproxy_config_manager
    # 工作目录（托管浏览器 profile 重置定位用）
    self.work_dir: str = work_dir
    # http_path 编辑模组
    self.http_path_edit_weight: Optional[ListEditModule] = None
    # static_path 编辑模组
    self.static_path_edit_weight: Optional[ListEditModule] = None

    self.init_ui()
    self.add_events()

  def init_ui(self) -> None:
    self.setupUi(self)
    self.setFixedSize(self.width(), self.height())
    self.setWindowOpacity(0.95)
    self.setStyleSheet(mitmproxy_config_win_style.window)
    # 隐藏帮助问号按钮
    self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
    self.setWindowTitle('抓包配置')

    # 列表初始化数据
    include_path = self.mitmproxy_config_manager.get_list(key='include_path')
    static_include_path = self.mitmproxy_config_manager.get_list(key='static_include_path')

    # 边抓边存开关与攒批阈值回填（缺失/非法值回落默认：关 / 20）
    incremental_save = self.mitmproxy_config_manager.get(key='incremental_save')
    self.incrementalSaveCheckBox.setChecked(incremental_save is True)
    flush_batch_size = self.mitmproxy_config_manager.get(key='flush_batch_size')
    if not isinstance(flush_batch_size, int) or isinstance(flush_batch_size, bool) or flush_batch_size <= 0:
      flush_batch_size = 20
    self.flushBatchSizeSpinBox.setValue(flush_batch_size)

    # 托管浏览器开关回填（缺失/非法值回落不勾选）
    managed_browser = self.mitmproxy_config_manager.get(key='managed_browser')
    self.managedBrowserCheckBox.setChecked(managed_browser is True)
    self.managedBrowserCheckBox.setToolTip('独立 Chrome/Edge 窗口，免装代理插件与 CA 证书')
    self.resetManagedBrowserButton.setToolTip('清空托管浏览器数据（登录态等），用于重新录制需登录的站点')

    # 托管浏览器探测档位回填（combobox 项序与 MANAGED_BROWSER_KINDS 一一对应；缺失/非法回落 auto）
    managed_browser_kind = self.mitmproxy_config_manager.get(key='managed_browser_kind')
    kind_index = MANAGED_BROWSER_KINDS.index(managed_browser_kind) if managed_browser_kind in MANAGED_BROWSER_KINDS else 0
    self.managedBrowserKindComboBox.setCurrentIndex(kind_index)
    self.managedBrowserKindComboBox.setToolTip('显式档位为严格探测：选中浏览器未安装时不回落另一款')
    self.managedBrowserKindComboBox.setEnabled(managed_browser is True)
    # 使用 QListView 作为下拉视图，确保 ::item 样式生效（同 server_config_dialog 先例）
    kind_list_view = QListView()
    kind_list_view.setStyleSheet(COMBO_DROP_VIEW)
    self.managedBrowserKindComboBox.setView(kind_list_view)

    # http_path 编辑模组
    http_path_edit_weight = ListEditModule(
      self,
      init_list=include_path,
      label_text='常规http请求过滤条件：',
    )
    http_path_edit_weight.listLabel.setToolTip('常规http请求链接中如果包含配置字符串，该请求就会被抓取')

    # static_path 编辑模组
    static_path_edit_weight = ListEditModule(
      self,
      init_list=static_include_path,
      label_text='静态资源请求过滤条件：',
    )
    static_path_edit_weight.listLabel.setToolTip('静态资源请求链接中如果包含配置字符串，该请求就会被抓取')

    widget = QWidget(self)
    widget.setGeometry(QRect(10, 0, 500, 400))
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(http_path_edit_weight)
    layout.addWidget(static_path_edit_weight)
    self.http_path_edit_weight = http_path_edit_weight
    self.static_path_edit_weight = static_path_edit_weight

  def add_events(self) -> None:
    self.confirmPushButton.clicked.connect(self.confirm)
    self.resetManagedBrowserButton.clicked.connect(self.reset_managed_browser)
    # 开关关态时档位下拉置灰（保留显示值）
    self.managedBrowserCheckBox.toggled.connect(self.managedBrowserKindComboBox.setEnabled)

  def confirm(self) -> None:
    self.mitmproxy_config_manager.set(
      key='include_path',
      value=self.http_path_edit_weight.get_list(),
    )
    self.mitmproxy_config_manager.set(
      key='static_include_path',
      value=self.static_path_edit_weight.get_list(),
    )
    self.mitmproxy_config_manager.set(
      key='incremental_save',
      value=self.incrementalSaveCheckBox.isChecked(),
    )
    self.mitmproxy_config_manager.set(
      key='flush_batch_size',
      value=self.flushBatchSizeSpinBox.value(),
    )
    self.mitmproxy_config_manager.set(
      key='managed_browser',
      value=self.managedBrowserCheckBox.isChecked(),
    )
    self.mitmproxy_config_manager.set(
      key='managed_browser_kind',
      value=MANAGED_BROWSER_KINDS[self.managedBrowserKindComboBox.currentIndex()],
    )
    self.close()

  # 重置托管浏览器数据：清空 profile 目录（登录态等）；文件锁报错即占用提示
  def reset_managed_browser(self) -> None:
    profile_dir = get_profile_dir(self.work_dir)
    if not os.path.isdir(profile_dir):
      msg_info(self, '托管浏览器', '托管浏览器无数据可重置')
      return
    if not msg_question(self, '托管浏览器', '将清空托管浏览器数据（登录态等），是否继续？'):
      return
    try:
      shutil.rmtree(profile_dir)
      msg_info(self, '托管浏览器', '托管浏览器数据已重置')
    except Exception as e:
      APP_LOGGER.error(f'托管浏览器数据重置失败：{e}')
      msg_error(self, '托管浏览器', '删除失败，可能有托管浏览器进程占用，请关闭后重试！')
