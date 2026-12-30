# Agent 集成形态设计讨论报告

> 讨论日期：2026-12-30
> 参与者：项目作者 × Devin
> 性质：思维碰撞记录，非实施承诺；若立项实施，各方向拆 `plans/vX_X_X/` 起正式方案
> 前置：本文基于 devin_acp 轮次级会话语义变更（`docs/plans/v0_1_7/capture/capture-agent-acp-round-session-changes.md`）之后的再讨论

## 1. 背景与动机

watch 事件投递层（devin_cli / devin_acp 两种 sink）当前形态：命中规则后把观测数据包（`<<<EVENT_DATA` 包裹 + 「非指令」尾注）注入 devin 会话。**只推上下文，不带任何 action**——agent 收到数据后干什么没有任何显式来源，只能靠自身自主性或会话既有语境。

讨论起点是三个现实约束的碰撞：

- **会话锁的根本矛盾**：devin 会话锁（Desktop 打开即持锁 ~10min）使「可推送」与「可围观」互斥——专用会话整轮持有只能事后看，借用会话一打开推送就断流。「实时围观被推送的会话」在 devin 模型下根本不存在，所有观看天然都是事后的；
- **成本模型错位**：每事件一次 `session/prompt` = 一个付费回合。无人指挥时 agent 只回「收到」——轮内推送本质在烧钱攒没人看的上下文；
- **用户的真实用法**：推必要数据 + 工具写记忆文件，提取/分析等活由用户自己在对话框指挥 agent 干——**人机共驾**而非无人值守。

由此引出的方向性问题：工具该往「agent 编排层」走多远？结论是**供给层止步，不碰编排**——详见 §2 与 §8。

## 2. 核心认知与决策总览

| 决策点 | 结论 |
|---|---|
| 架构范式 | **filesystem-as-interface**：工具是快照生产者（文件落盘），会话是工作台（用户指挥 agent 消费）；对照 Playwright 快照模式 |
| 层定位 | 供给层非编排层：招人（会话供给）+ 发岗位说明 + 递观测报告即止；不建任务 DAG/结果校验环/多 agent 协调 |
| 投递主通道 | **文件优先**：事件 → 脱敏 → 落盘（0 回合成本）；agent 推送降级为可选叙事层 |
| agent 读事件主通道 | **MCP pull**（`list_capture_events` 等）：fs jail 无关，任何会话可达；fs 直读是 workdir 覆盖时的白捡通道 |
| 文件写入边界 | **工具只写事实，不写解读**：事件/payload/manifest 是事实层；token 提取、诊断报告等判断产物归 agent |
| devin push sink | 保留为雏形基建（无人值守唯一通路），观测优先不扩展 |
| charter 系统 | **否决**：人格活在用户对话里，无需工具侧角色实体（§8） |
| 共享浏览器 | 托管浏览器加 CDP 端口，playwright-mcp attach 同实例——probe 先行验证（§5） |
| 热更新 | 缺口只在「数据内容变更生效」；切组本来就零重启（§6） |

## 3. 会话锁视角下的角色重定位

三分天下消解锁问题：

```
数据面：capture → 脱敏 → 文件（events.jsonl / payload / manifest）——无锁
控制面：MCP 工具（mock 数据 / 测试组 / 事件查询）——无状态服务，无锁
执行面：任意 agent 会话（用户自己的 / 专用 spawn 的）——锁只绑这一个持有者
```

- **文件不需要锁、MCP 是无状态服务**——锁回归本职：「谁会话在说话」；
- 用户自己会话做执行位时**零竞争**（用户本就持有锁），现场指挥、可围观、可插嘴——最贴「对话框指挥」的用法；
- 专用 acp 会话做执行位时锁持有**有界**（run 时长分钟级，不像 watch 常驻几小时），且观测走工件与 MCP 回报而非会话窗口。

## 4. file sink 设计草案

新 sink 类型 `file`（`BaseAgentSink` 同级兄弟，`_deliver` 改落盘；复用队列/聚合/背压/脱敏全链）：

```
<output_dir>/
  <round_id>/                    # 分片第一层：按抓包轮次天然有界
    manifest.json                # 轮级索引：session_id、起止、规则清单、计数、分片列表
    events-0001.jsonl            # 分片第二层：达上限滚号（如 500 条或 8MB）
    events-0002.jsonl
    payloads/
      <event_id>.{json,txt}      # 分片第三层：每事件一文件 + 单文件上限截断
```

- **三层治三种膨胀**：轮目录跨轮隔离；JSONL 滚动治单轮无限长；payload 单文件天然离散；
- **留存**：保留最近 N 轮或总量上限，sink 启动时清扫最老轮目录；manifest 使清理/检索便宜；
- **容错**：worker 单线程 append+flush；manifest 轮内周期落中间态、轮末写终态；
- 与 `captured_events` 表的关系：文件是**面向 agent/人的物化层**，从投递流 write-as-delivered，不查库两路独立；
- 配置面 v1 最小集：`output_dir` / `shard_max_events` / `payload_max_bytes` / `retention_rounds`。

