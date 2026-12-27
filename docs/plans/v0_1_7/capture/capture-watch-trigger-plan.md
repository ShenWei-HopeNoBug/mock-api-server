# 抓包触发订阅（watch）管线方案

> 来源讨论：[CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION §6/§7/§8](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md)（合成 webhook 触发器、事件溯源式传感器、watch 模式收益与落地序）
> 前置方案：[capture-consumer-seam-plan](../../v0_1_6/capture/capture-consumer-seam-plan.md) / [capture-micro-batch-plan](../../v0_1_6/capture/capture-micro-batch-plan.md)（已落地；本方案复用消费者缝与派发器，不触碰录制数据面）
> 范围定位：落地序第 4~5 步的管线基建前置——先打通「规则评估 → 事件 → 跨进程投递」链路，规则外置与推送 sinks 后续迭代纯增量
> 范围收敛：规则外置 JSON、事件持久化表、webhook/CLI/outbox sinks、MCP 工具、响应 JSON 断言 DSL、规则编辑 GUI、dataManager 事件页、桌宠气泡、`RequestRecorder` 改名，均不在本次范围

## 1. 背景与目标

讨论 §7 把抓包器定为「传感层」：mitmproxy 子进程只产 flow 事件，录制/通知/统计皆为事件消费者；§7.2 明确 watch 模式收益——「触发与录制解耦，关 recorder 留规则消费者即轻量监控态」。本次迭代把该认知产品化：**record 只是恰好往 DB 写数据的特殊消费者，与规则触发消费者是正交订阅，而非两种抓包模式**。

目标：

1. 抓包会话新增「触发订阅」维度：`capture_record`/`capture_watch` 两独立开关，支持只录（现状）/只触发/边录边触发三态；
2. 事件管线走通：`RuleMatchConsumer`（内置规则，RESPONSE 评估）→ 事件 dict → `mp.Queue` → 主进程 sink 分发（log 行 + 实时徽章）；
3. 事件载荷契约一次定形，将来 webhook/CLI sink 直接序列化同一份 dict；持久化与拉取面后续以 persist_sink 纯增量回补；
4. watch 关 = 现状逐字节一致：queue/reader/徽章基建完全不进场，零行为变化。

非目标：

- `capture_rules.json` 外置配置与加载校验面（v1 规则写死内置常量，外置仅换规则源）；
- `capture_event`/`capture_event_hit` 表与 DB mixin（事件纯内存流转，app.log 命中行为唯一痕迹）；
- 推送 sinks（webhook/CLI spawn/outbox）与 `list_capture_events`/规则管理 MCP 工具；
- `response_json_assert` 断言 DSL（§8.3 遗留问题，表达式语法另行定）；
- 规则编辑 GUI、dataManager 事件页（跨仓）、桌宠 toast；
- `RequestRecorder` 改名 `FlowAddon`（名不副实记一笔，本迭代不顺手）。

## 2. 核心决策

| 决策 | 结论 | 理由 |
|---|---|---|
| 录制/触发建模 | `capture_record`/`capture_watch` 两独立 bool 开关 | record 本质是消费者之一（§7.4 拓扑），模式枚举把正交维度压扁且堵死「边录边触发」；两开关还原组合语义 |
| 规则来源 | `BUILTIN_WATCH_RULES` 代码常量 | 本迭代验证管线本体；外置仅换来源，消费/评估/投递零改动 |
| 事件存储 | 纯内存不落库 | 触发数据无需入 DB（用户拍板）；持久化后续以 persist_sink 回补 |
| 事件出子进程 | `mp.Queue` + 主进程 sink 分发 | §7.3「跨进程只放行命中事件」红线；管线是推档基建本体，后续 sink 纯加类型 |
| v1 出口 | log 行 + 实时徽章 + 内存环形缓冲 | 最小可观测闭环；MCP 拉取随持久化另迭代 |
| 事件谓词 | 独立谓词不看 content-type | 录制谓词的 application/json 门对「触发」是错的（CSV 导出类信号） |
| 同 key 命中 | cooldown 窗口内只计数不 emit | 洪泛保险丝；hit_count 语义精确（含 suppressed_count） |

## 3. 配置与类型

`mitmproxy_config.json`（`WORK_FILE_DICT.MITMPROXY_CONFIG.default`）与 `MitmproxyConfig` 各 +2 键：

