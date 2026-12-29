# devin acp 探索结论（FINDINGS）

> **版本基线**：`devin 3000.17.27`（`B:\Windsurf\resources\app\extensions\windsurf\devin\bin\devin.exe`）。
> 本文件全部结论仅对该基线负责——`devin acp` 的协议面随版本演进，升级后先跑 `probe_capabilities.py`
> 比对能力面再采信本文。各探针脚本内置版本自检，漂移时会先告警。
>
> 验证日期：2026-12-29 ｜ workdir：`B:\project\pycharm\mock-server-workspace`
> 方案文档：[`docs/plans/v0_1_7/capture/capture-agent-acp-explore-plan.md`](../../docs/plans/v0_1_7/capture/capture-agent-acp-explore-plan.md)（§11 同步结论矩阵）
> 原始证据：`transcripts/*.jsonl`（全量双向流水，gitignore 不入库，重跑即再生）

## TL;DR

`devin acp` **不是免锁通道**（锁协议与 `-r`/Desktop 共享），但它把三个问题一次解掉：
上下文污染（`session/new` 天然隔离）、会话生命周期可控（new/load/cancel/rm 全套原语）、
锁的方向反转（我方持有的专用会话天然排他）。外加意外收获：**被唤醒 agent 经全局
`mcp_config.json` 免配置自带 mock MCP 工具面**——「叫醒+抓手」闭环不依赖任何 sink 形态已成立。

## 结论矩阵（Q1–Q8）

| # | 判定 | 实测证据 |
|---|---|---|
| Q1 握手 | ✅ 直通 | `initialize` 返回 `agentCapabilities.loadSession=true`、`mcpCapabilities={http,sse}`；`authMethods` 空——复用 `devin auth login` 态，免 `authenticate` |
| Q2 锁语义 | ⚠️ 锁仍在，方向反转 | ACP 会话进 `devin list`（Desktop 可见）；ACP 持有 → `devin -r` 返回 `session_locked`；daemon 持有同理；`session/close` 返回 `{}` 成功但**不放锁**（负向发现） |
| Q3 隔离 | ✅ | 会话 B 对会话 A 授意的数字无记忆——fresh-per-event 前提成立 |
| Q4 连续性 | ✅ 部分 | `session/load` 续接成功（记得前会话事实）；`session/fork` → `-32601 Method not found`（未实现） |
| Q5 权限 | ✅ 双刃剑 | **零 `session/request_permission`**：echo/grep/读文件/跑 sqlite 全程无批准往返——无人值守天然通；代价是 agent 侧无安全闸，闸门要我方在 prompt/工具面自控 |
| Q6 MCP 抓手 | ✅ 超预期 | devin 自动连接全局 `mcp_config.json`——**免 `session/new` 传参**即见 `mock-api-server` 工具面，真实调通 `list_mock_apis`/`get_mock_guide` |
| Q7 daemon | ✅ | `daemon status` 可见会话驻留（client 断开不清场）；daemon 持有同样进锁协议；`daemon stop` 正常卸载 |
| Q8 鲁棒 | ✅ | `session/cancel` → `stopReason=cancelled`（~2.5s）；kill acp 进程 → 在途请求 0s 内 `-32000` 失败；`devin rm` GC 生效；stderr 不污染 stdout 解析 |

## 关键机制事实

- **锁协议共享**：`session_locks/<id>.lock` 对 ACP/daemon/Desktop/`-r` 一视同仁。锁不消失，但
  「sink 持有专用会话」让它从缺陷变语义——别人进不来。
- **`session/close` 不放锁**：返回 `{}` 成功，随后 `devin -r` 仍被拒。释放时机未探明
  （疑似随持有者进程退出/超时，~15min 静默期是否适用未验证）。
- **会话 Desktop 可见**：`session/new` 建的会话出现在 `devin list` 与 Desktop 列表。
  双刃：用户能看见 sink 干活（观赏/审计好），也能点开（抢锁风险，见未验证项）。
