# 抓包 watch 模式 × Devin 主动投递 完整化改造分析报告

> 分析日期：2026-12-13
> 分析范围：`lib/capture/`（规则/匹配/消费者）、`lib/agent_dispatch/`（dispatcher/devin_cli/prompt/config）、`module/request_catch.py`、`qt_win/app.py` watch 接线、`qt_win/mitmproxy_config_dialog.py` 配置面、相关测试
> 对照基线：[capture-watch-trigger-plan](../plans/v0_1_7/capture/capture-watch-trigger-plan.md) / [capture-agent-sink-plan](../plans/v0_1_7/capture/capture-agent-sink-plan.md) 两方案已落地范围 vs [CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md) §6–§8 的终态形态
> 性质：差距分析与改造清单（台账），非实施承诺

---

## 总体评价

两条链路（`flow → 规则评估 → 事件 → mp.Queue → 主进程分发 → devin CLI 注入会话`）已端到端跑通，骨架质量不错：正交开关建模、跨进程只放行命中事件、消费者异常隔离、cooldown/suppressed_count 语义精确、locked 驻留聚合省回合、44+ 测试用例。但两个功能目前都停在**「开发者本机链路验证」形态**——规则与 sink 双双硬编码、且硬编码值是本机私有路径与测试端点；对用户而言既无法配置、也无成本闸、无持久化、无内容脱敏。「做完整」的本质是把管线变成产品：**配置面、可见性、持久化/拉取、安全与成本闸、生态扩展**五块全缺。

| 维度 | 评级 | 说明 |
|---|---|---|
| 管线骨架 | 较好 | 契约定形、正交装配、异常隔离、生命周期清尾完整 |
| 可配置性 | 差 | 规则/sink 全是代码常量，用户零入口；硬编码含本机隐私值 |
| 安全性 | 差 | 抓包内容（含登录凭据）零脱敏直送 agent prompt |
| 成本控制 | 偏差 | 每投递=一次 ACU 回合，仅 cooldown+聚合，无额度闸与可见性 |
| 持久化/拉取面 | 差 | 事件纯内存，无表无 MCP 拉取，agent「被叫醒后没抓手」 |
| 可见性/UX | 中等 | 徽章只计数；待投递/丢弃/锁态对用户不可见 |
| 测试 | 较好 | sink/规则/装配 44+ 用例；GUI 侧接线零覆盖 |

---

## 🔴 高优先级缺口（缺了就不是完整功能）

### 1. 规则与 sink 双硬编码，且写死了本机隐私值

- **规则**：`BUILTIN_WATCH_RULES` 仅一条演示规则，指向开发者自测端点 `www.dreamshopai.com/dreammirror-admin/user/v1/login`（`lib/capture/rules.py:17-34`）。任何用户开 watch 都不会命中——功能对外**实际不可用**。`capture_rules.json` 外置（`WORK_FILE_DICT` + `ConfigFileManager` 同款先例）需回补：schema 版本号 + 加载校验 fail-visible（坏规则跳过+warn，不炸会话），`rules.py` 已预留 `load_capture_rules` 落点。
- **sink**：`BUILTIN_AGENT_SINKS` 把 `session_id='keen-innocent'`、`workdir='B:\project\pycharm\test'`、`devin_path='B:\Windsurf\...'` 三个本机私有值提交进了仓库（`lib/agent_dispatch/config.py:28-37`）。其他机器上 workdir 不存在/devin 探测失败 → sink 静默不可用（仅一行 warn）。方案修正记录（`capture-agent-sink-plan.md` §14）明确这是「先跑通」的降级，`agent_sinks.json` 工作文件方案（plan §4.1）是既定回补项。
- **总闸语义偏离**：原方案 `enabled` 默认关（投递是花钱动作），硬编码版 `AGENT_DISPATCH_ENABLED=True` 默认开（`config.py:22`）——开 watch + 命中即 spawn 外部进程，零用户知情。
- **联动隐患**：子进程 `RuleMatchConsumer` 与主进程 `create_agent_dispatcher` 读同一 `BUILTIN_WATCH_RULES` 常量（`request_catch.py:113`、`app.py:684`）——外置后必须保证两侧读同一来源且同会话快照一致，否则 `rule_id→sinks` 映射与实际命中漂移。

