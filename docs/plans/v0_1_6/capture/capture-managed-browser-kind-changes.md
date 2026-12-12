# 托管浏览器探测档位（auto/chrome/edge 严格语义）

> capture-managed-browser-plan 的增量修正：托管浏览器探测由固定「Chrome → Edge」改为配置驱动的探测域，抓包配置弹窗新增档位下拉，支持定向指定优先浏览器（含 Edge 路径真机验证诉求）。

## 1. 变更动机

- 现状 `detect_browser()` 硬编码 Chrome → Edge 探测序，用户无法指定优先浏览器；
- 真机验证需求：SPKI pin 免证书路径仅在 Chrome 验过，Edge（同 Chromium `IgnoreErrorsCertVerifier` 代码路径）预期一致但未实测——需要能「强制拉起 Edge」的配置手段；
- 通用性：开发机可能 Chrome/Edge 并存但用户偏好其一，显式档位消除「拉起的不是我想要的浏览器」困惑。

## 2. 配置模型

`mitmproxy_config.json` + `managed_browser_kind: str`，三档**严格语义**：

| 值 | 探测域 | 缺失行为 |
|---|---|---|
| `auto`（模板默认） | Chrome → Edge | 均无 → 降级提示「未检测到 Chrome/Edge」 |
| `chrome` | 仅 Chrome spec | 未装 → 降级提示「未检测到 Chrome」，不回落 |
| `edge` | 仅 Edge spec | 未装 → 降级提示「未检测到 Edge」，不回落 |

- **严格语义决策**（已拍板）：显式档缺失时不回落另一款——① 验证场景需要「拉起的是 Edge」自证，回落会误导；② 心智模型简单选了谁就是谁；③ 实现即 spec 过滤，探测逻辑零新增；
- 老配置缺键 → `auto` → 现状零回归；非法值（非 str/不在枚举）→ `APP_LOGGER.warning` + 回落 `auto`，校验风格同 `is_managed_browser_enabled`。

## 3. 变更内容

### 3.1 `lib/managed_browser_lib.py`

```python
MANAGED_BROWSER_KINDS = ('auto', 'chrome', 'edge')
# BROWSER_SPECS 每项扩为 (kind, exe_name, rel_parts, env_roots)，探测序不变

def get_managed_browser_kind(work_dir: str) -> str: ...
  # ConfigFileManager 读 'managed_browser_kind'；合法档返回，非法 warn + 'auto'

def detect_browser(kind: str = 'auto') -> Optional[Tuple[str, str]]: ...
  # kind 过滤 spec（auto=全部 / 显式=单 spec）→ 沿用注册表+目录探测链
  # 返回 (exe_path, kind) 二元组：状态文案需显示实际拉起的浏览器名
```

- `ManagedBrowser` 增 `browser_kind` 成员（构造传入，状态文案用）；
- pin/旗标拼装/Job Object/`sweep_orphans` 全不动——探测是拉起前置过滤，数据面无感。

### 3.2 类型与配置模板

- `app_types/mitmproxy_types.py`：`MitmproxyConfig` + `managed_browser_kind: str`；
- `config/work_file.py`：模板 + `"managed_browser_kind": "auto"`。

### 3.3 抓包配置弹窗（`mitmproxy_config_win`）

- `.ui`：`managedBrowserCheckBox` 下方新行 `QLabel「托管浏览器」` + `QComboBox managedBrowserKindComboBox`，`itemData` 存 kind 值：
  - `自动检测（Chrome 优先）` → `auto`
  - `仅 Chrome` → `chrome`
  - `仅 Edge` → `edge`
- 弹窗 +~30px 高 → `pyside6-uic` 重生成；
- `mitmproxy_config_dialog.py`：回填 `findData` 定位（缺键回落 index 0=auto）；confirm 写回 `currentData`；`managedBrowserCheckBox.toggled` 联动 combo `setEnabled`（关态置灰但保留显示值）；
- 样式：核对 `mitmproxy_config_win_style.py` QComboBox 片段覆盖——弹窗内首个下拉控件，大概率需补一条 fragment 挂载。

### 3.4 `qt_win/app.py`

- `_launch_managed_browser`：`kind = get_managed_browser_kind(work_dir)` → `detect_browser(kind)`；`detect_browser` 返回二元组后 `ManagedBrowser(browser_kind=...)`；
- 降级提示按档区分：`auto` 提两款，显式档点名（「未检测到 Chrome」/「未检测到 Edge」）；
- 状态 label 显示实际浏览器名：`托管浏览器：Chrome 运行中` / `Edge 已关闭`（auto 档也可见拉起者）；
- watcher / 三清理路径 / `reopen_managed_browser_click` 全不动——reopen 走同一 `_launch_managed_browser` 路径自然吃到最新档位（运行期间改配置仅下次生效，与既有控件语义一致）。