- **agent 会迂回**：`list_mock_apis` 报 `unable to open database file`（探针环境 db 路径 quirk）后，
  agent 自主改用 sqlite 直读库完成作答。工具可达 ≠ 数据正确，prompt 契约要预期迂回行为。
- **会话删除**：`devin rm --force <id>` 即时生效（2/2），输出含会话首条消息摘要；会话名由
  首轮 prompt 自动生成（`twisty-mule (创作一篇800字以上的主题不限散文)`）。
- **零权限摩擦的代价**：acp 默认即 autonomous——投递方要自己承担"agent 会真干活"的后果
  （它能跑 shell、改文件），sink prompt 必须写清楚边界。

## 文件索引

| 文件 | 内容 |
|---|---|
| `acp_client.py` | 最小 ACP stdio 客户端：行分隔 JSON、request/notify/反向请求应答、JSONL transcript、进程回收。**可直接作正式执行体底座** |
| `probe_common.py` | 版本自检（基线 3000.17.27）/ `WORK_DIR` / `devin list` helper / 报告器 / spawn_acp |
| `probe_capabilities.py` | Q1：握手 + 能力面 + auth 探测 |
| `probe_lifecycle.py` | Q2a/Q3/Q4：new→prompt→隔离→load→`devin list` 可见性 |
| `probe_lock.py` | Q2b/Q7：ACP 持锁 × `devin -r` 交叉；daemon 模式；`session/close` 放锁验证（含 `[人工]` Desktop 步骤） |
| `probe_permission.py` | Q5：工具调用是否触发权限请求 |
| `probe_mcp.py` | Q6：mock MCP（127.0.0.1:8765）可达性与真实调用 |
| `probe_robustness.py` | Q8：cancel / kill 在途失败 / `devin rm` GC / 噪音统计 |
| `probe_lock2.py` | 二轮自动批：锁释放时机（ACP/CLI）/ `session/delete` / v2 协商 / `-r` 反向锁+跨目录 / 大 payload |
| `probe_desktop_reverse.py` | 二轮人工：Desktop 持锁下我方 load/prompt/`-r` 三向探测（参数 `<session_id>`） |
| `probe_desktop_lock.py` | 已退役：交互式 stdin 循环在 agent shell 不可写，功能由 reverse 探针替代（留档参考） |

重跑：`uv run python explore/devin/probe_<x>.py`（前置：`devin auth login` 态有效；
probe_mcp 需 mock MCP 服务在跑：`uv run python -c "from module.mcp_server import run_mcp_server; run_mcp_server(work_dir='.')"`）。

## 二轮补验（2026-12-29 下午，全绿）

锁语义全链路 + 零碎能力项，见 `probe_lock2.py` / `probe_desktop_reverse.py`。

### 锁机制完整图景（核心收获）

- **锁 = `.lock` 文件的排他文件句柄**，内容只是 PID。`session_locks/` 下 1200+ 残留文件
  永不清理——**活性看「文件是否被活进程打开」，不看文件存在**（`cat` 得 "Device or
  resource busy" = 有人持有；可读 = 持有者已死的残留）。
- **释放时机分持有者类型**：
  | 持有者 | 释放时机 | 实测 |
  |---|---|---|
  | ACP/daemon 进程 | 进程死亡即释 | **≤10s**（sink 崩溃恢复零成本） |
  | `devin -r`/`-p` 一次性 CLI | 进程退出即释 | **≤10s** |
  | Desktop | **打开视图即持锁**，切走后驻留计时 | **≈10min**（传言 15min 的实测值） |
- **Desktop 仅「查看打开」就抢锁**：`session/load` → `[-32015] "already open in
  another process"`；`devin -r` → `session_locked` 同文案。对称地，我方持锁时
  Desktop 打不开该会话（撞同样提示）——**漏洞窗口 = sink 未持有期间用户点开**。
- **错误面分两条**：`-32015`（load 阶段，锁拒、文案明确）vs `-32016`（prompt 阶段，
  「本进程未加载该会话」——与锁无关）。S4b 期间的 `-32016` 是未加载不是锁拒；
  `session/prompt` 前必须 `session/load`（进程内 loaded-set 语义）。
