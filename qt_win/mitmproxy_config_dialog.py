# -*- coding: utf-8 -*-
import copy
import html
import os
import shutil
import textwrap
from typing import Optional

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import (
  QCheckBox,
  QDialog,
  QFileDialog,
  QLabel,
  QListView,
  QPushButton,
  QVBoxLayout,
  QWidget,
)

from app_types.app_gui_types import AppServerRunningData
from config.work_file import DEFAULT_WORK_DIR, MITMPROXY_CONFIG_PATH, WORK_FILE_DICT
from lib.logger_lib import APP_LOGGER
from lib.managed_browser_lib import (
  BROWSER_DISPLAY_NAMES,
  MANAGED_BROWSER_KINDS,
  get_profile_dir,
  list_profile_kinds,
)
from lib.utils_lib import ConfigFileManager
from qt_ui.common_style import CHECK_BOX, COMBO_DROP_VIEW, DIALOG_BASE, button_group
from qt_ui.list_edit_module.module import ListEditModule
from qt_ui.message_box import msg_error, msg_info
from qt_ui.mitmproxy_config_win import mitmproxy_config_win_style
from qt_ui.mitmproxy_config_win.win_ui import Ui_Dialog
from qt_win.capture_config_edit_dialog import CaptureConfigEditDialog


# 重置托管浏览器数据的勾选弹窗：每个存在 profile 的 kind 一条 checkbox（默认全勾），
# 未勾任何项时确定置灰；selected_kinds() 返回勾选结果
class ManagedBrowserResetDialog(QDialog):
  def __init__(self, kinds, parent=None) -> None:
    super().__init__(parent)
    self.setWindowTitle('重置托管浏览器数据')
    self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
    # DIALOG_BASE 底色走 #Dialog objectName 选择器（与 .ui 根控件同名约定）
    self.setObjectName('Dialog')
    self.setStyleSheet(
      DIALOG_BASE + CHECK_BOX + button_group('#resetConfirmPushButton', '#resetCancelPushButton'))
    font = self.font()
    font.setPointSize(10)
    tip = QLabel('勾选要清空的托管浏览器数据（登录态等）：', self)
    tip.setGeometry(20, 16, 280, 24)
    tip.setFont(font)
    self._check_boxes = {}
    for i, kind in enumerate(kinds):
      cb = QCheckBox(BROWSER_DISPLAY_NAMES[kind], self)
      cb.setGeometry(24, 46 + i * 32, 200, 28)
      cb.setFont(font)
      cb.setChecked(True)
      cb.stateChanged.connect(self._refresh_confirm)
      self._check_boxes[kind] = cb
    btn_y = 56 + len(kinds) * 32
    self.setFixedSize(320, btn_y + 48)
    self._confirm_btn = QPushButton('确定', self)
    self._confirm_btn.setObjectName('resetConfirmPushButton')
    self._confirm_btn.setGeometry(232, btn_y, 71, 30)
    self._confirm_btn.setFont(font)
    self._confirm_btn.clicked.connect(self.accept)
    cancel_btn = QPushButton('取消', self)
    cancel_btn.setObjectName('resetCancelPushButton')
    cancel_btn.setGeometry(152, btn_y, 71, 30)
    cancel_btn.setFont(font)
    cancel_btn.clicked.connect(self.reject)

  def _refresh_confirm(self) -> None:
    self._confirm_btn.setEnabled(any(cb.isChecked() for cb in self._check_boxes.values()))

  def selected_kinds(self):
    return [k for k, cb in self._check_boxes.items() if cb.isChecked()]


