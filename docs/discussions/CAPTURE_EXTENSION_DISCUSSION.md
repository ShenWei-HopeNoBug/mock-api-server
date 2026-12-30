# 抓包功能衍生用例讨论报告

> 讨论日期：2026-12-30
> 参与者：项目作者 × Devin
> 性质：思维碰撞记录，非实施承诺；机制类提案立项后转 `plans/` 起正式方案
> 前置：文件优先范式与 file sink 形态见 [AGENT_INTEGRATION_DISCUSSION](AGENT_INTEGRATION_DISCUSSION.md)；抓包/代理演进见 [CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md)

## 1. 背景与定位

抓包系统的底层能力可被抽象为一句话：**任何经代理的流量 → 结构化事件档案**。这个能力对「抓包意图」无感知——规则匹配的是流量特征，不是使用目的。mock 数据建设是打包好的主用例，但同一套机制（规则匹配 → 事件 → file sink 落盘 → agent 分析）天然支持一批衍生用例，边际成本为零。

**实证先例**：本工具的抓包文件链接解析曾被实际用作图片/视频爬虫——「衍生用」不是推测，是已经发生过的用法。

定位边界：衍生用例享受机制红利，但**不为它们加专用编排**——重放、调度、反爬对抗等留在仓外（供给层止步红线与 AGENT_INTEGRATION 稿一致）。

## 2. 衍生用例全景

| 用例 | 核心机制 | 成本 | 状态 |
|---|---|---|---|
| API 侦察/考古（广撒网→定点收） | 宽规则 + file sink + agent 聚类分析 | 轮末 1 回合 | §3 |
| 内容资产抓包（.md/.xml/.json 等） | URL/扩展名规则 + payload 文件 | 0 回合 | §4 |
| 驱动式采集（真浏览器爬虫） | CDP 共驾 + playwright-mcp + file sink | 按会话有界 | §5 |
| record 录制副产品自动化 | 录制管线被动消费同一流量 | 0 回合 | §6 |
| 办公数据管道（无 API 系统接出口） | 浏览器导出动作触发 + agent 加工 | 轮末 1 回合 | §5.3 |
| 用户批注/标记 → 轮末回应 | 平行事件流条目 + end 触发载荷 | 含于轮末回合 | §7.2 |

## 3. API 侦察工作流：广撒网 → 定点收

```
轮1（侦察）：宽规则（url_pattern=.* 或按域名圈定）+ file sink → 用户正常操作页面
  → events.jsonl 攒下全部接口调用 + payload
轮1末：agent 读 manifest/事件文件
  → dedupe_key 聚类画出 API 面（"45×/api/feed、3×/api/user"）
  → 按响应内容反推用途 → 接口地图 → 轮2 规则建议
轮2（采集）：窄规则定点绑定 file sink → 只记目标接口
```

- **成本结构是优势位**：全量记录 0 回合（写文件免费）、分析 1 回合、定点采集又是 0 回合；
- **动作→接口关联断点**：agent 看得到调用看不到界面动作——**「标记」机制补位**：操作前打标记 → 「标记后 1 秒内的调用 = 该动作触发的接口」；批注一句话（「我点了导出」）定位更精确；
- 闭环多一步：agent 分析产出可直接是**轮2 规则 JSON 草案**，人拷入配置即完成窄化（agent 建议、人拍板，分工守界）；
- 盲区：WebSocket/SSE 流量不走 HTTP request 形状，侦察时「应有但未见」先怀疑这条。

## 4. 内容资产抓包

URL 扩展名正则（`\.(md|xml|json|ya?ml|csv|txt)(\?|$)`）即可现成命中——机制零改动，价值密度却不同：这类请求是**内容资产**而非接口调用。

- **`.xml`**：sitemap.xml = 免费站点地图（全站 URL 枚举，侦察→采集的入口）；RSS/Atom 结构化订阅流；遗留 XML API；
- **`.md`**：AI 时代红利——llms.txt、文档站 markdown 端点、配置/说明原文；
- 信息密度比 HTML 高一量级，agent 处理不用解 DOM；
- **sitemap 驱动的采集闭环**：抓 sitemap → agent 枚举 URL 清单 → 编排逐条访问 → 每次定点抓包——单次抓包性价比天花板；
- 先例实证：抓包文件链接解析已被用作图片/视频爬虫（静态资源 URL 收集）。

### 4.1 设计连带点

- **payload 截断张力**：`.md/.xml` 文档最易超 `payload_max_bytes`，却又正是目标本身——考虑按 sink/规则给不同上限，截断必须记 `truncated` 标记（agent 见标记改走别的途径取全量）；
- **匹配维度扩展（遗留项）**：扩展名匹配依赖 URL 形态；更鲁棒是规则模型加 `response_content_type` 匹配字段——「抓某类内容」与 URL 解耦，留作 match spec 小口子。

## 5. 驱动式采集与共驾

### 5.1 三种驾驶模式（同一舞台）

| 模式 | 谁开车 | 适用 |
|---|---|---|
| 手动 | 人 | 侦察、登录前置、过验证码、判断性操作 |
| 共驾 | 人+agent | 人做入场 → agent 接体力活（翻页、遍历列表） |
| 无人值守 | acp 会话 | 流程化采集/回归：spawn → 步骤驱动 → 抓包随行 → 报告 |

CDP attach 不排斥人操作——「人的智慧在入口处，agent 的体力在中段」，共享浏览器使交接零成本。

### 5.2 驱动式 > 重放式