```jsonc
"capture_record": true,   // 录制订阅：ApiRecordConsumer + StaticAssetConsumer；默认 true = 现状
"capture_watch":  false   // 触发订阅：RuleMatchConsumer；默认 false
```

- 缺键/非法值（非 bool）回落默认 + warn（`incremental_save` 同款严格 bool 校验先例）；
- 两键均为**会话级**配置：子进程 `init` 装配时读一次，改配置需重启抓包会话（include_path 同约束）。

`app_types/` 新增类型：

- `CaptureRule`/`RuleTrigger`/`RuleEvent`/`RuleDispatch`：规则文档结构（字段见 §4）；
- `CaptureEventPayload`：跨进程事件 dict 契约（字段见 §8）；
- `MitmproxyConfig` + `capture_record`/`capture_watch`；
- `MitmproxyRunConfig` 不动（queue 走 spawn 参数，不进 share_dict）。

## 4. 内置规则与谓词

`lib/capture_rule_lib.py`（新增 ~80 行）：规则源常量 + 评估谓词单点。将来外置 JSON 时本文件即 `load_capture_rules` 的落点，结构不变。

```python
BUILTIN_WATCH_RULES: List[CaptureRule] = [{
    'id': 'builtin.demo.api',
    'name': '演示规则',
    'enabled': True,
    'trigger': {
        'source': 'capture',            # 预留：timer / file / test_run
        'method': [],                   # HTTP 方法列表；空=任意
        'url_pattern': '<测试端点正则>',  # 必填；空/非法=不匹配
        'response_status': 200,         # int | int[] | '2xx'；缺省=任意响应
    },
    'event': {
        'type': 'demo.hit',
        'description': '链路验证占位规则',
    },
    'dispatch': {'cooldown_seconds': 10},
}]
```

字段取舍（§讨论 §6.5 schema 草案裁剪）：保留前两类全部字段——语义本体 `id`/`method`/`url_pattern`/`response_status`/`event.type`/`cooldown_seconds`，零迁移预留 `name`/`enabled`/`source`/`description`；不写 `dispatch.sinks`/`response_json_assert`（v1 无消费方）。

`match_capture_rule(rule, method, url, status_code) -> bool`：

- 评估序：method（空=任意）→ response_status（int/数组精确、`'2xx'` 前缀通配、缺省=任意）→ `is_url_match(url, url_pattern)`（复用现有正则语义；空 pattern 不匹配）；
- 不检查 content-type——事件谓词独立于录制谓词；
- `enabled: false` 的规则在装配侧过滤，不进评估循环。

## 5. 子进程侧：RuleMatchConsumer 与装配

`module/capture_consumers.py` 新增 `RuleMatchConsumer`（~150 行，`CaptureConsumer` 协议）：

- `__init__(rules, event_queue, session_id)`：rules 由装配侧注入（测试可注入 fake 规则）；DB 零接触；
- `handle(RESPONSE, flow)`：逐规则 `match_capture_rule` 评估；一条 flow 命中多条规则产多条事件；
- **cooldown**：`last_emit_at: Dict[(rule_id, dedupe_key), float]` 内存抑制；窗口内命中 `suppressed[key] += 1`；窗口外 emit 载荷带 `suppressed_count = suppressed.pop(key, 0)`；
- `dedupe_key = md5(rule_id + method + url + sorted_params)`——与 `build_response_cache_keys` 同套 key 思路，含 rule_id 防不同规则事件互相折叠；params 排序复用 `format_and_sort_json_string`；
- `queue.put_nowait(payload)`：满即丢 + 节流 warn（首次及每百次一条，同 PENDING_MAX_KEYS 保险丝先例）；
- `flush()`（done() 收尾钩子）：残余 suppressed 以「最后一次命中 payload + suppressed_count」补 emit——会话尾巴计数不丢。

装配（`module/request_catch.py`）：

```python
consumers = []
if self.capture_record:
    consumers += [ApiRecordConsumer(...), StaticAssetConsumer(...)]
if self.capture_watch:
    consumers += [RuleMatchConsumer(BUILTIN_WATCH_RULES, self.event_queue, self.session_id)]
if not consumers:
    CATCH_LOGGER.warning('抓包会话无任何消费者，纯代理运行')
self.dispatcher = FlowDispatcher(consumers)
```

