# captureConfig webview 弹窗拆解时机修复方案

> 前置方案：[capture-config-ui-plan](capture-config-ui-plan.md)（弹窗本体）/ [capture-rule-code-rename-plan](capture-rule-code-rename-plan.md)
> 状态：已实施（2026-12-27，commit `a8c8f6c`）
> 范围定位：`qt_win/capture_config_edit_dialog.py` + `qt_win/mitmproxy_config_dialog.py`；web 仓零改动

## 1. 问题

复现链路：抓包配置弹窗（`MitmproxyConfigDialog`，无父顶级 `exec()` 应用模态）→ 打开 `CaptureConfigEditDialog`（`parent=self` + `WindowModal` + `show()`）→ 关闭 webview 弹窗 → 关闭抓包配置弹窗 → **主窗口假死**。

## 2. 根因（v2 修正）

**会话中途销毁 `QWebEngineView` 这个动作本身即触发挂起**——与销毁时机无关。v1 假设「父 GC 连坐销毁时机不对」被验证推翻：`WA_DeleteOnClose` 让关窗即确定性析构后仍假死。

- 仓内另两个 webview 弹窗（`MitmproxyDataEditDialog`/`DownloadProxyConfigDialog`）`parent=主窗口`，**整会话期从不析构**，仅退出时走 `_on_cleanup_done` 的 close+deleteLater+processEvents 有序拆解——**仓内从未有过中途销毁 `QWebEngineView` 的路径**，本弹窗首次引入；
- `main.py` 为 Qt6 Windows 呈现路径缺陷（QTBUG-142355 系）叠加 `--in-process-gpu` 等 Chromium flag（见 pyside6-migration 修正8/10），GPU 管线本身脆；`~QWebEngineView` 中途 teardown 需同步等 render/GPU channel，撞活页面（dev server + HMR websocket，永不 idle）即挂 GUI 线程；
- `logs/app.log` 无 Python 异常（`sys.excepthook → msg_error` 未触发）——纯 Qt/C++ 层挂起；历史同款栈见 migration 修正5（`QEventLoop::exec → NtUserMsgWaitForMultipleObjectsEx`）。

**次要隐患（同改动面引入，保留修复）**：
- `/system/pick_*` 的 `QFileDialog.getExistingDirectory/getOpenFileName` 在 `bridge-captureConfig` daemon worker 线程执行——Qt 要求 GUI 调用在 GUI 线程，非 GUI 线程创建模态窗可死锁（rules 页不触发，sink 页「选择目录/文件」必踩）；
- `setup_devtools` 的 `_devtools_view` 是 `QWebEngineView(None)` 无父顶级窗，宿主关闭只 hide——孤儿窗泄漏。

## 3. 修复（v2：会话生命周期方案）

**核心：webview 弹窗活过整个会话，消灭中途销毁面**——对齐兄弟弹窗生命周期：

1. **宿主锚定主窗口**：`open_capture_config_edit` 中 `CaptureConfigEditDialog` 的 `parent` 由 `self`（配置弹窗，exec 返回即 GC）改为 **主窗口**——`MitmproxyConfigDialog` ctor 增加 `main_window` 参数，`app.py` 调用处传 `self`；配置弹窗本身是 `exec()` 应用模态，弹窗期间主窗口本就全阻塞，WindowModal 锚主窗口 UX 等价；
2. **不设 `WA_DeleteOnClose`，关闭=hide + 复用**：`anchor.findChild(CaptureConfigEditDialog)` 命中既有实例则 `show()/raise_()/activateWindow()` 复弹，不重复建窗；实例存活至退出，经 `_on_cleanup_done` 既有 `isinstance` 清扫（列表已含 `CaptureConfigEditDialog`）统一拆解；
3. **pick_* 回 GUI 线程**（保留 v1）：PySide6 `QMetaObject.invokeMethod` 不收 callable（实测签名只认 member 名），改 `QTimer.singleShot(0, self, wrap)` + `threading.Event`——singleShot 带 receiver 重载在 receiver 线程事件循环触发 wrap，worker 线程 `Event.wait` 等结果回传；同线程守卫防自锁；
4. **devtools 孤儿窗**（保留修正）：`setup_devtools` 返回的无父顶级窗 `setParent(self)`——`Qt.Window` flag 保持独立窗呈现，父子链接管生命周期，随宿主在退出路径析构，不再泄漏。

非目标：`MitmproxyDataEditDialog`/`DownloadProxyConfigDialog`/`setup_devtools` 共享骨架不动（宿主本就活到退出）；`_on_cleanup_done` 退出路径不动。

## 4. 验证

- `pytest` 全量 + `ruff`；Qt 窗逻辑无单测面，手测项：开→关 webview→关配置弹窗不卡；webview 开着直接关配置弹窗（webview 应存活、锚主窗口可继续用）；重开配置弹窗点按钮复弹同一实例；sink 页 pick_directory/pick_file 正常回填；devtools 无残留窗。
- 确诊手段（若仍复现）：假死时 `py-spy dump --native --pid <app pid>` 抓栈——栈停 `~QWebEngineView`/GPU channel wait 坐实 teardown 假设；停 `QEventLoop::exec` 空闲则是模态账本残留，需换方向。

## 5. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-27 | `a8c8f6c` | `fix(qt)` v2 会话生命周期方案：webview 弹窗 `parent=主窗口`（`MitmproxyConfigDialog` ctor 增 `main_window` 参数，`app.py` 传 `self`）+ `findChild` 复用隐藏实例；`pick_*` 经 `QTimer.singleShot(0, self, wrap)`+`threading.Event` 回 GUI 线程；devtools 窗两参 `setParent` 收编。验证：ruff 归零、pytest 全量 exit 0、实机复现链路修复（首开闪帧/F12 内嵌渲染系单参 setParent 清 Window flag 所致，两参修正后恢复正常） |

## 6. 方案修正

| 日期 | 修正 |
|---|---|
| 2026-12-27 | **v1→v2 根因修正**：v1 假设「父 GC 连坐销毁时机不对」→ `WA_DeleteOnClose` + 父 `closeEvent` 有序拆解 + `destroyed` 清引用；实机验证仍假死——**真因是「会话中途销毁 `QWebEngineView`」本身**（Windows + `--in-process-gpu` 管线下 view teardown 同步等 render/GPU channel，撞活页面挂 GUI 线程），销毁时机无关。方案换为「主窗口宿主 + 隐藏复用」会话生命周期，中途销毁面清零；`pick_*` 回 GUI 线程与 devtools 孤儿窗修复保留。v1 的 `WA_DeleteOnClose`/`closeEvent`/`destroyed` 连接已随 v2 撤除 |