### 2. 投递内容零脱敏

`params_trunc`/`resp_excerpt` 各取前 2048 字符原样进 agent prompt（`rule_match.py:131-134`、`prompt.py`），而演示规则恰好盯**登录端点**——明文凭据会经 `devin -p` 注入会话并落 `sessions.db` transcript。外置规则后用户在任意接口上挂投递同理。需要敏感键掩码（password/token/secret/cookie/authorization 键名黑名单）或规则级字段白名单；`--respect-workspace-trust false` 写死（`devin_cli.py:212`）也应成可选键。

### 3. 成本闸与投递可观测性缺失

每条注入 = 一次完整 agent 回合（真金白银 ACU）。现状仅 cooldown + locked 聚合两道省钱闸；`min_interval`/`daily_cap` 在 plan §10 自认预留未实现。`dropped_count`/`pending_count`/locked 驻留状态只进 `app.log`，用户看不到「丢了多少、在等锁、刚花了 N 回合」——plan §9 预留的「待投递 N」徽章未实施。讨论 §4.4 养鱼「每日额度硬拦/软提醒」是现成参照。

### 4. 目标会话管理是手工暗语

要求用户：Desktop 手工建会话 → 抄 session id → 改代码常量。门槛等于没有用户面。`devin list --format json` 按 cwd 过滤已实证可发现会话（plan §2-B），可做会话选择/创建引导；workdir 与会话作业目录的耦合、locked ~15min 静默期（实测值非契约）需文档化+可配置。CLI 依赖（`devin auth login` 态、`devin -r -p` 未文档化组合的版本漂移）无自检。

### 5. 事件无持久化、无 agent 拉取面

事件纯内存 `deque(100)` + log 行，重启即无。`capture_event` 表 + `list_capture_events` MCP 工具是讨论定调的「最便宜 agent 闭环」（run 中拉模型，讨论 §7.5/§8.2 落地序第 4 步），更是 devin sink 的对偶件——**现在只有「叫醒」没有「抓手」**：agent 被注入事件后想回捞事件全文/历史没有通道，只能靠 prompt 里 2048 字符 excerpt。事件页（dataManager 跨仓）同理依赖持久化前置。

---

## 🟡 中优先级缺口（完整度与可靠性）

### 6. 触发谓词与事件契约单薄

- `response_json_assert` 响应字段断言未实现（§6.5 schema 占位、§8.3 遗留 DSL 待定）——「看得到响应体」正是本方案对浏览器扩展 webRequest 的差异化优势，断链只表现为不触发的 fail-silent 语义也靠它；
- 仅 RESPONSE 阶段评估（`rule_match.py:50`），`trigger.source` 预留的 timer/file/test_run 非 HTTP 源未起步；
- `payload.include_request`/`max_bytes` 截断档位不可配（`PAYLOAD_TRUNC_LIMIT` 全局 2048）；
- payload 的 `run_id`/`step_seq` 关联位（讨论澄清二预留，接 test_run_step 闭环）未加；
- `hit_at` 用本地时区字符串无 TZ 标记。

### 7. 事件可见性与通知面弱

- 徽章仅「监控中 · 命中 N · 最近 type」，无明细查看入口——`_recent_events` deque(100) 原料现成，差一个事件列表对话框/页；
- `_on_watch_hit` 每条 +1，`suppressed_count` 未并入徽章计数，与 plan §6「计数含 suppressed_count 并入」表述有出入（口径需定：命中次数 vs 事件条数）；
- 桌宠 toast sink（单向出声原则已定义）、系统通知均无；
- watch-only 会话用户看不到「监控中但零录制」的状态差异说明，tooltip 也未解释规则在哪配。

### 8. 投递可靠性与收尾语义

- 驻留队列内存态：app 崩溃/停抓包即丢（`_stop_watch_reader` 先停 dispatcher 再 drain → 尾部事件**按设计不投递**），outbox 落盘兜底是既定坑位；
- `MAX_ERROR_RETRIES=3` 后整批丢弃仅 warn，无用户感知/无事后追认；
- 投递生命周期绑死 watch 会话——「dispatcher 常开、事件源可换」还是「随会话生灭」的产品语义待定（影响 outbox 与常驻监控设计）；
- `SPAWN_TIMEOUT_SECONDS=600` 硬杀后按错误重试计，长回合被误杀的风险存在；
- `_drain_watch_queue` 后退出路径下，排空事件进 `_recent_events` 但 dispatcher 已停 → 这批事件只进缓冲不投递，语义需明示。