真浏览器走路径天然免疫 JS 渲染/登录态/签名时效/反爬指纹——流量是浏览器自己产的，抓包白拿记录。重放/签名续期/反爬对抗仍留仓外。

### 5.3 无 API 系统的通用「API 化」

浏览器导出动作 = 数据管道触发器：人本来就要点导出，抓包顺手复制一份给 agent——导出数据走浏览器会话，SSO/登录态/权限全套自带，零 API 对接成本。

- 具象注脚：Jira 搜索导出 .xml → 捕获 → agent 写周报；编排加 playwright 自动点导出即全流程自动化；
- 对只有「导出按钮」的老内部系统，这是唯一的数据出口。

## 6. record 录制副产品自动化

record 录制是 wire 层被动消费者——与 watch 并行、agent 无感知。**任何浏览器驱动行为自动附带 mock 数据集副产品**：

- 「手动点一遍录接口」这个 mock 建设最体力的环节被自动化：一句「把这五个页面走一遍」→ mock.db 基线齐活；
- 遍历型页面（列表/设置/表单流程）是甜点区；半成品也值钱（agent 录 80%，人补 20%）；
- 边界：覆盖=遍历路径；录得的是当时快照（时间戳/会话态是样本非活数据）；入场认证仍归人；
- 一次开车四份产出：mock 数据集 + 事件档案 + run 记录 + 分析报告——同一流量四路消费、互不干扰。

## 7. 使能机制提案（未实施）

衍生用例能跑通靠的底层机制，本讨论新增两条提案：

### 7.1 生命周期触发器

规则触发模型从「请求命中」扩为事件源多元（兑现 `mitmproxy_types.py`「trigger 加 source 类型」的预留缝）：

| 触发 | 语义 | 回合成本 |
|---|---|---|
| `request_match`（现状） | 请求命中 | 按量无界 |
| `lifecycle: start/end` | 抓包开始/结束 | 每轮 1-2 |
| `interval` | 轮内定时心跳派发 | 按时间有界 |

- 质变：**成本按量计费 → 按时间计费**；轮末回合上下文完整度最高（文件已全量）；
- 工程要点：end 事件须在 sink 拆台前派发并排空（queue drain + 超时上限）；规则加 `trigger_type` 判别字段；payload 泛化加 `kind`；
- 细化提案：**条件门**（`capture_end AND event_count>0`，空轮不花钱）、**轮级回合预算闸**、interval 下限（≥300s 防烧穿）、`closing_prompt` 规则字段（轮末指令文本，charter 零成本替代）、**spawn-at-end**（纯 end 场景轮末才建会话，不常驻）；
- 扩展事件源想象空间：`capture_idle`（沉寂检测，亦可反哺工具 UI 提示停抓）、阈值触发（错误率越线）、手动触发、test_run 生命周期（与编排系统在总线上会师）。

### 7.2 手动批注/标记（人→agent 异步信箱）

抓包中途用户可插两类时间轴条目，**不派发、零成本**，轮末由 agent 一并回应：

- **标记**（text 为空）：纯位置信号——复盘导航锚点 + agent 注意力分布（「用户觉得这 4 个时刻值得看」）+ 对话引用把手（「看标记 2 前后」）；
- **批注**（带文本）：预设疑问——「这个响应对吗」绑在时间锚或事件锚上，轮末报告逐一回应；
- 数据模型：`capture_note` 表（id/session_id/seq/text/linked_event_key/created_at），file sink 按 seq 交错写进 events.jsonl，manifest 单列清单；
- 价值：比「预设提示词字段」强在**写作时机在观察现场、带锚点消解指代**；无 agent 时人肉复盘同样受益；
- 变体：「立即问」（批注即时派发付费回合）v1 不做，留 opt-in；机制可复用到 test_run 时间轴。

### 7.3 轮级事实增值（工具侧确定性产出）

- **跨轮 manifest diff**：end 事件载荷带「与上轮的计数/新增 dedupe_key/md5 变化」——免费接口回归观察；
- **轮级 digest 预聚合**：各规则计数/状态分布/新见接口随 end 事件下发，agent 拿满配材料；
- **「本轮报告」视图**：`report.md` 由 agent 写，工具 UI 只展示（不写解读不越界）——抓包→工件→报告→界面闭环，无需打开 devin 会话。

## 8. 边界与红线

- **供给层止步**：衍生用例共享机制，但不加工具侧编排——重放、调度、多 agent 协调、结果校验环均为 non-goals；
- **无人值守真实副作用**：agent 驱动真浏览器的点击有现实后果（提交表单/下单）——run 级 boundaries 文本 + `session/set_mode` 降 `semi_auto` 是「能跑→敢放」的差层；
- **数据用途责任在用户**：站点数据抓来做什么、导出的企业数据流向哪里，工具只如实记录，判断归人；
- **抓不到的面**：WS/SSE、非 HTTP 通道、未遍历路径——记录≠全知。

## 9. 关联文档

- [AGENT_INTEGRATION_DISCUSSION](AGENT_INTEGRATION_DISCUSSION.md) —— 文件优先范式、file sink、CDP 共享浏览器、sink 封存策略（本稿的机制底座）
- [TEST_GROUP_DESIGN_DISCUSSION](TEST_GROUP_DESIGN_DISCUSSION.md) —— 测试组编排（衍生用例的另一宿主：编排步骤对测试/采集通用）
- [CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md) —— 事件源架构与合成触发器的前身构想
- `docs/plans/v0_1_7/capture/capture-agent-acp-round-session-changes.md` —— 轮次级会话语义（已实施 d912ed6）
- `explore/devin/FINDINGS.md` —— devin CLI/ACP 能力基线