### 4.1 备选形态（后补）

`script`/`exec` sink：事件喂用户任意脚本，灵活性拉满但引入任意代码执行面（崩溃/阻塞/输出管理）。file 管标准化产出、script 管开放扩展，v1 只上 file。

## 5. CDP 共享浏览器

**目标**：playwright-mcp 不另起浏览器，attach 进抓包接管的同一个托管浏览器实例。

- 改动面：`build_launch_cmd` 加 `--remote-debugging-port={port}`（port 走 `capture_config.json`，默认固定值/0=关）；devin 全局 `mcp_config.json` 加 playwright-mcp 条目 `--cdp-endpoint http://127.0.0.1:{port}`；
- 兼容性先天利好：Chrome 136+ 要求 remote-debugging 必须配非默认 user-data-dir——托管浏览器本就强制独立 profile，天然免疫；
- **共驾价值**（共享浏览器的独有收益）：CDP attach 不排斥人操作——人手动登录（流量被抓）→ agent 同一登录态接力执行；UI 动作与 API trace 天然同时间轴；
- fallback：`managed_browser` 关闭场景无 CDP 可用，playwright-mcp 常规自启 + `--proxy-server` + `--ignore-https-errors`（流量仍被抓但浏览器分离、登录态不共享），可作第二 MCP 条目并存。

### 5.1 探针先行（explore/）

动工前写 `probe_playwright_cdp` 验证：

- attach 到 proxy+独立 profile+SPKI pin 的 Chrome/Edge 是否顺（flags 组合兼容性是主要未知）；
- 新标签页/截图/点击/接管已有标签页能力面；
- 人同时在窗口操作时 playwright 调用是否受阻（共驾实测）；
- Edge 与 Chrome 表现差异、断线重连表现；
- playwright-mcp `--cdp-endpoint` 的版本支持区间。

### 5.2 已知边界

- CDP 端点无鉴权（绑 127.0.0.1，dev 场景可接受，文档注明）；
- attach 只有默认 context，不可开隔离 context——对共享登录态目标反而是特性；
- 浏览器不在跑时 playwright 调用全灭无 fallback，需 `get_capture_state` 类探测工具 + 工具描述写清；
- Job Object 陪葬语义不变：app 死→浏览器死→attach 断开。

## 6. 热更新边界

「当场造数据」是链路唯一未闭合环节：

- **切组不需要热更新**：运行时 flag（`SELECT enabled=1` 请求时判定）本就零重启；
- **缺口只在数据内容**：api_data/group_map 启动时加载，新建/编辑需重启生效（TEST_GROUP 讨论稿 §2.5 明记欠账）；
- 形态：热更新开关（默认关）+ MCP `reload_mock_data` 或写后自动重载；代价是接受「请求进行中换数据」的一致性语义；
- 变通：setup 阶段预置数据 → 重启一次 → 开跑，断一次不破流程。

## 7. devin push sink 的保留定位

- 两种现有 sink 不拆不扩，作为「小型自动化雏形基建」留存——独有价值是**无人值守推送**这一条边；
- 成本纪律：每事件一付费回合，只适合低频高价值触发，cooldown/digest 闸必须守住；
- 「接口状态诊断」等用途大概率在「文件 + 用户事后指挥」模式已可满足；acp push 留给真·无人值守需求出现时再评估；
- 会话供给语义已就位：轮次级会话（每轮新会话）+ workdir 文件记忆 = 短期/长期记忆分层，无额外改动。

## 8. 已否决 / 延后项

| 项 | 结论与理由 |
|---|---|
| charter 系统（角色实体表） | **否决**：人格/边界活在用户对话里即可；工具侧角色实体是编排层方向的过度建设 |
| 规则级 `action_prompt` 字段 | 延后：用户指挥模式下不需要；若无人值守需求复活再评 |
| 编排层能力（任务 DAG / 结果校验环 / 多 agent 协调 / 任务重试语义） | **explicit non-goals**：每过一条即开始写编排引擎，与工具定位相悖 |
| 提示词库实体（playbook 词表） | v2 候选：步骤级提示词（`test_step.process/target`）先跑，复用需求被验证再抽公共片段 |
| script sink | 后补：file 先行，开放扩展口留待真实需求 |
| 提示词结构化 schema（GWT 等） | 否决：自然语言 + 写法约定（可观察断言引导），LLM 的活不抢回工具侧 |
| `session/delete` GC / 旧会话清理 | 二期：轮次级会话逐轮积累，先留作审计台账 |

## 9. 落地节奏建议

