# 抓包消费者拆分：`lib/capture/` 包化重构

- 状态：已实施
- 关联：[capture-watch-trigger-plan](capture-watch-trigger-plan.md)（本重构为其后续结构整理）

## 1. 背景与目标

`module/capture_consumers.py` 现为 462 行单文件，混装四个内容：常量区、`FlowDispatcher`（事件源契约侧）、三个互不相关的消费者（`ApiRecordConsumer`/`StaticAssetConsumer`/`RuleMatchConsumer`）。watch 管线落地后文件进一步膨胀，三个消费者零共享代码，仅因同订阅一个事件源而同居一文件。

**目标**：拆为 `lib/capture/` 包，一消费者一文件；纯结构重构，行为零变化。

**不做**：不动消费者函数体一行（只剪贴 + 修 import 头）；不动测试文件结构；`lib/capture_rule_lib.py` 归并进包为后续可选，本迭代不动。

## 2. 设计决策

| 决策点 | 结论 | 理由 |
|---|---|---|
| 归属层 | `lib/` 而非 `module/` | 消费者是被 `request_catch` 装配消费的依赖件（能力包），`module/` 回归纯服务入口定位；`lib/db/` 同款先例 |
| 包名 | `lib/capture/` | 与类型层 `Capture*` 词汇单源一致（CapturePhase/CaptureConsumer/CaptureRule/CaptureEventPayload）；短于 capture_consumers |
| 对外契约 | `__init__.py` re-export 全量公共符号 | `from lib.capture import ApiRecordConsumer, ...` 单点入口；lib/db `__init__.py` 同款 |
| 常量 | 集中 `constants.py` | DEFAULT_FLUSH_BATCH_SIZE/PENDING_MAX_KEYS 为 recorder 语义，PAYLOAD_TRUNC_LIMIT 为 watch 语义；集中放置防将来第 N 个消费者跨文件私引 |
| dispatcher | 独立文件 | 事件源侧契约实现，与「消费者」不同层 |

## 3. 目标结构

```
module/capture_consumers.py   →  删除（462 行整体拆走）
lib/capture/
  __init__.py        # 公共面 re-export
  constants.py       # DEFAULT_FLUSH_BATCH_SIZE / PENDING_MAX_KEYS / PAYLOAD_TRUNC_LIMIT
  dispatcher.py      # FlowDispatcher
  api_record.py      # ApiRecordConsumer（接口录制）
  static_asset.py    # StaticAssetConsumer（静态资源录制）
  rule_match.py      # RuleMatchConsumer（watch 触发）
```

依赖无环自查：constants → 无内部依赖；dispatcher → 仅 app_types；三消费者 → constants + 各自 lib 依赖（mitmproxy_lib/db/utils/capture_rule_lib）；`__init__.py` 单向汇聚。

## 4. 影响面清单

| 文件 | 改动 | 性质 |
|---|---|---|
| `module/capture_consumers.py` | 删除 | 删 |
| `lib/capture/__init__.py` | ~12 行 re-export | 增 |
| `lib/capture/constants.py` | 3 常量平移 | 增 |
| `lib/capture/dispatcher.py` | FlowDispatcher 平移 | 增 |
| `lib/capture/api_record.py` | ApiRecordConsumer 平移 | 增 |
| `lib/capture/static_asset.py` | StaticAssetConsumer 平移 | 增 |
| `lib/capture/rule_match.py` | RuleMatchConsumer 平移 | 增 |
| `module/request_catch.py` | import `module.capture_consumers` → `lib.capture`（1 处） | 改 1 行 |
| `tests/module/test_capture_consumers.py` | import 两处（`import module.capture_consumers as …` + `from … import`） | 改 2 行 |
| `tests/module/test_request_catch.py` | import 一处 | 改 1 行 |
| `app_types/` / `qt_win/` / 其他 lib | 不动 | — |

## 5. 实施步骤

1. 建 `lib/capture/` 五文件，逐块剪贴原文件内容，按上表归位；
2. 各文件头部 import 按新依赖关系补齐；
3. 删 `module/capture_consumers.py`，改三处消费方 import；
4. 清 `module/__pycache__` 散件（防同名幽灵模块）；
5. 验证：ruff 归零 + pytest 全量 + `python -c "from lib.capture import *"` 抽查 re-export 面。

## 6. 验证口径

- `ruff check` 归零；
- `pytest` 全量用例在仅改 import 的前提下全绿 = 行为保持的硬证据；
- `python -c "from lib.capture import ApiRecordConsumer, FlowDispatcher, RuleMatchConsumer, StaticAssetConsumer, DEFAULT_FLUSH_BATCH_SIZE"` 可导入。

## 7. 风险与边界

| 风险 | 对策 |
|---|---|
| 拆分时私改函数体引入行为漂移 | 纪律：只剪贴 + 修 import 头；全量 pytest 背书 |
| `module/__pycache__` 旧 pyc 幽灵导入 | 删文件后清散件 |
| 后续误建新 import 路径分叉 | `__init__.py` 为唯一公共面，子模块不直接对外 |

## 8. 后续可选（本迭代不做）

- `lib/capture_rule_lib.py` 归并进 `lib/capture/rules.py`（原文件变薄壳 re-export）；
- 测试按消费者类拆 `tests/lib/capture/` 子目录；
- 第 N 个消费者（如 UI 实时预览 sink）天然入包。

## 9. 实施记录

> 增量追加，不改正文。

- `module/capture_consumers.py` 删除，462 行按方案六块平移至 `lib/capture/`：`constants.py`（3 常量）、`dispatcher.py`（FlowDispatcher）、`api_record.py`、`static_asset.py`、`rule_match.py`、`__init__.py`（re-export + `__all__`）。
- 消费方 import 更新：`module/request_catch.py` 1 处、`tests/module/test_capture_consumers.py` 2 处、`tests/module/test_request_catch.py` 1 处。
- 注意点：测试 monkeypatch 目标由 `module.capture_consumers` 改为 `lib.capture.api_record`（`PENDING_MAX_KEYS` 实际绑定命名空间），断言语义不变。
- 验证：`ruff check` 归零；pytest 全量用例通过（期间发现 `test_mcp_server.py::TestListMockAssets::test_name_like_filter` 存在 mtime 时间片相关的既有偶发，与本重构无关，另行处理）。

## 10. 方案修正

> 增量追加，不改正文。

（待填）
