# -*- coding: utf-8 -*-
# capture.db 配置管理弹窗：事件类型/规则/sink 三实体 CRUD 的 webview 宿主
#
# 桥命名空间：/capture_event_type、/capture_rule、/agent_sink、/system（通用 pick_*）。
# handler 均为 CaptureDB DAO 薄封装——写入边界校验在 DAO 层（拒写即错），
# 本层只做 params→query 映射与结果回传；快照语义：改库后重启抓包生效。
import threading
from typing import Any, ClassVar, Dict, Optional

from PySide6.QtCore import QEvent, Qt, QThread, QTimer, QUrl
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QDialog, QFileDialog, QStackedWidget, QVBoxLayout, QWidget

from app_types.agent_dispatch_types import DevinCliSinkConfig
from app_types.app_gui_types import AppServerRunningData
from app_types.db_types import OperationResult
from app_types.mitmproxy_types import (
  AgentSinkQuery,
  CaptureEventTypeQuery,
  CaptureRule,
  CaptureRuleQuery,
)
from app_types.qt_bridge_types import RequestHandler
from config.enum.BIZ_CODE import BIZ_PARAM_INVALID, BIZ_PARAM_MISSING
from config.theme import qc
from lib.agent_dispatch import resolve_devin_path
from lib.bridge_lib import BridgeDispatcher
from lib.capture import get_agent_dispatch_env, match_capture_rule
from lib.db import CaptureDB, CaptureDBCache
from lib.db.utils import _fail
from lib.decorate import error_catch
from lib.TInteractObject import TInteractObj
from lib.webview_lib import WebLoadingWidget, get_webview_dialog_config, resolve_webview_url, setup_devtools