- `load_mitmproxy_config` + 两键读取校验；`__init__` + `event_queue` 参数（None 容忍：watch 关时不建）；
- `done()`：`flush_all()` 后若 queue 非 None 推 `None` 哨兵（优雅关闭排空标记）；
- `ApiRecordConsumer.handle` 内 params 提取段（GET query / POST 三 content-type 分支）抽 `mitmproxy_lib.extract_request_params(flow) -> str` 供两消费者共享——行为保持重构，既有测试背书。

`module/asyncio_mitmproxy_server.py`：`run_mitmproxy`/`start_mitmproxy` 签名 + `event_queue` 透传（`get_log_queue()` 同位先例；watch 关传 None）。

## 6. 跨进程事件通道与主进程投递

**生命周期**（`qt_win/app.py`）：

- `capture_watch` 开（启动前 `ConfigFileManager` 读键）：`self._watch_event_queue = Queue()`（`multiprocessing` 新 import）→ `start_mitmproxy(..., event_queue=...)` → ready 后 `_watch_event_reader` 线程起跑（`@create_thread(daemon=True)`）；
- watch 关：queue/reader/徽章均不建——基建完全不进场。

**reader + sink 分发**（daemon 线程，非 UI 线程）：

```python
while True:
    item = queue.get(timeout=0.5)
    if item is None or self._watch_reader_stop:
        break  # 先 get_nowait 排空残余再退
    APP_LOGGER.info('watch 命中: {type} {method} {url} -> {status}')
    self._recent_events.append(item)             # deque(maxlen=100) 环形缓冲
    self.watch_hit_signal.emit(item)             # Qt 队列回 UI 线程
```

- `_recent_events`（`collections.deque(maxlen=100)`）留在 dispatcher 侧：徽章 tooltip/将来明细查看的零成本原料；
- `watch_hit_signal = Signal(dict)`；槽函数文案「监控中 · 命中 N · 最近 {event_type}」（计数含 suppressed_count 并入）；
- **排空双保险**：`None` 哨兵（done() 正常路径）+ `_watch_reader_stop` 标志 + `get(timeout)` 超时循环（`terminate()` 强杀路径无哨兵兜底）；
- `_stop_catch_server`/`_terminate_mitmproxy_process`：进程收尾后置 stop 标志 → drain → 清 queue/reader/session 引用。

**徽章**：`qt_ui/main_win/win_ui.ui` `catchTitleRow` 加 `watchHitStatusLabel`（`managedBrowserStatusLabel` 旁），`pyside6-uic` 重生成；可见性矩阵复用 `_refresh_managed_browser_widgets` 同款模式——仅 `watch 会话 && RUNNING` 显示。

## 7. UI 改动（`mitmproxy_config_win.ui` + dialog）

- 「录制接口数据」`captureRecordCheckBox`：默认勾；`toggled` 联动置灰 include_path/static_include_path/incremental_save/flush_batch_size 四组**录制侧**控件（`managedBrowserCheckBox.toggled → setEnabled` 先例）；
- 「监控规则触发」`captureWatchCheckBox`：默认不勾；tooltip「规则当前为内置测试规则，外置编辑为后续迭代」；
- `confirm`：写回两键 + 「至少启用一项」校验（双全关 → `msg_error` 不提交、不关窗）；子进程空清单 warn 兜底（防御双保险）；
- 弹窗高度适配（592→~630，kind-changes 先例）；样式复用 `CHECK_BOX` 片段。

## 8. 事件载荷契约

```python
# CaptureEventPayload（dict，可 pickle 跨进程；将来 webhook sink 直接序列化）
{
  'event_type': 'demo.hit',        # 事件枚举（agent 订阅键）
  'rule_id': 'builtin.demo.api',   # 规则身份（管理面句柄）
  'rule_name': '演示规则',
  'description': '链路验证占位规则',
  'session_id': 'capture-YYYYMMDD-HHMMSS-xxxxxxxx',
  'method': 'POST',
  'url': 'https://...',
  'status_code': 200,
  'dedupe_key': 'md5...',
  'params_trunc': '{...}',         # ≤2048 字符
  'resp_md5': 'md5...', 'resp_size': 12345,
  'resp_excerpt': '...',           # ≤2048 字符；二进制留空
  'suppressed_count': 0,           # cooldown 内被压制的重复命中数
  'hit_at': 'YYYY-MM-DD HH:MM:SS.mmm',
}
```

