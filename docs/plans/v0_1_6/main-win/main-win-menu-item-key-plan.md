# 菜单项 label/key 分离：回调直挂 + `setData` 存 key

> 主面板菜单项以中文文案同时充当显示文本与逻辑标识（分发/禁用反查的 key），
> 改文案即改 key，存在静默破坏面。本方案将展示与标识解耦。

## 1. 背景与问题

`config/menu/*.py` 常量值本身即中文文案（如 `CHANGE_WORK_DIR = '更换工作目录'`），
两处 helper 把该文案当 key 用：

- `lib/app_lib.py` `set_menu_config`（~L248-263）：`addAction(文案)` 后挂菜单级
  `triggered` 信号，以 `action.text()` 反查 config_list 找 callback；
- `lib/app_lib.py` `set_menu_item_disabled`（~L268-292）：以 `action.text()` 匹配
  `action_name` 决定禁用。

隐患：

1. 改文案 = 改 key：label 一旦调整（措辞、省略号、多语言），分发与禁用逻辑静默失效；
2. `text()` 匹配本身脆弱：`&` 加速键前缀、elide 截断均会导致匹配失败；
3. 菜单级 `triggered` 分发是多余间接层——托盘菜单（`app.py` ~L1140-1145）已是
   每 action `triggered.connect(callback)` 直挂，CODE_RULES 亦约定此写法。

## 2. 目标

1. 展示文案（label）与逻辑标识（key）分离定义；
2. 砍掉菜单级文本反查分发，action 回调直挂（与托盘菜单、CODE_RULES 对齐）；
3. 行为完全不变：菜单项文案、顺序、回调、禁用规则均保持现状；
4. 顺带清理：删除无任何引用的死字段 `ACTION_NAME_LIST`（三个文件各一份）。

## 3. 方案

### 3.1 类型定义（`app_types/app_gui_types.py`）

按 CODE_RULES「复杂 dict 抽象成 TypedDict 放 `app_types/` 按业务域分文件」，
追加：

```python
class MenuItem(NamedTuple):
  """菜单项描述：key 为稳定逻辑标识（setData 载体），label 为展示文案。"""
  key: str
  label: str


class MenuActionConfig(TypedDict):
  """set_menu_config 单项配置。"""
  item: MenuItem
  callback: Callable[[], None]


class MenuDisableConfig(TypedDict):
  """set_menu_item_disabled 单项配置。"""
  action: MenuItem
  disabled: bool
```

### 3.2 菜单配置（`config/menu/FILE.py` `EDIT.py` `HELP.py`）

常量值由文案字符串改为 `MenuItem`，key 取常量大写名的 snake_case：

```python
MENU_NAME = '文件'

CHANGE_WORK_DIR    = MenuItem(key='change_work_dir',    label='更换工作目录')
OPEN_WORK_DIR      = MenuItem(key='open_work_dir',      label='打开工作目录')
OUTPUT_STATIC_FILE = MenuItem(key='output_static_file', label='导出静态资源')
EXIT_APP           = MenuItem(key='exit_app',           label='退出')
```

`config/menu` → `app_types` 单向依赖，无循环（`app_types` 不 import config）。

### 3.3 helper 重写（`lib/app_lib.py`）

`set_menu_config`：去掉 `menu.triggered` 分发器，逐 action 直挂回调；key 挂
`action.setData()`（Qt 原生 label/value 载体）：

```python
def set_menu_config(menu: Optional[QMenu], config_list: List[MenuActionConfig]) -> None:
  for config in config_list:
    item = config.get('item')
    callback = config.get('callback')
    action = menu.addAction(item.label)
    action.setData(item.key)
    if callable(callback):
      # triggered 带 checked 参数；循环闭包以默认参数固定当前 callback
      action.triggered.connect(lambda _checked=False, cb=callback: cb())
```

`set_menu_item_disabled`：匹配依据由 `action.text()` 改为 `action.data()`；
分隔符 action `data()` 为 `None`，天然不匹配，无需特判。config 键
`action_name` → `action`（值类型由 str 变 MenuItem，取 `.key` 匹配）。

### 3.4 调用点（`qt_win/app.py`）

机械替换，共 16 处 dict 键名：

- `set_menu_config` 三项菜单共 10 条：`"name": FILE.X` → `"item": FILE.X`；
- `set_menu_item_disabled` 四处共 6 条：`"action_name": X` → `"action": X`。

`addMenu(MENU_NAME)`、`insertSeparator`（~L226）、import 行均不动。

## 4. 边界与决策

- **MenuItem 归置**：选 `app_types/app_gui_types.py`（既有「GUI 相关类型」文件），
  备选 `config/menu/__init__.py`，按规范取前者。
- **config dict 加 TypedDict**：`MenuActionConfig`/`MenuDisableConfig` 使 helper
  签名自解释，符合复杂 dict 抽象约定。
- **key 命名**：`snake_case` 英文与常量大写名一一对应；不用 `name`/`text` 以免
  与 Qt 术语混读。
- **不引入 label 映射表**：`MenuItem` 单声明点携带 key/label 成对，避免「key 表 +
  文案表」双表同步的新耦合。
- **分隔符不进 config**：`insertSeparator` 现状仅一处，不抽象 `{"separator": True}`。
- **`setData` vs `objectName`**：取 `setData`（Qt 为 action 挂载自定义数据的专用通道），
  不借 `objectName`+`findChild`。
- **重复调用防护不做**：`set_menu_config` 仅初始化调用一次；直挂语义下重复调用
  会重复 connect，与旧实现的重复 dispatcher 行为等价，不新增守卫。
- **未来扩展点**：label 独立后即 i18n 就绪点（label 换成翻译出口即可，key 不动）。

## 5. 影响面

- **改动文件**：`app_types/app_gui_types.py`（+3 类型）、`config/menu/*.py` ×3、
  `lib/app_lib.py`（2 函数重写）、`qt_win/app.py`（16 处键名），净改动小。
- **行为差异**：无——菜单外观、回调绑定、禁用规则全部等价。
- **0 改动确认**：托盘菜单（本就直挂）、`_build_pet_service_menu`/
  `_refresh_pet_service_items`（自有 `actions` dict，不经 helper）、
  `insertSeparator` 用法、桥协议、schema、web-v3、构建产物、docs 存档。
- **删除项**：`ACTION_NAME_LIST` ×3（全仓零引用确认）。
- **测试现状**：`tests/` 无菜单相关用例，验证以 lint + 手测为准。

## 6. 验证

- `uv run ruff check .` 归零；
- `uv run pytest` 全量回归；
- 手测矩阵：

| # | 场景 | 预期 |
|---|---|---|
| 1 | 逐一点击三菜单共 12 项 | 各回调正确触发 |
| 2 | 启动 mock/抓包/MCP/下载任一 | 「更换工作目录」+ 对应「编辑」项置灰 |
| 3 | 全部停止回 READY | 相关项恢复可用 |
| 4 | 改某 label 文案重跑 | 分发/禁用不受影响（解耦反向验证） |

## 7. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12-13 | `app_gui_types` +`MenuItem`/`MenuActionConfig`/`MenuDisableConfig`；`config/menu` ×3 常量改 `MenuItem` 并删 `ACTION_NAME_LIST`；`app_lib` 两 helper 重写（直挂 + `setData`/`data()` 匹配）；`app.py` 18 处键名替换 | `ruff check .` 0 错；`pytest` 312 passed / 1 skipped | 顺带移除 `app_lib` 不再使用的 `QAction` import；未提交 |

## 方案修正

无。
