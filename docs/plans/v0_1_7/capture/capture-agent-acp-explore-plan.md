# devin acp 投递通道可行性探索方案

> **版本基线**：`devin 3000.17.27`（`B:\Windsurf\resources\app\extensions\windsurf\devin\bin\devin.exe`）——CLI 协议面随版本演进，本方案与探针结论仅对该基线有效；探针脚本内置版本自检，漂移时先比对再采信结果
> 来源讨论：[CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md) §4.3/§6.4/§7.4（app→agent 数据交换、合成 webhook、投递层拓扑）+ 2026-12-29 会话讨论（sink 数据结构评审 → 唤起方案靠谱度 → ACP 候选）
> 前置方案：[capture-agent-sink-plan](capture-agent-sink-plan.md)（已落地；本探索验证其 `devin_cli` 执行体的换代/变体可能，不触碰既有管线）
> 性质：**可行性探索（spike）**，交付物是结论矩阵，不是可上线代码；探针脚本落 `explore/devin/` 留档，产物 transcripts 不入库
> 范围收敛：不实现 ACP sink、不动 `lib/agent_dispatch/`、不改 sink 数据结构；`claude -p`/`codex exec` 对照验证仅口头记录，不写探针

## 1. 背景与目标

`devin_cli` sink 现状：`devin -r <id> -p <msg>` 向 Desktop 既有会话注入文本回合。两个结构性代价已在 2026-12-29 讨论中定因——**借用了交互式会话当消息总线**：

- `session_locked`：Desktop 加载过的会话持有激活驻留锁（关视图 ~15min 才释放），投递静默驻留；
- 上下文污染：交互式会话假设用户全程在场，事件注入持续堆任务语境，会话越长越歪。

2026-12-29 实测 `devin.exe --help`（3000.17.27）：CLI 盘面较 plan 时代（3000.17.16）新增 `acp`/`daemon`/`rm`/`-c`/`--export`/`--prompt-file`/`--permission-mode`/`--process-model` 等命令与旗标——其中 `devin acp` 是 ACP（Agent Client Protocol）stdio JSON-RPC 服务，属于「外部工具驱动 agent」的协议层通道，与 `-r -p` 文本注入是两种形态。

本探索回答一个问题：**`devin acp` 能否成为 watch 投递的换代执行体**（消掉锁+污染，并可能顺手解「叫醒后没抓手」）。

非目标：ACP sink 的工程实现（探针通过后再单独立项）；sink 数据结构调整（workdir/session_id 重定位讨论挂账，等本探索结论）；其他 agent CLI 的探针。

## 2. 机制认知（已确认事实）

### 2.1 ACP 协议基本面（公开资料核对）

| 项 | 事实 |
|---|---|
| 定位 | Zed 发起（2025-08-27，Gemini CLI 首发参照实现），「agent 界 LSP」：JSON-RPC 2.0 over stdio |
| 治理 | 2026 年转联合治理（JetBrains 任 lead maintainer）；Rust/TS SDK 已 1.0；ACP Registry 已上线 |
| 采用面 | registry 协议矩阵（2026-12-28）43 个 agent 探活：claude-acp、codex-acp、copilot、gemini、kimi、qwen、opencode、openhands、junie 等 |
| 版本 | v1 稳定；v2 Preview。`initialize` 协商：client 报最高支持版，agent 取 ≤ 请求值最高版，全无交集报 `-32022` |
| 核心原语 | `initialize`/`authenticate` → `session/new` → `session/prompt`（流式 `session/update` 通知）→ `session/cancel`；能力位含 `loadSession`/`session/list`/`session/resume`/`session/fork` |
| 反向请求 | agent → client：`session/request_permission`（工具批准）、`fs/read_text_file`、`fs/write_text_file`、`terminal/*` |
| auth | 矩阵显示 27/43 agent `session/new` 返回 `auth_required`——`initialize` 的 `authMethods` 必须处理，不能假设直通 |

### 2.2 devin CLI 新盘面（2026-12-29 本机实测）

- `devin acp`：stdio ACP server；`--process-model daemon|in-process`；`--agent-type`（summarizer/review/codemap/lister）；`--model`/`DEVIN_MODEL`；`--cloud` 中继
- `devin daemon start|stop|status`：acp client 共享的后台会话宿主；`stop` 保存卸载会话，busy 会话需 `--force`/询问
- session CRUD 已齐：`list --format json`（按 cwd 过滤）、`-p` 隐式建、`rm [--force]`、`-c` 续最近、`--export` 导出
- 其他：`--prompt-file`（大 payload 走文件）、`--permission-mode`（normal/accept-edits/smart/dangerous/autonomous）
- 架构暗示：help 自述 REPL spawn "in-process ACP server"——**devin TUI 本就是自家 agent 的 ACP client**，`devin acp` 是内部 wire protocol 的公开面，非 bolt-on 实验
- 本地状态：`%APPDATA%/devin/cli/`（sessions.db SQLite+WAL、session_locks/、transcripts/）

