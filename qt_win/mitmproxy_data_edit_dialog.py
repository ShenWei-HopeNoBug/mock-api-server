# -*- coding: utf-8 -*-
from typing import ClassVar, Dict, Optional

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QDialog, QStackedWidget, QVBoxLayout, QWidget

from app_types.app_gui_types import (
  AddMockDataParams,
  AddTestGroupApiParams,
  AddVariantParams,
  AppServerRunningData,
  BatchDeleteMockDataParams,
  CopyIntoTestGroupParams,
  CopyMockDataParams,
  CopyVariantParams,
  CreateTestGroupParams,
  DeleteMockDataParams,
  DeleteTestGroupParams,
  DeleteVariantParams,
  EnableTestGroupParams,
  GetMockDataDetailParams,
  GetMockDataPageParams,
  GetTestGroupDetailParams,
  GetTestGroupPageParams,
  MockDataPageResult,
  ReorderVariantParams,
  SetVariantExclusiveEnabledParams,
  TestGroupListResult,
  TestGroupPageResult,
  UpdateTestGroupParams,
  UpdateVariantParams,
)
from app_types.db_types import (
  ApiDataDetail,
  ApiQuery,
  ApiRecord,
  BatchOperationResult,
  OperationResult,
  OperationResultWithOptionalId,
  TestGroupDetail,
  TestGroupQuery,
  TestGroupSummary,
)
from app_types.qt_bridge_types import RequestHandler
from config.enum import SERVER
from config.enum.BIZ_CODE import BIZ_DATA_NOT_FOUND, BIZ_PARAM_MISSING
from config.theme import qc
from lib.bridge_lib import BridgeDispatcher
from lib.db import MockDB, MockDBCache
from lib.db.utils import _fail
from lib.decorate import error_catch
from lib.TInteractObject import TInteractObj
from lib.webview_lib import WebLoadingWidget, get_webview_dialog_config, resolve_webview_url, setup_devtools