### 9. sink 生态未起步

仅 `devin_cli` 一种执行体：webhook（讨论定调「v1 推送面收窄至一个冷启动 webhook」）、outbox、桌宠 toast 均未实现；无 per-sink/per-rule 消息模板（prompt 全局一份，event_type 无法定制措辞）；「CLI 注入」未抽象（claude/aider 类 `-r -p` 同构执行体的扩展位）；sink 健康检查（版本/登录态探测）缺位。

### 10. 工程债与文档

| 项 | 位置 | 说明 |
|---|---|---|
| 事件 mp.Queue 无界 | `app.py:680` `Queue()` 未传 maxsize | `RuleMatchConsumer._emit` 的 `queue.Full` 洪泛保险丝（`rule_match.py:99-103`）永不触发，宽规则+猛刷可撑内存——**保险丝是空的** |
| watch-only 仍摸 DB | `request_catch.py:50` | `MockDB()` 构造即连接+DDL+checkpoint+迁移（`base.py:32-46`），watch 纯触发态应零 DB 接触；`create_work_files` 同理无条件跑 |
| reader 走 `create_thread` | `app.py:880` | 台账已知「丢句柄/异常」，reader 线程异常静默吞掉 |
| GUI 侧零测试 | — | `_watch_event_reader`/`_dispatch_watch_event`/徽章/装配接线无测试文件（plan §10「reader 轻集成」未兑现） |
| `RequestRecorder` 名不副实 | `request_catch.py:36` | plan 已记账未还：录制只是消费者之一，addon 应名 FlowAddon |
| 文档零覆盖 | `README.md`/`MCP.md` | watch/触发/投递整功能无章节；「改配置需重启抓包会话」未说明；MCP 工具面无规则/事件入口 |
| 打包兼容性 | `build.py` | `devin.exe` 探测依赖 Windsurf 安装位，非 Windsurf 环境静默不可用 |

---

## 🟢 骨架上做得对的（保持）

- `capture_record`/`capture_watch` 正交双开关建模（讨论 §7.4 拓扑的忠实落地），watch 关 = 基建零进场；
- 跨进程只放行命中事件的红线守住了（子进程零网络 I/O，`put_nowait` 唯一出口）；
- `CaptureEventPayload` 契约一次定形，将来 webhook sink 直接序列化同一份 dict；
- cooldown 按 `(rule_id, dedupe_key)` 抑制 + `suppressed_count` 不丢 + `flush()` 补发，计数语义诚实；
- locked 驻留无硬超时 + 解锁聚合 digest，是把 ACU 成本当一等公民的设计；
- runner 注入可测性、`enabled` 严格 bool 回落、warn 节流、三路径幂等清尾，工程纪律在线；
- prompt 的 `<<<EVENT_DATA>>>` 包裹 + 「观测数据非指令」明示，不可信文本边界意识正确。

---

## 改造清单（按落地序分组）