### 2.3 设计中心差异（诚实前提）

ACP 设计中心是「编辑器 ↔ agent」交互会话（反向请求族为 IDE 场景设计）；我们的用法是**无头任务派发**，偏中心但协议兼容——前提是反向请求必须有程序化应答策略，否则 agent 一调工具即卡死。

## 3. 验证问题清单

| # | 问题 | 判定标准 | 对应决策 |
|---|---|---|---|
| Q1 | 握手与能力面 | `initialize` 返回 `protocolVersion`/`agentCapabilities`（`loadSession`/`promptCapabilities`/`mcpCapabilities`）/`authMethods` | 全案地基 |
| Q2 | **锁语义** | ACP 会话是否进 `devin list`/Desktop 列表；Desktop 打开后 ACP `session/prompt` 是否受阻；与 `devin -r` 交叉持锁表现 | 换代与否的决定项 |
| Q3 | **隔离性** | 同 cwd 两 ACP 会话上下文互不可见 | fresh-per-event 模式前提 |
| Q4 | 连续性 | `loadSession`/`session/resume`/`session/fork` 能力真伪与实效 | pinned/fork 会话模式可选性 |
| Q5 | 权限模型 | agent 调工具是否回 `session/request_permission`；能否程序化 auto-approve；`--permission-mode` 对 acp 生效路径 | 无人值守硬前提 |
| Q6 | **MCP 挂载** | `session/new` `mcpServers` 能否把我们 `127.0.0.1:8765` mock 服务塞给 agent 并真实调通 | 「叫醒+抓手」协议级闭环 |
| Q7 | process-model | daemon/in-process 差异；client 断开后 daemon 会话驻留（`daemon status`） | 常驻 vs 随会话生灭选型 |
| Q8 | 鲁棒性 | stderr 噪音/行分隔 JSON 边界、`session/cancel`、超时、子进程崩溃重连 | 工程底线 |

## 4. 文件结构

```
explore/devin/
  acp_client.py          # 最小 ACP stdio 客户端（transcript 优先，不预设 schema）
  probe_capabilities.py  # Q1
  probe_lifecycle.py     # Q3/Q4/Q2a（会话可见性初判）
  probe_lock.py          # Q2b/Q7
  probe_permission.py    # Q5
  probe_mcp.py           # Q6
  probe_robustness.py    # Q8
  transcripts/           # 每次运行 JSONL 双向流水（.gitignore，不入库）
```

- `explore/` 为新顶层目录（探索脚本留档区，区别于 `tests/` 回归测试）；脚本手动 `uv run python explore/devin/probe_x.py` 执行，不进 CI
- 探针风格：函数即场景，stdout 打 `PASS/FAIL/OBSERVE` + 观察值；**不 assert 死**——探索要观察报告不要回归门槛，但保持可收编进 pytest 的形态备用

## 5. `acp_client.py` 设计（~180 行）

- `AcpProcess`：`Popen(devin acp [--process-model X])`，stdin/stdout pipe，**行分隔 JSON**（每行一消息）；reader 线程解析，response 按 `id` 派 Future，request/notification 进回调表
- API：`request(method, params, timeout)` / `notify` / `on_request(method, handler)` / `on_notification(method, handler)`
- **反向请求策略表**：`session/request_permission` 可配 auto-approve/deny/记录后超时；`fs/*`/`terminal/*` 应答（探针期最小实现：记录+合理应答，不真开终端）
- **transcript**：全消息（方向+时戳+原文）写 `transcripts/<ts>.jsonl`——协议认知以观察为准，内存 schema 可能过时
- stderr 独立收集（噪音排查，防混入 stdout 解析）；进程回收 terminate→kill 兜底
- auth：构造 `authenticate` 应答路径，`initialize` 返回 `authMethods` 非空时可走通

## 6. 探针场景拆解

### 6.1 `probe_capabilities.py`（Q1）

`initialize`（protocolVersion=1，`clientCapabilities` 声明 fs/terminal 能力）→ dump `agentCapabilities`/`authMethods`/`agentInfo` + 协商版本；非空 `authMethods` 时跑 `authenticate` 流。

### 6.2 `probe_lifecycle.py`（Q3/Q4/Q2a）