`id` 与 `event.type` 分工：id 是规则 identity（改名不动），type 是事件 identity（订阅/分发键）；`dedupe_key` 含 rule_id 防跨规则折叠。

## 9. 并发与时序

- reader daemon 线程 `get(timeout=0.5)` 轮询：哨兵/标志即出，`get_nowait` 排空退出——无 join 死等；
- watch 关 → queue 为 None：reader 不起、consumer 不装，`put_nowait` 永不可达；
- badge 更新必须经 signal（reader 非 UI 线程，Qt 直触控件禁止）；
- 子进程崩溃场景：queue 中已 emit 未读走部分丢失（fire-and-forget 损耗窗，如实记录）；reader 靠超时循环自然退出，不阻塞会话收尾。

## 10. 测试计划

| 文件 | 用例 |
|---|---|
| `tests/lib/test_capture_rule_lib.py`（新） | `BUILTIN_WATCH_RULES` 集合法性断言（id 唯一/正则编译/字段齐备）；`match_capture_rule` 谓词矩阵：method 空与非空、status int/数组/'2xx'/缺省、url_pattern 命中与 miss、enabled 装配侧过滤 |
| `tests/module/test_capture_consumers.py`（增） | 注入 fake 规则：匹配矩阵/一 flow 多规则多事件/cooldown 窗口内只计数/窗口外 emit 带 suppressed_count/flush 残余补发/queue `put_nowait` 断言 |
| `tests/module/test_request_catch.py`（增） | record/watch/双开/双关四态装配清单；两键非法值回落；done() 哨兵推送；event_queue None 容忍 |
| reader 轻集成 | fake queue 喂 dict → `watch_hit_signal` 发射 + `_recent_events` 缓冲断言 |
| 行为保持背书 | 既有 `extract_request_params` 重构由 264+ 用例覆盖 |

## 11. 影响面清单

| 文件 | 改动 | 性质 |
|---|---|---|
| `config/work_file.py` | `capture_record`/`capture_watch` 默认键 | 增量 |
| `app_types/mitmproxy_types.py`（+规则/事件类型文件） | 类型增补 | 增量 |
| `lib/capture_rule_lib.py` | 新增 ~80 行 | 纯增量 |
| `lib/mitmproxy_lib.py` | 抽 `extract_request_params` 共享 | 行为保持重构 |
| `module/capture_consumers.py` | +`RuleMatchConsumer` ~150 行 | 增量，既有消费者不动 |
| `module/request_catch.py` | 两键读取 + 组合装配 + queue 入参 + done() 哨兵 | 装配点改造 |
| `module/asyncio_mitmproxy_server.py` | `event_queue` 透传 ~6 行 | 增量 |
| `qt_win/app.py` | Queue/reader/sinks + 徽章槽 + 启停清尾 ~130 行 | 主改动面 |
| `qt_win/mitmproxy_config_dialog.py` + `qt_ui/mitmproxy_config_win/win_ui.ui` | 双 checkbox + 置灰/校验 + 高度 + 重生成 | UI 面 |
| `qt_ui/main_win/win_ui.ui` + `qt_win/app.py` | `watchHitStatusLabel` + 重生成 + 槽接线 | UI 面 |
| `tests/` | §10 三处新增/增补 | 测试面 |

红线自查：子进程零网络 I/O（只 `put_nowait`）✅；消费者异常隔离（`FlowDispatcher` try/except）✅；watch 关=现状零侵入 ✅；daemon 子进程约定不动 ✅。

## 12. 实施步骤

1. `feat(catch)`：类型 + `capture_rule_lib` + `RuleMatchConsumer` + 组合装配 + queue 贯通 + 主进程 reader/徽章/启停（管线全链，含单测）；
2. `feat(qt)`：弹窗双 checkbox + 置灰矩阵 + 至少一项校验 + 两处 `.ui` 重生成（可并入 1 单 commit）。

## 13. 风险与开放项

| 风险/开放项 | 对策/说明 |
|---|---|
| Queue 洪泛（宽规则+猛刷接口） | cooldown 默认抑制 + `put_nowait` 满丢+节流告警 |
| 用户误以为 include_path 过滤事件 | 控件归属式置灰 + 触发侧 tooltip 点明内置规则 |
| 内置规则误触发刷屏 | 占位规则 url_pattern 取窄（测试端点），cooldown 默认 10s |
| `.ui` 重生成 diff 噪音 | 人工比对一轮（既有惯例） |
| reader 线程泄漏 | daemon + stop 标志 + drain 有界 + join 后清引用 |
| 事件无持久化 | 设计如此：重启即无、app.log 留痕；persist_sink 回补为后续坑位 |
| 规则外置 | 仅换 `capture_rule_lib` 规则源（常量→`load_capture_rules`），管线零改动 |