class CaptureConfigEditDialog(QDialog):
  def __init__(
      self,
      parent: Optional[QWidget] = None,
      work_dir: str = '.',
      app_sever_running_data: Optional[AppServerRunningData] = None,
  ) -> None:
    super().__init__(parent)
    # 工作目录
    self.work_dir: str = work_dir
    self.webview: Optional[QWebEngineView] = None
    self.web_channel: Optional[QWebChannel] = None
    self.interact_obj: Optional[TInteractObj] = None
    self.loading_widget: Optional[WebLoadingWidget] = None
    self.app_sever_running_data: Optional[AppServerRunningData] = app_sever_running_data
    self._devtools_view: Optional[QWebEngineView] = None
    # 强引用持有 dispatcher：bound method 若被 GC 会断开信号连接，前端请求全部超时
    self._bridge: Optional[BridgeDispatcher['CaptureConfigEditDialog']] = None

    self.init()

  @error_catch(error_msg='监控与投递配置弹窗初始化异常')
  def init(self) -> None:
    self.setWindowTitle('监控与投递配置')
    # 生命周期对齐兄弟 webview 弹窗：parent=主窗口，关闭=hide 复用，退出经 _on_cleanup_done 拆解。
    # 不设 WA_DeleteOnClose——会话中途销毁 QWebEngineView 的 GPU/IPC teardown 可挂 GUI 线程（假死）
    self.setWindowFlag(Qt.WindowMinMaxButtonsHint, True)
    webview_dialog_config: dict = get_webview_dialog_config()
    x0 = webview_dialog_config.get('x0')
    y0 = webview_dialog_config.get('y0')
    width = webview_dialog_config.get('width')
    height = webview_dialog_config.get('height')
    zoom = webview_dialog_config.get('zoom')

    # 定位到屏幕中心
    self.setGeometry(x0, y0, width, height)

    # 创建 QWebEngineView 实例
    webview = QWebEngineView()
    # 隐藏期间 RWHV 仍按 widget 几何产帧，先撑到弹窗尺寸：
    # 否则首帧按初始小尺寸产出，loadFinished 切栈时会先闪一帧「小画面→全屏」
    webview.resize(self.contentsRect().size())

    # 禁用右键菜单
    webview.setContextMenuPolicy(Qt.CustomContextMenu)
    webview.customContextMenuRequested.connect(lambda _: None)

    current_page = webview.page()
    interact_obj = TInteractObj()
    self._bridge = BridgeDispatcher(
      send=interact_obj.send_qt2js_dict_msg,
      request_handlers=self._REQUEST_HANDLERS,
      handler_context=self,
      tag='captureConfig',
    )
    interact_obj.js2qt_signal.connect(self._bridge.dispatch)
    web_channel = QWebChannel(current_page)
    # 注册信号传递对象
    web_channel.registerObject('captureConfig', interact_obj)

    self.webview = webview
    self.web_channel = web_channel
    self.interact_obj = interact_obj

    current_page.setZoomFactor(zoom)
    current_page.setWebChannel(web_channel)
    # 底色与页面 :root 暖调背景一致，避免隐藏→显示切换时 underlay 颜色差异
    current_page.setBackgroundColor(qc('WINDOW_BG'))
    # Qt6 剪贴板双重门控：ClipboardReadWrite 授权供 navigator.clipboard.writeText，
    # JavascriptCanAccessClipboard 供前端 execCommand('copy') 回退路径
    webview.settings().setAttribute(
      QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,
      True,
    )

    def _on_feature_permission_requested(
      security_origin: QUrl,
      feature: QWebEnginePage.Feature,
    ) -> None:
      if feature == QWebEnginePage.Feature.ClipboardReadWrite:
        current_page.setFeaturePermission(
          security_origin,
          feature,
          QWebEnginePage.PermissionPolicy.PermissionGrantedByUser,
        )

    current_page.featurePermissionRequested.connect(_on_feature_permission_requested)

    # 页面入口与 hash 路由；base url 经 resolve_webview_url 统一解析
    # （app_env.WEBVIEW_BASE_URL_TEMPLATE 模板 → APP_SERVER → 离线文件兜底）
    web_route = '#/capture/rule'
    web_page_path = '/apps/configEdit/index.html'
    current_page.load(resolve_webview_url(web_page_path, web_route, self.app_sever_running_data, tag='captureConfig'))

    # 加载中占位组件
    loading_widget = WebLoadingWidget()
    self.loading_widget = loading_widget

    # QStackedWidget: 0=loading, 1=webview，页面加载完成后切换
    stack = QStackedWidget()
    stack.addWidget(loading_widget)
    stack.addWidget(self.webview)
    stack.setCurrentIndex(0)

    def _on_load_finished(ok: bool) -> None:
      if loading_widget is not None:
        loading_widget.stop()
      stack.setCurrentIndex(1)

    webview.loadFinished.connect(_on_load_finished)

    # F12 打开内嵌 DevTools——两参 setParent 保留其 Window flag（仍是独立窗，
    # 仅让父子链接管生命周期）：单参 setParent 会清 Window flag 降级为内嵌子控件
    self._devtools_view = setup_devtools(webview, self)
    self._devtools_view.setParent(self, self._devtools_view.windowFlags())

    layout = QVBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(stack)
    self.setLayout(layout)

  # --- 请求 handler：只关注业务逻辑，返回数据（经 BridgeDispatcher 统一分发） ---

  def _capture_db(self) -> CaptureDB:
    return CaptureDBCache.get(self.work_dir)

  # ---- 事件类型词表 ----

  def _handle_event_type_page(self, params: Dict[str, Any]) -> Dict[str, Any]:
    page_num = params.get('page_num', 1)
    page_size = params.get('page_size', 20)
    enabled = params.get('enabled')
    query: CaptureEventTypeQuery = {
      'code_like': params.get('code') or None,
      'name_like': params.get('name') or None,
      'enabled': enabled if isinstance(enabled, bool) else None,
    }
    db = self._capture_db()
    return {
      'list': db.list_event_types_page(query, page_num=page_num, page_size=page_size),
      'total': db.get_event_type_count(query),
      'page_num': page_num,
      'page_size': page_size,
    }

  def _handle_event_type_upsert(self, params: Dict[str, Any]) -> OperationResult:
    return self._capture_db().upsert_event_type({
      'code': params.get('code', ''),
      'name': params.get('name', ''),
      'description': params.get('description', ''),
      # enabled 透传不兜底：缺省语义在 DAO（INSERT 默认停用 / UPDATE 保留）
      'enabled': params.get('enabled'),
    })

  def _handle_event_type_delete(self, params: Dict[str, Any]) -> OperationResult:
    return self._capture_db().delete_event_type(params.get('code', ''))

  # ---- 触发规则 ----

  def _handle_rule_page(self, params: Dict[str, Any]) -> Dict[str, Any]:
    page_num = params.get('page_num', 1)
    page_size = params.get('page_size', 20)
    enabled = params.get('enabled')
    query: CaptureRuleQuery = {
      'code_like': params.get('code') or None,
      'name_like': params.get('name') or None,
      'event_type': params.get('event_type') or None,
      'sink_code': params.get('sink_code') or None,
      'enabled': enabled if isinstance(enabled, bool) else None,
      'url_like': params.get('url') or None,
      'method': params.get('method') or None,
      'create_start_time': params.get('create_start_time') or None,
      'create_end_time': params.get('create_end_time') or None,
    }
    db = self._capture_db()
    return {
      'list': db.list_rules_page(query, page_num=page_num, page_size=page_size),
      'total': db.get_rule_count(query),
      'page_num': page_num,
      'page_size': page_size,
    }

  # params 即 CaptureRule dict 全量（trigger/event/dispatch 三层原样透传 DAO 校验）
  def _handle_rule_upsert(self, params: CaptureRule) -> OperationResult:
    return self._capture_db().upsert_rule(params)

  def _handle_rule_delete(self, params: Dict[str, Any]) -> OperationResult:
    return self._capture_db().delete_rule(params.get('code', ''))

  # 试匹配：输入一次请求的 method/url/status_code，后端真 match_capture_rule 语义
  # （不做 JS 版——Python re 与 JS RegExp 方言差异会给假答案）
  def _handle_rule_test_match(self, params: Dict[str, Any]) -> Any:
    method = params.get('method') or ''
    url = params.get('url') or ''
    status_code = params.get('status_code')
    if not method or not url:
      return _fail(BIZ_PARAM_MISSING, 'method/url 必填')
    if not isinstance(status_code, int) or isinstance(status_code, bool) or not 100 <= status_code <= 599:
      return _fail(BIZ_PARAM_INVALID, 'status_code 须为 100-599 int')
    matched = [
      r.get('code', '')
      for r in self._capture_db().list_rules()
      if match_capture_rule(r, method, url, status_code)
    ]
    return {'matched': matched}

  # ---- 投递 sink ----

  def _handle_sink_page(self, params: Dict[str, Any]) -> Dict[str, Any]:
    page_num = params.get('page_num', 1)
    page_size = params.get('page_size', 20)
    enabled = params.get('enabled')
    query: AgentSinkQuery = {
      'code_like': params.get('code') or None,
      'type': params.get('type') or None,
      'enabled': enabled if isinstance(enabled, bool) else None,
    }
    db = self._capture_db()
    return {
      'list': db.list_sinks_page(query, page_num=page_num, page_size=page_size),
      'total': db.get_sink_count(query),
      'page_num': page_num,
      'page_size': page_size,
    }

  def _handle_sink_upsert(self, params: Dict[str, Any]) -> OperationResult:
    config: DevinCliSinkConfig = params.get('config') or {}
    return self._capture_db().upsert_sink(params.get('code', ''), config)

  def _handle_sink_delete(self, params: Dict[str, Any]) -> OperationResult:
    return self._capture_db().delete_sink(params.get('code', ''))

  # devin 可执行文件探测可见化：与 sink 装配同一条 resolve_devin_path 链；
  # 桥参未传时回落全局环境键（agent_dispatch.devin_path）
  def _handle_sink_probe_devin(self, params: Dict[str, Any]) -> Dict[str, Any]:
    configured = params.get('devin_path') or \
      get_agent_dispatch_env(self.work_dir).get('devin_path', '')
    path, source = resolve_devin_path(configured)
    return {'path': path, 'source': source}

  # ---- 通用系统能力（/system 命名空间与 capture 解耦，别的面板可复用） ----

  # handler 跑在 bridge worker 线程：GUI 调用（QFileDialog）回 self 所在 GUI 线程同步执行，
  # 非 GUI 线程创建模态窗在 Windows 上可死锁；invokeMethod 不收 callable，走 singleShot+Event
  def _run_on_gui_thread(self, fn: Any) -> Any:
    if QThread.currentThread() is self.thread():
      return fn()
    done = threading.Event()
    holder: Dict[str, Any] = {}

    def _wrap() -> None:
      holder['result'] = fn()
      done.set()

    QTimer.singleShot(0, self, _wrap)
    done.wait()
    return holder.get('result')

  def _handle_pick_directory(self, params: Dict[str, Any]) -> Dict[str, Any]:
    path = self._run_on_gui_thread(
      lambda: QFileDialog.getExistingDirectory(
        self,
        params.get('title') or '选择目录',
        params.get('default') or '',
      ))
    return {'path': path or None}

  def _handle_pick_file(self, params: Dict[str, Any]) -> Dict[str, Any]:
    path = self._run_on_gui_thread(
      lambda: QFileDialog.getOpenFileName(
        self,
        params.get('title') or '选择文件',
        params.get('default') or '',
        params.get('filter') or '',
      )[0])
    return {'path': path or None}

  # 请求名称 → handler 映射（实体命名空间，动作作为路径末级）
  _REQUEST_HANDLERS: ClassVar[Dict[str, RequestHandler['CaptureConfigEditDialog']]] = {
    '/capture_event_type/list': _handle_event_type_page,
    '/capture_event_type/upsert': _handle_event_type_upsert,
    '/capture_event_type/delete': _handle_event_type_delete,
    '/capture_rule/list': _handle_rule_page,
    '/capture_rule/upsert': _handle_rule_upsert,
    '/capture_rule/delete': _handle_rule_delete,
    '/capture_rule/test_match': _handle_rule_test_match,
    '/agent_sink/list': _handle_sink_page,
    '/agent_sink/upsert': _handle_sink_upsert,
    '/agent_sink/delete': _handle_sink_delete,
    '/agent_sink/probe_devin': _handle_sink_probe_devin,
    '/system/pick_directory': _handle_pick_directory,
    '/system/pick_file': _handle_pick_file,
  }

  def showEvent(self, event: QEvent) -> None:
    super().showEvent(event)
    # 栈内隐藏期间仍标记页面可见：webview 持续产帧，loadFinished 切换时无首帧空窗黑闪
    QTimer.singleShot(0, lambda: self.webview.page().setVisible(True))

  def closeEvent(self, event: QEvent) -> None:
    if self.loading_widget is not None:
      self.loading_widget.stop()
    if self._devtools_view is not None:
      self._devtools_view.close()
    event.accept()

  # bridge 关停锚定真销毁而非关窗：本弹窗 close=hide + findChild 复弹，
  # closeEvent 即 shutdown 会让复用实例 dispatch 全丢包（前端 10s 超时）；
  # 唯一拆解路径是退出时 _on_cleanup_done 的 close()+deleteLater()
  def deleteLater(self) -> None:
    if self._bridge is not None:
      self._bridge.shutdown()
    super().deleteLater()