- **ACP 可 attach 外部会话**：锁释放后 `session/load`+`prompt` CLI 建的会话成功——
  pinned-sink 可以领养既有会话，不强制自建。

### 其余补验项

| 项 | 结果 |
|---|---|
| `session/delete` | ✅ 存在且生效（返回 `{}`，`devin list` 中消失）——GC 可走纯 ACP |
| v2 协商 | `protocolVersion=2` 请求回落到 **1**——devin v1-only |
| `-r` 跨 workdir | ✅ 错误 cwd 下 `-r` 照常寻址+注入——**`workdir` 不是寻址键**，只过滤 `devin list` 与决定 spawn 执行目录（sink schema 悬案结案） |
| 大 payload | 10KB/100KB/1MB 全通（1.6s/2.3s/10.0s）——stdin JSON-RPC 无体积焦虑 |
| 会话持久化 | 无 prompt 的 `session/new` 不落盘（GC 时 `no session found`）——会话至少要喂一轮 |
| `session/close` | 返回 `{}` 成功但**不放锁**（进程内 loaded-set 不随 close 卸载） |

### 补验后对 sink 立项的修正输入

- **锁窗口收窄成「未持有期间」**：acp sink 应**常驻持有**专用会话（load 后不放），
  让 Desktop 撞 "already open" 提示挡在门外；比「用时 attach」安全。
- **崩溃恢复很便宜**：进程死掉锁 ≤10s 秒释，sink 重启重连无死窗。
- **Desktop 误开兜底**：若 sink 进程恰好没持有（启动间隙/重启中）用户点开 →
  load 吃 `-32015` → 按 ~10min 驻留期退避，重试节奏建议 60s 起步。
- `-r` 寻址与 workdir 无关 → sink 的 `workdir` 字段语义纯化：它只是 **agent 作业目录**
  （`session/new` 的 cwd），不承担寻址职责。

## 未验证条目（升级 devin 或立项前需补）

| 项 | 现状 | 影响 |
|---|---|---|
| `session/new` 的 `mcpServers` 参数形态 | 全局配置已够用，未验参数注入 | per-sink 定制工具面时需要 |
| `--permission-mode` 对 acp 生效路径 | 默认 autonomous 已够用，flag 路径未追 | 需要收紧权限时的配置入口 |
| ACP v2 | 确认协商回落 v1；v2 能力面（resume/fork 等）随 devin 升级再探 | fork 原语若落地是隔离+连续兼得的新选项 |
| `session/unload`/`session/close` 的放锁语义 | close 不放锁已确认；是否存在显式 unload 未穷举 | 常驻持有模型下「主动放锁」的需求 |
| Desktop 持锁期间 sink 会话可见性表现 | Desktop UI 上撞 "already open" 的具体提示形态未截图 | UX 细节，非阻塞 |
| daemon 长驻稳定性 | 短验通过；长时运行/内存/断线重连未测 | 常驻 sink 进程模型选型（in-process 已够则跳过） |
| `claude -p` / `codex exec` 对照 | 口头记录未探针 | devin 结论已够推进，对照降级备选；跨 agent 抽象立项时再补 |
| auth 过期场景 | 当前登录态有效未遇阻 | token 过期后无人值守的恢复路径（ops 条目） |

## 对 sink 立项的输入结论

- `acp` 执行体：常驻 in-process ACP client（不必 daemon）+ 专用会话池
  （`fresh`=每事件 `session/new`；`pinned`=首事件建会话 + `session/load` 复用）+ `devin rm` GC 轮换。
- sink 数据结构：fresh 模式下 `session_id` 退化为内部缓存值（不该让用户填），`workdir` 是一等锚点。
- 「叫醒+抓手」：无需等 sink 换代——只要 mock MCP 在跑 + 全局 `mcp_config.json` 有配置，
  被 `-r -p` 戳醒的 agent 已经能调工具。