## 4. 影响面

| 文件 | 改动量 |
|---|---|
| `app_types/mitmproxy_types.py` | +1 字段 |
| `config/work_file.py` | 模板 +1 键 |
| `lib/managed_browser_lib.py` | ~40 行（kind 枚举/读取/探测过滤/二元组返回/browser_kind 成员） |
| `qt_win/app.py` | ~15 行（读 kind、降级文案、状态名） |
| `qt_ui/mitmproxy_config_win/win_ui.ui` + `win_ui.py` | 新行 + 重生成 |
| `qt_win/mitmproxy_config_dialog.py` | ~25 行（回填/写回/置灰联动） |
| `qt_ui/mitmproxy_config_win/mitmproxy_config_win_style.py` | 0~1 处 fragment 挂载（待核对） |
| `tests/lib/test_managed_browser_lib.py` | +~10 例，既有 auto 用例适配二元组返回 |

零新增依赖、零数据面改动（mitmproxy 子进程/消费者/DB/桥协议/MCP 不动）、老配置零回归。

## 5. 测试增补（`tests/lib/test_managed_browser_lib.py`）

- `get_managed_browser_kind`：缺键/非 str/未知值 → `auto`+warn；三档各返回；
- `detect_browser`：`auto` 序不变；**`chrome` 档 Chrome 缺失时即使 Edge 存在也返回 None（严格语义关键用例）**；`edge` 档镜像；二元组断言；
- `build_launch_cmd`/`sweep_orphans`/Job Object 用例不动。

## 6. 冒烟增补

| 项 | 预期 |
|---|---|
| kind=`edge`（装 Edge） | 拉起 Edge，https 主站 + 跨域子资源均无拦截页（Edge 验证目的项） |
| kind=`edge` 无 Edge（或 mock） | 降级提示点名 Edge，不拉起 Chrome |
| kind=`auto` 无 Chrome 有 Edge | 自动回落 Edge（保底链顺带验） |
| checkbox 关 | combo 置灰、档位值保留 |
| 配置非法值 | `auto` 档生效 + warn 日志 |
| 状态 label | 显示实际拉起浏览器名（Chrome/Edge） |

## 7. 实施顺序

1. `lib/managed_browser_lib.py` kind 枚举/读取/探测过滤/二元组返回 + 单测；
2. `app.py` 读 kind/文案/状态名；
3. `.ui` + dialog 回填写回置灰 + 样式核对；
4. `ruff check` 归零 + `pytest` 全绿；
5. 真机冒烟 §6（重点 `edge` 档免证书复验）；
6. `feat(catch)` 提交，Refs 指本文件。

## 8. 实施记录

### 2026-12-13 实施完成（§7 步骤 1–4）

- **lib**：`MANAGED_BROWSER_KINDS` + `BROWSER_DISPLAY_NAMES` 常量；`BROWSER_SPECS` 扩为四元组（kind 前置）；`get_managed_browser_kind`（`in` 枚举校验，非法 warn + auto）；`detect_browser(kind='auto')` 严格过滤 + 返回 `(exe_path, kind)` 二元组；`ManagedBrowser` + `browser_kind` 成员
- **类型/模板**：`MitmproxyConfig` + `managed_browser_kind: str`；`work_file.py` default + `"auto"`
- **app.py**：`_launch_managed_browser` 读 kind → 二元组探测 → 降级文案按档区分（auto 提两款/显式档点名）+ 实例存 `browser_kind`；新增 `_managed_browser_name` 成员（READY/terminate 清位）；状态文案 `托管浏览器：{name} {状态词}`（无名回落原名）；watcher/三清理/reopen 零改动
- **UI**：`.ui` + 行（`managedBrowserKindLabel` + `managedBrowserKindComboBox` 三项，x20/105 y492；弹窗 560→592、确认键 y510→542）→ `pyside6-uic` 重生成；combo 项序与 `MANAGED_BROWSER_KINDS` 一一对应（index↔kind 映射，注释标注耦合）；`toggled` 直连 `setEnabled` 置灰；`QListView`+`COMBO_DROP_VIEW` 下拉视图、样式补 `COMBO_BOX` 片段（同 server_config_dialog 先例）
- **测试**：+12 例（kind 配置读取矩阵 5 项：缺键/三档/非法值集；detect 严格语义 3 项：chrome 档 Edge 在也 None、edge 档镜像、chrome 档命中；既有 4 例适配二元组返回）
- **验证**：`ruff check .` 归零；`pytest` 全绿（348 passed / 1 skipped）
- **遗留**：真机冒烟 §6 待执行（重点 `edge` 档免证书复验）