# 抓包配置弹窗
class MitmproxyConfigDialog(QDialog, Ui_Dialog):
  def __init__(
      self,
      work_dir: str = DEFAULT_WORK_DIR,
      app_sever_running_data: Optional[AppServerRunningData] = None,
      main_window: Optional[QWidget] = None,
  ) -> None:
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
    # APP_SERVER 运行数据（监控与投递配置 webview 弹窗的 base url 解析用）
    self.app_sever_running_data: Optional[AppServerRunningData] = app_sever_running_data
    # 主窗口引用（webview 子弹窗的宿主锚点：webengine 视图须活到退出拆解路径）
    self._main_window: Optional[QWidget] = main_window
    # http_path 编辑模组
    self.http_path_edit_weight: Optional[ListEditModule] = None
    # static_path 编辑模组
    self.static_path_edit_weight: Optional[ListEditModule] = None
    # devin_path 真值（输入框禁用态只放 elide 展示，读写一律走本 member）
    self._devin_path: str = ''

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

    # 录制/触发两个订阅开关回填（缺失/非法回落：录制勾、监控不勾）
    capture_record = self.mitmproxy_config_manager.get(key='capture_record')
    self.captureRecordCheckBox.setChecked(capture_record is not False)
    capture_watch = self.mitmproxy_config_manager.get(key='capture_watch')
    self.captureWatchCheckBox.setChecked(capture_watch is True)
    self.captureWatchCheckBox.setToolTip(
      '命中 capture.db 已启用规则的请求产生监控事件；开启后「投递到 agent」可选')

    # agent 投递总闸回填（dict.enabled；缺失/非法回落不勾选；投递是付费副作用，安全向默认）
    agent_dispatch = self.mitmproxy_config_manager.get(key='agent_dispatch')
    self.agentDispatchCheckBox.setChecked(
      isinstance(agent_dispatch, dict) and agent_dispatch.get('enabled') is True)
    self.agentDispatchCheckBox.setEnabled(capture_watch is True)
    # devin_path 环境键回填（dict 域；非 str/缺失回落空串 = 自动探测）
    devin_path = agent_dispatch.get('devin_path', '') if isinstance(agent_dispatch, dict) else ''
    self._devin_path = devin_path if isinstance(devin_path, str) else ''
    self._refresh_devin_path_display()
    # 禁态原因 hint：投递受监控订阅门控（禁用控件不出 tooltip，原因常驻明示；显隐联动见 add_events）
    self._dispatch_hint = QLabel('※ 投递到 agent 需先开启监控规则触发', self)
    self._dispatch_hint.setObjectName('dispatchHintLabel')
    self._dispatch_hint.setGeometry(20, 614, 225, 30)
    self._dispatch_hint.setVisible(capture_watch is not True)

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
    # 录制关态时名下控件（过滤条件/边抓边存/阈值）置灰
    self._refresh_record_widgets()

  def add_events(self) -> None:
    self.confirmPushButton.clicked.connect(self.confirm)
    self.resetManagedBrowserButton.clicked.connect(self.reset_managed_browser)
    self.captureConfigPushButton.clicked.connect(self.open_capture_config_edit)
    # 开关关态时档位下拉置灰（保留显示值）
    self.managedBrowserCheckBox.toggled.connect(self.managedBrowserKindComboBox.setEnabled)
    # 录制订阅关闭时其名下控件一并禁用（归属式置灰：控件属于录制侧，与触发订阅无关）
    self.captureRecordCheckBox.toggled.connect(self._refresh_record_widgets)
    # 监控关闭时投递总闸置灰（无事件源投递无意义；保留勾选值）
    self.captureWatchCheckBox.toggled.connect(self.agentDispatchCheckBox.setEnabled)
    # 禁态 hint 随监控开关同步显隐（toggled(bool) 与 setHidden(bool) 签名匹配直连）
    self.captureWatchCheckBox.toggled.connect(self._dispatch_hint.setHidden)
    self.devinPathPickButton.clicked.connect(self.pick_devin_path)
    self.devinPathClearButton.clicked.connect(self.clear_devin_path)

  # 打开「监控与投递配置」webview 弹窗（capture.db 三实体管理；watch 关也可预配置）
  # 宿主锚定主窗口而非本弹窗：webview 视图活到退出经 _on_cleanup_done 有序拆解；
  # 中途销毁 QWebEngineView 的 GPU/IPC teardown 在 Windows 可挂 GUI 线程（假死根因）。
  # findChild 复用会话实例：关=hide 后再开复弹，不重复建窗。
  # ApplicationModal 阻塞全应用顶层窗——WindowModal 只阻塞锚点层级（主窗口），
  # 本弹窗是无父顶级不在其内仍可点；真父子挂靠需 reparent 兜底父 GC 连坐，弃用
  def open_capture_config_edit(self) -> None:
    anchor = self._main_window or self
    dialog = anchor.findChild(CaptureConfigEditDialog)
    if dialog is None:
      dialog = CaptureConfigEditDialog(
        parent=anchor,
        work_dir=self.work_dir,
        app_sever_running_data=self.app_sever_running_data,
      )
      dialog.setWindowModality(Qt.ApplicationModal)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()

  # 录制订阅控件置灰矩阵：录制关闭时其名下控件（过滤条件/边抓边存/阈值）一并禁用
  def _refresh_record_widgets(self) -> None:
    enabled = self.captureRecordCheckBox.isChecked()
    for w in (
      self.http_path_edit_weight,
      self.static_path_edit_weight,
      self.incrementalSaveCheckBox,
      self.flushBatchSizeLabel,
      self.flushBatchSizeSpinBox,
    ):
      if w is not None:
        w.setEnabled(enabled)

  def confirm(self) -> None:
    # 订阅开关守卫：录制/触发至少启用一项（双全关 = 无任何消费者的纯代理会话）
    if not self.captureRecordCheckBox.isChecked() and not self.captureWatchCheckBox.isChecked():
      msg_error(self, '抓包配置', '录制与监控至少启用一项！')
      return
    # devin_path 软检：非空且文件不存在提示但仍写库（装配时回落自动探测）
    # 真值读 member——输入框禁用态只放 elide 展示，text() 可能是省略形态
    devin_path = self._devin_path.strip()
    if devin_path and not os.path.isfile(devin_path):
      msg_info(self, '抓包配置', 'devin 路径指向的文件不存在，仍会保存；装配时将回落自动探测。')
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
    self.mitmproxy_config_manager.set(
      key='capture_record',
      value=self.captureRecordCheckBox.isChecked(),
    )
    self.mitmproxy_config_manager.set(
      key='capture_watch',
      value=self.captureWatchCheckBox.isChecked(),
    )
    # agent_dispatch 为对象域（enabled + devin_path 等环境键）：读改写保住其余键
    agent_dispatch = self.mitmproxy_config_manager.get(key='agent_dispatch')
    agent_dispatch = dict(agent_dispatch) if isinstance(agent_dispatch, dict) else {}
    agent_dispatch['enabled'] = self.agentDispatchCheckBox.isChecked()
    agent_dispatch['devin_path'] = devin_path
    self.mitmproxy_config_manager.set(key='agent_dispatch', value=agent_dispatch)
    self.close()

  # devin 可执行文件选择：QFileDialog 回填 member + 省略态刷新（输入框禁用不可手改）
  def pick_devin_path(self) -> None:
    path, _selected = QFileDialog.getOpenFileName(
      self, '选择 devin 可执行文件', self._devin_path, 'Executable (*.exe)')
    if path:
      self._devin_path = path
      self._refresh_devin_path_display()

  # 清空回自动探测（空 = env 键缺省；只读输入的唯一回退通道）
  def clear_devin_path(self) -> None:
    self._devin_path = ''
    self._refresh_devin_path_display()

  # devin_path 展示刷新：禁用态 QLineEdit 无原生 elide，用 fontMetrics 末尾省略
  # （主面板 serverWorkDirLineEdit 同款；真值存 _devin_path，输入框只放展示态）
  def _refresh_devin_path_display(self) -> None:
    edit = self.devinPathLineEdit
    if not self._devin_path:
      edit.setText('')
      edit.setToolTip('未配置：自动探测（PATH → 常见安装位）')
      return
    elided = edit.fontMetrics().elidedText(self._devin_path, Qt.ElideRight, max(0, edit.width() - 24))
    edit.setText(elided)
    # tooltip 手动 <br> 换行：富文本 tooltip 配合 app 级样式，长路径不再单行撑出屏
    edit.setToolTip('<br>'.join(textwrap.wrap(html.escape(self._devin_path), 56)))

  # 重置托管浏览器数据：勾选弹窗选 kind 逐删；文件锁报错并入占用提示
  def reset_managed_browser(self) -> None:
    kinds = list_profile_kinds(self.work_dir)
    if not kinds:
      msg_info(self, '托管浏览器', '托管浏览器无数据可重置')
      return
    dialog = ManagedBrowserResetDialog(kinds, self)
    if dialog.exec() != QDialog.DialogCode.Accepted:
      return
    selected = dialog.selected_kinds()
    failures = []
    for kind in selected:
      try:
        shutil.rmtree(get_profile_dir(self.work_dir, kind))
      except Exception as e:
        APP_LOGGER.error(f'托管浏览器 {kind} 数据重置失败：{e}')
        failures.append(BROWSER_DISPLAY_NAMES[kind])
    # chrome 勾选时顺带清 per-kind 改造前的根散件（老 profile 遗留，仅 Chrome 有历史包袱）
    if 'chrome' in selected and not self._sweep_profile_base_strays():
      failures.append('Chrome 遗留数据')
    if not failures:
      names = ' / '.join(BROWSER_DISPLAY_NAMES[k] for k in selected)
      msg_info(self, '托管浏览器', f'{names} 数据已重置')
    else:
      msg_error(self, '托管浏览器', f'{"、".join(failures)} 删除失败，可能有托管浏览器进程占用，请关闭后重试！')

  # 清扫 profile 父目录根的非 kind 散件（per-kind 改造前的老 profile 文件）；全清返回 True
  def _sweep_profile_base_strays(self) -> bool:
    base = get_profile_dir(self.work_dir)
    if not os.path.isdir(base):
      return True
    ok = True
    for entry in os.scandir(base):
      if entry.name in BROWSER_DISPLAY_NAMES:
        continue
      try:
        if entry.is_dir(follow_symlinks=False):
          shutil.rmtree(entry.path)
        else:
          os.remove(entry.path)
      except Exception:
        ok = False
    return ok
