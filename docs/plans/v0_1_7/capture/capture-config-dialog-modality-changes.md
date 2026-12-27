# captureConfig 弹窗应用模态化（父子锁死等效）

> capture-config-dialog-teardown-plan 的增量修正：`CaptureConfigEditDialog` 由 `WindowModal`（锚主窗口）改 `ApplicationModal`，实现「打开子窗口时抓包配置弹窗不可操作」的父子锁死等效行为；webview 生命周期托管不变。

## 1. 变更动机

- 现状 `CaptureConfigEditDialog` 锚主窗口 + `WindowModal`：阻塞集 = 主窗口所在层级；`MitmproxyConfigDialog` 是**无父顶级** `exec()` 窗，不在该层级内——两个弹窗同层级可交替操作，语义上却是「配置弹窗内开的二级配置面」；
- 诉求：打开 webview 弹窗期间抓包配置弹窗不可点（父子锁死效果）。

## 2. 方案选型

| 方案 | 做法 | 结论 |
|---|---|---|
| A（采纳） | `WindowModal` → `ApplicationModal`，锚点/复用/拆解全不动 | 全应用顶层窗被禁，等效父子锁死；1 行改动零生命周期风险 |
| B | `setParent(本弹窗)` 真父子 + 本弹窗 `closeEvent` reparent 回主窗口兜底 | WindowModal 阻塞集反而只剩本弹窗一个——主窗口会被解锁（active modal 只看当前模态窗层级），需连带把 `MitmproxyConfigDialog` 挂进主窗口层级堵洞；且父 `exec()` 返回即 GC 连坐析构 webview 是已验证假死链（见 teardown 方案 §2），reparent 兜底漏一处即复现 |

不取 Qt 字面父子链接的原因：`MitmproxyConfigDialog` 是 `exec()` 返回即 GC 的瞬态窗，不能持有需活到 `_on_cleanup_done` 的 `QWebEngineView`；ApplicationModal 的阻塞覆盖面在此语境（父弹窗本就应用模态）下与 WindowModal 等价无损。

## 3. 变更内容

- `qt_win/mitmproxy_config_dialog.py::open_capture_config_edit`：`Qt.WindowModal` → `Qt.ApplicationModal`，注释补选型理由。

## 4. 影响面

| 面 | 影响 |
|---|---|
| 抓包配置弹窗 | webview 弹窗打开期间禁输入、窗口在其下（原可交替点击，行为变化即本次目标） |
| 主窗口/其他顶层窗 | webview 打开期间禁输入——原 WindowModal 已阻塞主窗口层级，本弹窗无父顶级路径下增量为零（父 exec() 期间本就全阻塞） |
| DesktopPet 等其它无父顶级窗 | webview 打开期间禁输入（动画照跑），弹窗期本就该禁 |
| DevTools 窗 | 不受影响——已 `setParent(self, windowFlags)` 收编为 webview 弹窗子窗，模态放行其子窗 |
| `/system/pick_*` QFileDialog | 不受影响——`parent=self` 为 webview 弹窗子窗 |
| `findChild` 复用 / `_on_cleanup_done` 清扫 | 零改动 |

## 5. 验证

- `ruff check` 归零；Qt 窗逻辑无单测面。
- 手测项：开 webview 弹窗→点抓包配置弹窗任意控件/X 无响应（闪烁提示）；关 webview→父窗恢复；webview 开着时主窗口/菜单/托盘不可点；F12 DevTools 正常交互；sink 页 `pick_directory`/`pick_file` 正常回填；关 webview→关配置弹窗→重开复弹同一实例；应用退出无假死。

## 6. 实施记录

| 日期 | commit | 内容 |
|---|---|---|
| 2026-12-27 | `e33b964` | `fix(qt)` `setWindowModality(Qt.WindowModal)` → `Qt.ApplicationModal` + 注释补选型理由；CHANGELOG `Fixed` 补录 |

## 7. 方案修正

| 日期 | 修正 |
|---|---|
| - | - |