## 9. 方案修正

### 2026-12-13 追加：重置弹窗支持按 kind 勾选清理

- **动机**：per-kind 目录落地后，「重置托管浏览器数据」仍是父目录 `rmtree` 全清——用户无法只清 Chrome 保留 Edge 登录态（或反之），粒度落后于目录模型。
- **设计**：`reset_managed_browser` 改为「枚举→勾选→逐删」三步：
  - `lib/managed_browser_lib.py` + `list_profile_kinds(work_dir)`：扫描 `browser-profile/` 下属于 `BROWSER_SPECS` kind 集的子目录，返回实际存在 profile 的 kind 子集（chrome→edge 保序；脏目录过滤）；
  - `mitmproxy_config_dialog.py` 内嵌 `ManagedBrowserResetDialog`（~60 行模态 QDialog）：每个存在 profile 的 kind 一条 checkbox（默认全勾），未勾任何项时确定置灰，`selected_kinds()` 出参；样式 `DIALOG_BASE+CHECK_BOX+button_group` 现拼，消费方唯一不单开文件；
  - handler：零 kind → 旧「无数据可重置」；确认后逐 kind `rmtree(get_profile_dir(work_dir, kind))`，失败并入占用报错（沿用现状不预检存活口径）；全选=等价旧全清；
  - 注意：`DIALOG_BASE` 底色走 `#Dialog` objectName 选择器，纯代码弹窗须 `setObjectName('Dialog')`（同 .ui 根控件命名约定），漏设则底色不吃 `$WINDOW_BG`。
- **边界**：勾选含 `chrome` 时顺带清 `browser-profile/` 根的非 kind 散件（per-kind 改造前的老 profile 遗留，仅 Chrome 有历史包袱），删除失败并入 failures 汇报。
- **影响**：lib +15 行、dialog +~90 行、测试 +5 例；`.ui`/样式文件零改动；`msg_question` 两键范式不破例。

### 2026-12-13 托管浏览器状态徽章挪至卡片标题行（真机发现遮挡）

- **问题**：`managedBrowserStatusLabel` 在 catchRow 与端口号/spin/重开按钮/停止按钮同行，窗口定宽 619px 行内预算挤；带浏览器名的文案（「托管浏览器：Edge 已关闭」~180px）使 label 被压至 sizeHint 以下截字，视觉上被相邻按钮遮挡。
- **修正**（变体 i，标题行不放按钮）：`label_5「抓包配置」` 单项包为 `catchTitleRow` HBox（label_5 + Expanding spacer + statusLabel `AlignRight|AlignVCenter` 贴右缘），statusLabel 从 catchRow 移入；catchRow 还原为 端口号+spin+spacer+重开浏览器+停止抓包服务（重开与停止右缘成组）。
- **收益**：catchRow 彻底解套；标题行死空间利用为卡片级状态徽章位；空间富余使文案保留全称格式，无需瘦身/tooltip；隐藏语义不变（invisible 收缩回纯标题）。
- **代价**：`app.py` 零逻辑改动（控件名不变）；状态徽章居标题行右侧为卡片首例，但作为动态显隐附属信息可接受。

### 2026-12-13 profile 目录按浏览器 kind 隔离

- **问题**（评审发现）：`{work_dir}/browser-profile/` 浏览器无关共享——kind 增量引入多浏览器选择后，Chrome/Edge 交错使用同一 `user-data-dir` 会冲突：Chromium 单例互斥元数据（`Local State`/SingletonLock 系列）互相覆盖、profile 版本标记分叉触发「由更新版本创建」告警、残留实例撞单例拒启动；两家 profile schema 双向写不是受支持路径。
- **修正**：`get_profile_dir(work_dir, kind='')`——kind 非空返回 `browser-profile/{kind}/`（launch 专用）；缺省返回 `browser-profile/` 父目录。
- **调用点口径**：`_launch_managed_browser` 传 `actual_kind`（per-kind 子目录）；`_start_catch_server` 的 `sweep_orphans` 与「重置托管浏览器数据」均用父目录——sweep 是子串匹配，父路径天然命中两 kind 残留；重置 `rmtree` 父目录一把清两家 + 顺带清存量旧 profile 文件（功能未发布，不做迁移代码）。
- **附带收益**：sweep 按父目录匹配不误伤，且「重置」语义与用户预期一致（清空托管浏览器数据 = 全部）。