```
① file sink            —— 确定性工程，解锁 watch 分析与 test trace 两条线的工件基础
② CDP flag + 探针      —— 共享浏览器可行性证伪优先
③ 编排 v1 范围定稿      —— TEST_GROUP 方案立细项，依赖 ①② 结论（切组不需要热更新）
④ 热更新立项            —— 「当场造数据」成为高频痛点时再动
⑤ list_capture_events  —— 与 ① 配套或紧随其后（agent 读事件的主通道）
⑥ devin push sink       —— 原样保留零投入
```

关键排序逻辑：每一步都不赌未验证假设——①无依赖可直接立项；②探针证伪；③硬依赖只有①②；④按真实痛点评审。

## 10. 遗留问题清单

| 项 | 说明 |
|---|---|
| CDP attach 兼容性 | flags 组合、Edge 差异、共驾、断线——探针验证后回填结论 |
| fs jail 边界 | 事件文件落 `server/data/` 时跨 workdir 会话读不到 → MCP pull 为主读通道，文件布局优先服务人与服务端 |
| run↔trace 关联 | `__mock_did` 参数出现在捕获事件中可筛；`begin_test_run` 记录 capture session_id 双保险——随测试组方案细化 |
| CDP 端口冲突 | 固定端口被占的探测与报错面 |
| playwright-mcp 依赖 | 用户机需 Node/npx；`@playwright/mcp` 版本 pin 策略 |
| 无人值守变体 | spawn acp run 会话跑测试协议 = 同一形态可选扩展，先不立 |

## 11. 关联文档

- [TEST_GROUP_DESIGN_DISCUSSION](TEST_GROUP_DESIGN_DISCUSSION.md) —— 测试组编排方案（本讨论的下游消费方）
- [CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md) —— 抓包与 agent 挂载点前身讨论
- [CAPTURE_EXTENSION_DISCUSSION](CAPTURE_EXTENSION_DISCUSSION.md) —— 抓包衍生用例与生命周期触发器/批注机制提案（本稿范式的外延应用）
- `docs/plans/v0_1_7/capture/capture-agent-acp-round-session-changes.md` —— 轮次级会话语义（已实施 d912ed6）
- `explore/devin/FINDINGS.md` —— devin CLI/ACP 能力基线（锁语义、MCP 免配置接入等实证依据）

---

## 续：2026-12-30 — devin sink 封存策略（同日续谈，细化 §7 并修正 §9）

push sink 虽被 file-first 范式边缘化，但**做一半的基建不如做完整再封存**——趁代码刚落地、测试仍绿、设计上下文还热时收尾验证，留给未来的是验证过的资产而非半失忆的遗产。

### 封存前完成标准（有界，做完即止）

| 项 | 内容 |
|---|---|
| 代码审查 | `devin_acp.py`/`acp_client.py` 边角过一遍：respawn 循环上限、stop 时 in-flight prompt 处理、-32015 退避、`session/new` 超时重试孤儿、`prompt_timeout` 行为——测试覆盖主路径，边角靠人眼 |
| 真机 E2E | 探针验过的是 ACP 机制，「抓包命中→队列→投递→devin 会话真出现回合」的端到端链路需实际跑通一次——封存质量的核心证据，依赖本机 devin 环境人工验证 |
| 轮次语义手验 | `capture-agent-acp-round-session-changes.md` §5 三项：空 id 两轮出两会话且 DB 恒空、预填 id 领养、杀进程 respawn 领养 |

### UI 隐藏语义（web-v3）：藏入口不藏数据

- **藏创建/编辑路径**：新建 sink 的 type 只给 `file`；devin_acp/devin_cli 表单入口移除；
- **不藏存量行**：已存在的 agent sink 仍须列表可见（标灰「高级类型」或只读化）——enabled 但不可见的 sink 会在后台静默烧 token；
- **DB 层不动**：存量配置保持有效，复活只需放开 UI，零迁移；
- **连带豁免**：acp 表单 `prompt_timeout` 丢值 bug 随入口隐藏自然埋葬，不再单修。

### 封存路标

方案文档/FINDINGS 标注「agent push sink：已验证封存，UI 隐藏，DB 直配可用」——避免将来误读代码状态。

### 落地节奏修正（替换 §9 序号）

```
① devin sink 审查收尾 + E2E   —— 封存质量（原 §9 未列，新增前置）
② file sink                   —— 新主通道（原①不变）
③ CDP flag + 探针              —— 共享浏览器证伪（原②顺延）
④ web-v3 可见性调整            —— file 暴露、agent 入口藏、存量只读（须 ② 完成后）
⑤ 编排 v1 范围定稿             —— 依赖 ②③ 结论
⑥ 热更新立项                   —— 按真实痛点评审
⑦ list_capture_events          —— 与 ② 配套或紧随其后
```

①② 互不依赖可换序；④ 硬依赖 ②（file sink 存在才有可暴露之物）。§7 的「保留定位」结论不变，本节补的是「封存前先完成验证」这一前提。