## 14. 冒烟矩阵（验收）

| 场景 | 预期 |
|---|---|
| record-only（默认） | 与现状逐行为一致：api_data/static 入库、徽章不出现 |
| watch-only | 命中规则 flow → app.log 命中行 + 徽章「命中 N」+ 最近 event_type；api_data 零写入 |
| cooldown | 窗口内重复命中不增量；过窗后 hit_count 含 suppressed_count |
| record+watch 双开 | api_data 入库与事件 emit 并行互不干扰 |
| 双关提交 | 弹窗 msg_error 拦截不提交 |
| 停止/强杀 | 两路径 reader 均退出无残留；正常停止路径残余 suppressed 补 emit |

## 15. 实施记录

> 增量追加，不改正文。

- 类型层与配置：`app_types/mitmproxy_types.py` + `RuleTrigger`/`RuleEvent`/`RuleDispatch`/`CaptureRule`/`CaptureEventPayload` 类型，`MitmproxyConfig` + `capture_record`/`capture_watch` 两键；`config/work_file.py` 模板默认值 `true/false`。
- `lib/capture_rule_lib.py` 新增：`BUILTIN_WATCH_RULES`（演示规则 `/api/demo` + status 200 + cooldown 10s）、`match_capture_rule`（method→status→url 谓词）、`is_capture_watch_enabled`（严格 bool 回落，主进程读开关先例同款）。
- `lib/mitmproxy_lib.py`：抽 `extract_request_params(flow)` 共享（GET query/POST 三分支 content-type），`ApiRecordConsumer` 改用，行为保持。
- `module/capture_consumers.py` + `RuleMatchConsumer`：RESPONSE 阶段逐规则评估，cooldown 按 `(rule_id, dedupe_key)` 内存抑制，`suppressed_payloads` 残压 `flush()` 补发，`put_nowait` 满丢+节流 warn。
- `module/request_catch.py`：两开关严格 bool 读取回落 + 正交组合装配（record→两 recorder，watch→RuleMatchConsumer，双关空清单 warn）+ `done()` 推 `None` 哨兵；`module/asyncio_mitmproxy_server.py` 三层透传 `event_queue`。
- `qt_win/app.py` 主进程侧：`is_capture_watch_enabled` 快照 → watch 开才建 `mp.Queue`+reader daemon 线程（`get(timeout)` 循环 → 哨兵/stop 退出 → 排空）；sink = APP_LOGGER 命中行 + `deque(100)` 环形缓冲 + `watch_hit_signal`；徽章 `watchHitStatusLabel`（「监控中 · 命中 N · 最近 type」）；`_terminate_mitmproxy_process`/`_stop_catch_server`/READY 归位三路径清尾。
- UI：`main_win/win_ui.ui` catchTitleRow + watch 徽章；`mitmproxy_config_win/win_ui.ui` + `captureRecordCheckBox`/`captureWatchCheckBox` 双勾选行（y532）、高度 592→624、confirm 下移；两 `win_ui.py` 经 pyside6-uic 重生成；弹窗侧归属式置灰（录制关 → 过滤条件/边抓边存/阈值禁）+「至少启用一项」校验。
- 测试：`tests/lib/test_capture_rule_lib.py` 新建（内置规则合法性 + 谓词矩阵 + 开关回落）；`tests/module/test_capture_consumers.py` +12 用例（命中/多规则/cooldown 压制补发/出窗带积压/满丢/None queue/二进制 excerpt）；`tests/module/test_request_catch.py` +8 用例（四态装配/回落矩阵/done 哨兵/内置规则端到端）。
- 验证：`ruff check` 归零；`pytest` 全量 392 用例通过（1 skip）。

## 16. 方案修正

> 增量追加，不改正文。

- 2026-12-27（方案讨论用户拍板）：「`capture_rules.json` 外置仅换规则源」预留方向作废——规则源改定 `capture.db`（sink/事件类型词表同库；规则快照经 `share_dict` 下传子进程而非子进程自读），详见 [capture-config-db-plan](capture-config-db-plan.md)。