- `session/new{cwd: workdir, mcpServers:[]}` → 记 `sessionId`
- `session/prompt`：「回复 PING_ACK 和工作目录」→ 收 `session/update` 流 + `stopReason` + 延迟
- 第二次 `session/new` → 「上个会话我给你的数字？」→ **隔离判定**（答不出=上下文独立 ✅）
- 按 Q1 能力位跑 `session/load`（或 `session/resume`/`session/fork`）→ 回第一会话追问已知事实 → **连续性判定**
- 前后各 `devin list --format json`（cwd=workdir）diff → **ACP 会话是否入列**（Desktop 可见性初判）

### 6.3 `probe_lock.py`（Q2b/Q7，含人工步骤）

- ACP 持会话中 → 另跑 `devin -r <id> -p` → `session_locked`？反向同理（`-r` 持锁时 ACP prompt）
- `[人工]` Desktop 打开该会话 → ACP `session/prompt` → 成功/locked/排队
- `--process-model daemon` 重跑：daemon 持锁与 Desktop 加载互斥关系；`daemon status` 会话驻留数

### 6.4 `probe_permission.py`（Q5）

- prompt「执行 echo hello 告诉我输出」逼工具调用 → 观察 `session/request_permission` → auto-approve → 回合完成？
- `--permission-mode` 对 acp 的生效路径（flag 不在 acp 子命令上：可能走环境变量/默认 autonomous/规则配置）

### 6.5 `probe_mcp.py`（Q6，重点场景）

- `session/new{mcpServers:[{name:"mock", type:"http", url:"http://127.0.0.1:8765/mcp"}]}`（字段名以 Q1 能力面回报为准）
- prompt「调用 mock 服务的 list_mock_apis 报条数」→ agent 真调通 = **被唤醒 agent 出生自带 mock 工具**——「叫醒有、抓手无」的协议级解法

### 6.6 `probe_robustness.py`（Q8）

`session/cancel` 中断长回合；spawn 超时 kill 后重连；stderr 噪音量观察；daemon 模式 client 断开后 `daemon status` 残留会话。

## 7. 决策出口矩阵

| 结论组合 | 出口 |
|---|---|
| Q2 无锁 + Q3 隔离 + Q5 可批 | `acp` 执行体立项（sink 换代，`-r -p` 退役候选） |
| 锁仍在但 Q6 MCP 挂载通 | sink 保留 devin_cli 形态，补 `session_mode: fresh`（`-p` 无 `-r`）+ acp 变体并行评估 |
| Q2 全灭 | 回 `claude -p`/`codex exec` 对照路线（`cli_inject` 执行体抽象立项） |
| 附加上限 | Q6 通 = 独立立项价值：「叫醒+抓手」闭环不依赖 sink 形态 |

## 8. 风险与开放项

| 项 | 说明 |
|---|---|
| ACP 版本偏差 | 本方案协议认知据公开资料+help 文本；transcript-first 设计兜底，schema 以实测为准 |
| 反向请求完备性 | devin 可能不发 `session/request_permission` 而直接 autonomous——反而省事；也可能发 `terminal/*` 要求 client 供终端，探针最小应答可能不够 |
| auth 形态 | `devin auth login` 已登录预期免 auth；若 `authMethods` 返回非空需补 `authenticate` 流程 |
| daemon Windows 行为 | `daemon status` 实测为空（从未运行）；Windows 下 daemon 生命周期未验证 |
| ACP 会话可见性双刃剑 | 进 Desktop 列表=有锁风险但有观赏性；不进=无锁无 clutter 但用户看不到 agent 干活——结论影响 UI 叙事 |
| explore/ 目录定位 | 新目录的入库边界（脚本入档 vs 产物 gitignore）本次定例 |

## 9. 影响面清单

| 面 | 改动 |
|---|---|
| `explore/devin/` | 新增（7 脚本 + transcripts/） |
| `.gitignore` | `explore/**/transcripts/` 忽略规则 |
| 既有代码 | **零改动**（不动 `lib/`、`module/`、`qt_win/`、capture.db schema） |
| 测试 | 无 pytest 新增（探针手动跑；`acp_client.py` 若收编可补 `tests/explore/` 单测） |
| 依赖 | 零新增（stdlib subprocess/threading/json） |

## 10. 实施步骤

1. `acp_client.py` + `probe_capabilities.py` 先行——握手不通全案终止；
2. `probe_lifecycle.py`（Q3/Q4/Q2a 一次跑齐）；
3. `probe_permission.py` + `probe_lock.py`（Q5/Q2b，含人工 Desktop 步骤）；
4. `probe_mcp.py`（Q6，前置 Q1/Q5 过）；
5. `probe_robustness.py` + `daemon` 对比（Q7/Q8）；
6. 结论矩阵回填本文档「实施记录」，决策出口转正式 plan 或归档。

## 11. 实施记录

### 2026-12-29 —— 探针全量跑通（devin 3000.17.27）

