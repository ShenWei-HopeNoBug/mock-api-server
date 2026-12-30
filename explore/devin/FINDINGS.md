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
| `acp_client.py`（已 promote 至 `lib/agent_dispatch/acp_client.py`） | 最小 ACP stdio 客户端：行分隔 JSON、request/notify/反向请求应答、JSONL transcript、进程回收。已成为正式执行体底座 |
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

## 执行体对比：`devin_cli` vs `acp`（借用 vs 专属管道）

本质区别一句话：**`devin_cli` 是「每次注入 spawn 一个用完即走的进程」，
`acp` 是「常驻协议进程里养着一组已加载会话」**——其余差异都是这个根的展开。

| 维度 | `devin_cli`（`-r <sid> -p <msg>`） | `acp`（stdio JSON-RPC） |
|---|---|---|
| 进程模型 | 每事件一次 spawn，回合结束进程退出 | 常驻进程（in-process 随宿主生死 / daemon 独立驻留） |
| 锁持有形态 | **瞬时**：仅进程存活期持锁，退出 ≤10s 释 | **驻留**：会话一旦 `load` 进 loaded-set 持到进程死；`close` 不放锁 |
| 寻址 | `-r` 按 id 全局寻址（不绑 cwd） | `session/load` 按 id attach（外部建的也能领养）→ `prompt` 走 loaded-set |
| 消息形态 | 文本进/文本出；锁拒靠 `session_locked` 字符串 | 结构化 JSON-RPC；流式 `session/update`；错误码精确（-32015 锁拒/-32016 未加载/-32000 进程死） |
| 回合控制 | 无中途干预，只能杀进程 | `session/cancel` 2.5s 生效；随时可再注入 |
| 生命周期 | 隐式建（`-p`）+ list/rm | `new`/`load`/`cancel`/`delete` 全协议内 |
| 大 payload | argv 长度受限（`--prompt-file` 兜底） | stdin 无上限，1MB 实测 10s |
| 进程死亡 | 单回合失败，下次重 spawn | 在途请求 0s `-32000` 全灭；持锁 ≤10s 秒释，重启即恢复 |
| 成本 | 每次 spawn 固定开销 + 一回合 | init 一次性 + 一回合——回合成本相同 |

锁窗口对比（同一套锁协议，暴露窗口完全不同）：

```
devin_cli：暴露窗口 = 不注入的全部时间（≈永久）
          用户随时点开 → 下次注入吃 ~10min 死窗（当前驻留重试在扛的债）
acp：     暴露窗口 = sink 未持有期间（启动间隙/重启，秒~分钟级）
          持锁期间用户点开 → 撞 "already open" 被挡 → 接近免疫
```

代价翻过来读：`devin_cli` 回合间隙用户会话是自由的；`acp` 持有期间该会话对
Desktop 是「装修中」——所以 acp 必须配**专用会话**（锁死自家资产无所谓），
借用户会话时只能玩「spawn-注入-即杀」瞬时形态，那就退回 `devin_cli` 同构了。

三条投递语义收敛：

| 语义 | 通道 | 锁表现 |
|---|---|---|
| push 到**专用会话**（可靠投递主路） | acp 常驻持有 | 免疫 Desktop；间隙被点开走 -32015 退避 |
| pull 自**用户会话**（语境消费） | MCP `list_capture_events`（用户会话本就挂 mock MCP，Q6 实证） | 零锁——根本没有注入 |
| push 进**用户会话**（叙事/借用） | `devin_cli -r -p` | 天生带锁伤（目标就是用户会点开的会话），只能 best-effort |

**常见误判修正**：「`devin_cli` 保留注入用户会话的能力」不准确——ACP 也能注入
（S4c 实证）；「围观 sink 干活」在常驻持有时也不成立（用户打不开我方会话，
只能 sink 退出后回看 transcript）。`devin_cli` 的真实留存理由：**更薄**（无
常驻进程）+ 向后兼容 + 瞬时持有不霸占用户资产。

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

- 三路并存而非换代：`acp_devin`（专用会话常驻持有，主路）/ `devin_cli`（借用户会话，
  best-effort 叙事模式，保留不删）/ `list_capture_events` MCP（用户主动拉，无锁）。
- `acp` 执行体：常驻 in-process ACP client（不必 daemon）+ 专用会话池
  （`fresh`=每事件 `session/new`；`pinned`=首事件建会话 + `session/load` 复用）+ `session/delete` GC 轮换。
  实施注（2026-12-30）：pinned 复用边界收窄为「抓包轮次」——自建会话仅内存持有本轮、
  跨轮必新，`session_id` 回写领养机制已拆除；详见
  `docs/plans/v0_1_7/capture/capture-agent-acp-round-session-changes.md`。
- 锁错误面：`-32015` = 会话被占（退避 ~10min 节奏）；`-32016` = 未 load（先 `session/load`）；
  `-32000` = 进程死（重建 client 即恢复，锁随死即释）。
- sink 数据结构：fresh 模式下 `session_id` 退化为内部缓存值（不该让用户填），`workdir` 是一等锚点。
- 「叫醒+抓手」：无需等 sink 换代——只要 mock MCP 在跑 + 全局 `mcp_config.json` 有配置，
  被唤醒的 agent（无论哪条通道）已经能调工具。