| 批次 | 项 | 内容 | 影响面 |
|---|---|---|---|
| **A 配置面** | A1 规则外置 | `capture_rules.json` 工作文件 + `load_capture_rules`（版本/校验/坏规则跳过），演示规则退役或默认 disabled | `work_file.py`、`lib/capture/rules.py`、`request_catch.py`、`app.py` 装配点 |
| | A2 sink 外置 | `agent_sinks.json`（plan §4.1 原案）+ `enabled` 总闸默认关；`BUILTIN_AGENT_SINKS` 隐私值出库；UI 至少加投递总开关与 sink 状态指示 | `work_file.py`、`agent_dispatch/config.py`、配置弹窗 |
| | A3 双端规则源一致 | 子进程与主进程 dispatcher 读同一外置源、同会话快照 | 装配链路 |
| **B 安全与钱** | B1 内容脱敏 | 敏感键掩码/规则级字段白名单，进 prompt 前过滤 | `rule_match.py`/`prompt.py` |
| | B2 成本闸 | `min_interval`/`daily_cap` 投递预算 + dropped/pending/locked 状态外露（徽章/日志行） | `devin_cli.py`、`dispatcher.py`、徽章 |
| | B3 trust 旗标可配 | `--respect-workspace-trust` 成可选键 + 风险提示 | `devin_cli.py`、配置 schema |
| **C 持久化与拉取** | C1 `capture_event` 表 | 事件落库（session_id 溯源），record 同套 DB mixin 先例 | `lib/db/`、schema、装配侧 persist_sink |
| | C2 MCP 拉取 | `list_capture_events`（+游标/过滤）；`list/create/update_capture_rules` agent 自助注册 | `mcp_server.py`、文档集 |
| | C3 事件查看 UI | `_recent_events` 明细对话框（Qt）或 dataManager 事件页（web-v3 跨仓） | `qt_win`/web-v3 |
| **D 能力深化** | D1 `response_json_assert` | DSL 定语法（点路径限定子集先行）+ 断言评估进 `match_capture_rule` | `rules.py`、类型 |
| | D2 会话管理 | `devin list` 发现 + 选择/创建引导 + locked 态可观测 | `agent_dispatch`、GUI |
| | D3 sink 扩展 | webhook（冷启动正路）/outbox 落盘兜底/toast；CLI 执行体抽象 | `agent_dispatch/` |
| | D4 事件契约增补 | `run_id`/`step_seq` 关联位、UTC 时间戳、payload 档位可配 | 类型 + consumer |
| **E 工程收尾** | E1 queue 容量 | `mp.Queue` 传 maxsize 激活满丢保险丝 | `app.py:680` 一行 |
| | E2 watch-only 零 DB | `MockDB`/`create_work_files` 延迟到 record 开才建 | `request_catch.py` |
| | E3 GUI 测试与文档 | reader/徽章/装配接线测试；README/MCP.md 功能章节；演示规则隐私值清理 | `tests/`、docs |

---

## 建议落地序（投入产出排序）

1. **A1+A2+B1 一批**：配置外置 + 隐私出库 + 脱敏——没有这批，功能对外不可用且不敢开；
2. **B2+B3**：成本闸与投递状态可见——放量前的安全带；
3. **C1+C2**：持久化 + MCP 拉取——讨论定调的最便宜闭环，也让 devin 投递「叫醒后有抓手」；
4. **D2+C3**：会话管理降门槛 + 事件可见性——从「能跑」到「能用」；
5. **D1+D3+D4**：断言 DSL、webhook/outbox、测试编排关联——能力面扩展；
6. **E 批**随各阶段顺手还（E1/E2 改动极小可提前）。

---

## 处理进度跟踪

> 逐项处理时在此处勾选记录。

- [ ] 规则外置 `capture_rules.json` + 双端规则源一致（A1+A3）
- [ ] sink 外置 `agent_sinks.json` + 总闸默认关 + 本机隐私值出库（A2）
- [ ] 投递内容脱敏（敏感键掩码/字段白名单）（B1）
- [ ] 成本闸（min_interval/daily_cap）+ 投递状态可见（待投递徽章）（B2+B3）
- [ ] `capture_event` 持久化 + `list_capture_events` MCP 工具（C1+C2）
- [ ] 规则管理面（JSON 校验 / MCP 规则工具 / 编辑 UI）（C3 关联）
- [ ] `response_json_assert` 断言 DSL（D1）
- [ ] devin 会话发现与引导（`devin list` 接入）（D2）
- [ ] webhook/outbox/toast sink 扩展（D3）
- [ ] 事件 mp.Queue 容量上限（激活满丢保险丝）（E1）
- [ ] watch-only 零 DB 接触（E2）
- [ ] GUI 侧接线测试 + README/MCP.md 文档补齐（E3）

---

**一句话结论**：管线骨架是真材实料，但当前形态是「只对开发者本机成立的一次性验证」——规则指向私人测试端点、sink 指向私人会话、内容不脱敏、花钱没闸。补全路径清晰且大半已有既定方案（两份 plan 的范围收敛清单本身就是 backlog），A/B 两批做完才算「功能上线」，C/D 批做完才算「功能完整」。