执行环境：`devin 3000.17.27`（基线一致，各探针版本自检通过）；workdir=`B:\project\pycharm\mock-server-workspace`；全量双向流水存 `explore/devin/transcripts/`（未入库）。探针产生的 8 个测试会话已 `devin rm --force` 清理，`devin daemon` 已停，验证用后台 MCP 进程已收。

#### 结论矩阵

| # | 判定 | 证据 |
|---|---|---|
| Q1 握手 | ✅ | `initialize` 直通；`agentCapabilities.loadSession=true`、`mcpCapabilities={http,sse}`；`authMethods` 空——复用 `devin auth login` 态，**免 authenticate**（registry 矩阵 27/43 auth_required 的坑 devin 没踩） |
| Q2 锁语义 | ⚠️ 锁仍在，但方向反转后成特性 | ACP 会话**进 `devin list`**（Desktop 可见）；ACP 持有的会话对 `devin -r` 返回 `session_locked`——锁协议共享，ACP 不是免锁通道。但方向反着读：**我方 ACP client 持有的专用 sink 会话天然排他**，Desktop/`-r` 无法染指。`session/close` 返回 `{}` 成功但**不放锁**（负向发现）；Desktop 打开 ACP 会话是否抢锁未实测（人工步骤跳过，见遗留项） |
| Q3 隔离 | ✅ | 会话 B 对会话 A 授意的数字无记忆——fresh-per-event 前提成立，上下文污染在协议层消掉 |
| Q4 连续性 | ✅ 部分 | `session/load` 续接成功（agent 记得前一会话事实）；`session/fork` → `-32601 Method not found`（devin 未实现，fork 模式不可用） |
| Q5 权限 | ✅（双刃剑） | **零 `session/request_permission`**：工具自主执行到底（echo、grep、读文件、跑 sqlite 全程无批准往返）——无人值守天然通；代价是 agent 侧无安全闸，闸门得我方在 prompt/工具面自控 |
| Q6 MCP 抓手 | ✅ **超出预期** | devin 启动时自动连接全局 `mcp_config.json` 配置项——agent **免 `session/new` 传参**即见 `mock-api-server` 工具面，实测真实调用 `list_mock_apis`/`get_mock_guide` 完成任务。「叫醒+抓手」闭环**不依赖 sink 形态、零配置成本**（唯一前提：mock MCP 服务在跑） |
| Q7 daemon | ✅ | `daemon status` 可见会话驻留（client 断开不清场）；daemon 持有同样进锁协议；`daemon stop` 正常卸载 |
| Q8 鲁棒 | ✅ | `session/cancel` → `stopReason=cancelled`（~2.5s）；kill acp 进程 → 在途请求 0s 内 `-32000` 失败（管道关闭即时传播，不会悬挂）；`devin rm` 删除生效；stderr 噪音不构成 stdout 解析干扰 |

#### 决策出口

命中出口矩阵第二行 + 附加上限：

- **锁仍在** → `acp` 不构成「免锁换代」，但「我方持有专用会话=天然排他」使锁从缺陷变语义——**方向推荐：sink 新增 `acp` 执行体，配 `session_mode: fresh|pinned`（daemon 常驻持有），不再借用户会话**
- **Q6 独立价值确认** → 全局 `mcp_config.json` 已让被唤醒 agent 出生自带 mock 工具面，「叫醒+抓手」闭环在现有 `devin_cli` sink 上就已部分成立（agent 被 `-r -p` 戳醒后同样能调 MCP——前提同样是服务在跑）
- 现场观察：agent 遇 `list_mock_apis` 报 `unable to open database file`（探针环境 db 路径 quirk）后**自主迂回直读 sqlite 完成作答**——工具可达性与数据正确性是两件事，prompt 契约要预期 agent 的迂回行为

#### 遗留开放项

- Desktop 打开 ACP 会话是否抢锁（人工步骤两次跳过未验；若抢，sink 会话被用户误打开的恢复策略要设计）
- `session/new` 的 `mcpServers` 参数形态未验（全局配置已够用，该项失去优先级）
- ACP v2、`--permission-mode` 对 acp 的生效路径未追（Q5 显示默认即 autonomous）
- `claude -p`/`codex exec` 对照仍属口头记录（devin 侧结论足够推进，对照降级为备选）

#### 转正式 plan 时的输入结论

`acp` sink 执行体设计要点：常驻 ACP client（in-process 即可，不必 daemon）+ 专用会话池（fresh=每事件 `session/new`、pinned=首事件建会话后 `session/load` 复用）+ prompt 应答循环复用 `acp_client.py` 骨架 + GC 策略（`devin rm` 轮换清旧会话防 Desktop 列表膨胀）。sink 数据结构的 `session_id`/`workdir` 语义在 fresh 模式下需重定义（session_id 退化为内部缓存值）。