class MitmproxyDataEditDialog(QDialog):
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
    self._bridge: Optional[BridgeDispatcher[MitmproxyDataEditDialog]] = None

    self.init()

  @error_catch(error_msg='抓包数据管理弹窗初始化异常')
  def init(self) -> None:
    self.setWindowTitle('抓包数据管理')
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
      tag='dataManager',
    )
    interact_obj.js2qt_signal.connect(self._bridge.dispatch)
    web_channel = QWebChannel(current_page)
    # 注册信号传递对象
    web_channel.registerObject('dataManager', interact_obj)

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
    web_route = '#/outputManager'
    web_page_path = '/apps/dataManager/index.html'
    current_page.load(resolve_webview_url(web_page_path, web_route, self.app_sever_running_data, tag='dataManager'))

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

  def _handle_get_mock_data_page(self, params: GetMockDataPageParams) -> MockDataPageResult:
    mock_data_type = params.get('type')
    page_num = params.get('page_num', 1)
    page_size = params.get('page_size', 20)
    api_type = mock_data_type if mock_data_type in SERVER.MOCK_API_TYPE_PRIORITY else None
    enabled = params.get('enabled')
    query: ApiQuery = {
      'api_type': api_type,
      # type 未指定/非法时兜 base 类型白名单，避免 TEST_GROUP 组数据漏进常规列表
      'api_types': None if api_type else list(SERVER.MOCK_API_TYPE_PRIORITY),
      'url_like': params.get('url') or None,
      'params_like': params.get('params') or None,
      'response_like': params.get('response') or None,
      'method': params.get('method') or None,
      'request_content_type': params.get('request_content_type') or None,
      'enabled': enabled if isinstance(enabled, bool) else None,
      'create_start_time': params.get('create_start_time') or None,
      'create_end_time': params.get('create_end_time') or None,
      'operator': params.get('operator') or None,
      'capture_session_id': params.get('capture_session_id') or None,
      'id': params.get('id') or None,
    }
    mock_db: MockDB = MockDBCache.get(self.work_dir)

    total = mock_db.get_api_count(query)
    page_list = mock_db.get_api_list_page(
      query,
      reverse=True,
      page_num=page_num,
      page_size=page_size,
    )
    return {
      "list": page_list,
      "total": total,
      "page_num": page_num,
      "page_size": page_size,
    }

  def _handle_edit_mock_data(self, params: ApiRecord) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.update_api({'operator': 'USER', **params})

  def _handle_add_mock_data(self, params: AddMockDataParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.insert_api({**params, 'type': 'USER', 'operator': 'USER'})

  def _handle_delete_mock_data(self, params: DeleteMockDataParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.delete_api(params.get('id', ''))

  def _handle_batch_delete_mock_data(self, params: BatchDeleteMockDataParams) -> BatchOperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    mock_data_type = params.get('type')
    api_type = mock_data_type if mock_data_type in SERVER.MOCK_API_TYPE_PRIORITY else None
    enabled = params.get('enabled')
    query: ApiQuery = {
      'api_type': api_type,
      # type 未指定/非法时兜 base 类型白名单，避免批删误伤 TEST_GROUP 组数据
      'api_types': None if api_type else list(SERVER.MOCK_API_TYPE_PRIORITY),
      'url_like': params.get('url') or None,
      'params_like': params.get('params') or None,
      'response_like': params.get('response') or None,
      'method': params.get('method') or None,
      'request_content_type': params.get('request_content_type') or None,
      'enabled': enabled if isinstance(enabled, bool) else None,
      'create_start_time': params.get('create_start_time') or None,
      'create_end_time': params.get('create_end_time') or None,
      'operator': params.get('operator') or None,
      'capture_session_id': params.get('capture_session_id') or None,
      'id': params.get('id') or None,
    }
    return mock_db.batch_delete_api(query)

  def _handle_copy_mock_data(self, params: CopyMockDataParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.copy_api(params['id'], operator='USER', api_type='USER')

  def _handle_get_mock_data_detail(self, params: GetMockDataDetailParams) -> Optional[ApiDataDetail]:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.get_api_detail(params['id'])

  def _handle_add_variant(self, params: AddVariantParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.insert_variant({'operator': 'USER', 'type': 'USER', **params})

  def _handle_update_variant(self, params: UpdateVariantParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    # 只注入 operator（最后更新者），不注入 type（创建后不可变更，后端 update_variant 会忽略 type）
    return mock_db.update_variant({'operator': 'USER', **params})

  def _handle_delete_variant(self, params: DeleteVariantParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.delete_variant(params.get('id', ''))

  def _handle_reorder_variants(self, params: ReorderVariantParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.reorder_response_variant_ids(
      api_data_id=params['api_data_id'],
      variant_ids=params['variant_ids']
    )

  def _handle_copy_variant(self, params: CopyVariantParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.copy_variant(params['id'], params['api_data_id'], operator='USER', variant_type='USER')

  def _handle_set_variant_exclusive_enabled(self, params: SetVariantExclusiveEnabledParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.set_variant_exclusive_enabled(params['id'])

  def _handle_get_test_group_list(self, params: Dict) -> TestGroupListResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return {'list': mock_db.get_test_group_list()}

  def _handle_get_test_group_page(self, params: GetTestGroupPageParams) -> TestGroupPageResult:
    page_num = params.get('page_num', 1)
    page_size = params.get('page_size', 20)
    enabled = params.get('enabled')
    query: TestGroupQuery = {
      'name_like': params.get('name') or None,
      'enabled': enabled if isinstance(enabled, bool) else None,
      'id': params.get('id') or None,
    }
    mock_db: MockDB = MockDBCache.get(self.work_dir)

    total = mock_db.get_test_group_count(query)
    page_list = mock_db.get_test_group_list_page(
      query,
      page_num=page_num,
      page_size=page_size,
    )
    return {
      "list": page_list,
      "total": total,
      "page_num": page_num,
      "page_size": page_size,
    }

  def _handle_get_enabled_test_group(self, params: Dict) -> Optional[TestGroupSummary]:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.get_enabled_test_group_summary()

  def _handle_get_test_group_detail(self, params: GetTestGroupDetailParams) -> Optional[TestGroupDetail]:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.get_test_group(params['id'])

  def _handle_create_test_group(self, params: CreateTestGroupParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.insert_test_group({'name': params.get('name', ''), 'operator': 'USER'})

  def _handle_update_test_group(self, params: UpdateTestGroupParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.update_test_group({'operator': 'USER', **params})

  def _handle_delete_test_group(self, params: DeleteTestGroupParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.delete_test_group(params['id'])

  def _handle_enable_test_group(self, params: EnableTestGroupParams) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.enable_test_group(params['id'])

  def _handle_disable_test_group(self, params: Dict) -> OperationResult:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.disable_test_group()

  def _handle_copy_into_test_group(self, params: CopyIntoTestGroupParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    return mock_db.copy_api_to_group(
      api_id=params.get('api_id', ''),
      group_id=params.get('group_id', ''),
      copy_variants=params.get('copy_variants', True),
      enabled=params.get('enabled', True),
      operator='USER',
    )

  def _handle_add_test_group_api(self, params: AddTestGroupApiParams) -> OperationResultWithOptionalId:
    mock_db: MockDB = MockDBCache.get(self.work_dir)
    group_id = params.get('group_id', '')
    if not group_id:
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: group_id", id=None)
    if mock_db.get_test_group(group_id) is None:
      return _fail(BIZ_DATA_NOT_FOUND, f"目标测试组不存在: {group_id}", id=None)
    # type/operator 定尾强制覆盖，防前端注入；group_id 随 params 透传
    return mock_db.insert_api({**params, 'type': 'TEST_GROUP', 'operator': 'USER'})

  # 请求名称 → handler 映射（/mock_data 命名空间，动作作为路径末级）
  _REQUEST_HANDLERS: ClassVar[Dict[str, RequestHandler['MitmproxyDataEditDialog']]] = {
    '/mock_data/list': _handle_get_mock_data_page,
    '/mock_data/detail': _handle_get_mock_data_detail,
    '/mock_data/create': _handle_add_mock_data,
    '/mock_data/update': _handle_edit_mock_data,
    '/mock_data/delete': _handle_delete_mock_data,
    '/mock_data/batch_delete': _handle_batch_delete_mock_data,
    '/mock_data/copy': _handle_copy_mock_data,
    '/variant/create': _handle_add_variant,
    '/variant/update': _handle_update_variant,
    '/variant/delete': _handle_delete_variant,
    '/variant/reorder': _handle_reorder_variants,
    '/variant/copy': _handle_copy_variant,
    '/variant/set_exclusive_enabled': _handle_set_variant_exclusive_enabled,
    '/test_group/list': _handle_get_test_group_list,
    '/test_group/page': _handle_get_test_group_page,
    '/test_group/enabled': _handle_get_enabled_test_group,
    '/test_group/detail': _handle_get_test_group_detail,
    '/test_group/create': _handle_create_test_group,
    '/test_group/update': _handle_update_test_group,
    '/test_group/delete': _handle_delete_test_group,
    '/test_group/enable': _handle_enable_test_group,
    '/test_group/disable': _handle_disable_test_group,
    '/test_group/copy_into': _handle_copy_into_test_group,
    '/test_group/create_api': _handle_add_test_group_api,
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
