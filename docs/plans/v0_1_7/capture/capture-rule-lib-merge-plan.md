# 规则库归并 `lib/capture/rules.py`

- 状态：已实施
- 关联：[capture-consumers-package-refactor-plan](capture-consumers-package-refactor-plan.md)（本项为其「后续可选」划销项）

## 1. 背景与目标

`lib/capture_rule_lib.py`（77 行：内置规则集 + 匹配谓词 + watch 开关读取）属 watch 域，`lib/capture/` 包化后是唯一未归拢的成员。迁入 `lib/capture/rules.py`，原文件删除不留兼容壳；公共面并入 `lib/capture/__init__.py`。纯结构重构，符号名/行为零变化。

## 2. 归位设计

| 符号 | 去向 |
|---|---|
| `BUILTIN_WATCH_RULES` / `match_capture_rule` / `_match_status` / `is_capture_watch_enabled` | `lib/capture/rules.py`（原文件平移；`is_capture_watch_enabled` 为开关读取非规则逻辑，随文件走，头部注释注明 watch 域混装） |
| 公共面 | `__init__.py` + `from .rules import BUILTIN_WATCH_RULES, is_capture_watch_enabled, match_capture_rule` + `__all__` |

命名：`rules.py` 对齐包内角色命名法（api_record/static_asset/rule_match）；符号名不动（`match_capture_rule` 不瘦身）。

依赖：`rules.py` → config/utils/logger（无包内依赖）；`rule_match.py` → `rules.py`（同包相对导入单向）；`__init__` 汇聚。无环。

## 3. 影响面清单

| 文件 | 改动 | 性质 |
|---|---|---|
| `lib/capture_rule_lib.py` | 删除（77 行归并） | 删 |
| `lib/capture/rules.py` | 新增（原文件平移） | 增 |
| `lib/capture/__init__.py` | +3 符号 re-export + `__all__` | 增 |
| `lib/capture/rule_match.py` | `from lib.capture_rule_lib import …` → `from .rules import match_capture_rule` | 改 1 行 |
| `module/request_catch.py` | `BUILTIN_WATCH_RULES` 并入既有 `from lib.capture import …` 组 | 改 1 行 |
| `qt_win/app.py` | `from lib.capture_rule_lib import …` → `from lib.capture import …` | 改 1 行 |
| `tests/lib/test_capture_rule_lib.py` | 归位 `tests/lib/capture/test_rules.py`（镜像源码结构，`tests/lib/db/` 先例）+ import 换 `lib.capture` | 移 + 改 |
| `app_types/mitmproxy_types.py` | `CaptureRule` docstring 中 `lib/capture_rule_lib` 字串更新 | 改注释 |

## 4. 验证

- `ruff check` 归零；`pytest` 全量绿（仅移目录 + 换 import）；
- `python -c "from lib.capture import BUILTIN_WATCH_RULES, match_capture_rule, is_capture_watch_enabled"` 抽查公共面。

## 5. 实施拆分

单 commit：`refactor(catch)`。

## 6. 实施记录

> 增量追加，不改正文。

- `lib/capture_rule_lib.py` 删除，77 行平移至 `lib/capture/rules.py`（头部注释注明 watch 域混装口径）。
- `lib/capture/__init__.py` 公共面 +3 符号；`rule_match.py` 改包内导入；`request_catch.py`/`app.py` 并入 `from lib.capture import …` 组；`app_types` docstring 字串更新。
- 测试归位 `tests/lib/capture/test_rules.py`（镜像源码结构），import 换公共面。
- 验证：`ruff check` 归零；pytest 全量通过；`lib.capture` 公共面导入抽查通过。

## 7. 方案修正

> 增量追加，不改正文。

（待填）
