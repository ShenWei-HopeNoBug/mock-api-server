# 抓包系统演进与 Agent 联动讨论报告

> 讨论日期：2026-11-29
> 参与者：项目作者 × Devin
> 性质：思维碰撞记录，非实施承诺；后续结论若立项实施，以 `plans/` 正式方案为准

## 1. 议题与现状快照

### 1.1 议题

围绕抓包系统的演进方向，讨论收敛为三个问题域：

1. **代理入口**：浏览器插件（ZeroOmega）之外，业界主流的流量接入手段是什么？
2. **Agent 联动**：抓包系统能否扩展"规则命中 → 通知外部 agent 执行操作"的能力？业界 app↔agent 数据交换的通行机制是什么？
3. **架构形态**：把录制逻辑从抓包器剥离、将抓包系统改造为通用事件源，方向是否成立？

### 1.2 现状快照

| 环节 | 实现 |
|---|---|
| 代理模式 | mitmproxy 默认 `regular` 正向代理（`Options(listen_host, listen_port)`，`module/asyncio_mitmproxy_server.py`） |
| 流量引入 | 用户手工：浏览器装 ZeroOmega 指代理 + 手工安装 mitmproxy CA 证书 |
| 录制 | `RequestRecorder` addon 在 daemon 子进程内，`include_path` 过滤，`response_cache_dict` 内存攒批、`done()` 一次性入库（`module/request_catch.py`） |
| Agent 面 | MCP `streamable_http` 服务（127.0.0.1:8765），mock 数据/变体 CRUD 工具集（`module/mcp_server.py`） |
| 依赖事实 | `mitmproxy==12.2.3` + `mitmproxy-rs==0.12.11` + `mitmproxy-windows==0.12.11`——Windows redirector 组件已在依赖树，`mode:local` 可用性待打包验证 |
| 既有资产 | live2d 桌宠（`qt_win/desktop_pet.py` 等）目前纯展示，未接事件总线 |

---

## 2. 议题一：本地抓包的主流代理手段

### 2.1 认知校准

ZeroOmega 不是代理方案本身，只是"替浏览器写 proxy config 的遥控器"——真正的方案是 `regular` 正向代理。觉得受限于插件，本质受限的是**显式代理**这个类别：客户端必须被说服把流量发过来。

### 2.2 业界手段分层（按客户端配合度）

#### 层 1：显式代理（客户端要被说服）

| 手段 | 谁在推流量 | 代表 | 局限 |
|---|---|---|---|
| 浏览器插件 | 插件按规则写浏览器 proxy | ZeroOmega（现状） | 只管一个浏览器；bypass 是 URL/域名粒度；隐身/其他 profile 各自为政；**解决不了 CA 证书这个真门槛** |
| 系统代理开关 | app 写 Windows 系统代理（注册表 + InternetSetOption 广播），退出还原 | Fiddler/Charles/Reqable 标准做法 | 全机器流量进代理，对 `include_path` 过滤质量要求高；崩溃残留需检测还原，还原责任大 |
| **发射器模式** | app 用 subprocess 拉起**已配好代理+已信任 CA 的干净 profile 浏览器** | HTTP Toolkit 招牌做法 | `chrome --proxy-server=127.0.0.1:8080 --user-data-dir=<临时>` + `--ignore-certificate-errors-spki-list=<CA 指纹>` 可连证书都不用装；同理可发一个配好 `HTTP_PROXY`/`NODE_EXTRA_CA_CERTS` 的终端抓脚本流量 |

#### 层 2：透明拦截（客户端零配置）

| 手段 | 说明 |
|---|---|
| **`mode:local`（local capture）** | mitmproxy 10.2+ 三平台支持，`--mode local:chrome.exe` 按**进程名/PID** 拦截本机流量，客户端完全无感——对"插件配置能力上限"最对症。Windows 上靠 WinDivert 特权 redirector（**需管理员权限**）；本项目 `mitmproxy-windows` 已在依赖树，但 PyInstaller 打包 redirector 可执行文件需验证 |
| `mode:wireguard` | mitmproxy 起虚拟 WG 接口，手机扫码导流——主打**外部设备/单 App** 抓包；桌面工具属远期选项 |
| `mode:transparent` / TUN | 官方明说 Windows 上 "very janky"，local 模式即其替代，淘汰 |

#### 层 3：反向代理（本质是"录制入口"而非"抓包手段"）

前端 baseURL 直接指 mock server，命中走 mock、未命中回源顺手录制——即 PRODUCT_DIRECTION 第二层已列的"边用边录"。多域名场景下 mitmproxy `mode:reverse` 只能指一个上游，放 Flask mock 层按 Host 分流反而可控。**比任何代理手段都少一步配置**。

#### 补位：SOCKS5 / upstream 链路，小众不展开。

### 2.3 正交结论：CA 证书才是真门槛

只要解 TLS，任何模式都绕不开 CA 信任，代理指向只是表面摩擦。**发射器模式是目前唯一能"连证书都免装"的路径**（SPKI pin 或 playwright `ignore_https_errors`）；其余方案都值得配"一键导出/一键安装 CA"的引导 UX。

### 2.4 对本项目的排序

1. **发射器模式**（近期）：干掉插件+证书两个摩擦点，改动量最小；
2. **`mode:local` 按进程抓**（中期）：覆盖 Electron/exe/小程序开发者工具等插件够不着的客户端，先验证打包；
3. **反向代理"边用边录"**：与路线图第二层合流，同一份资产两面；
4. 系统代理开关：面太宽、还原责任大，排最后；
5. WireGuard：只当"未来抓手机"再议。

---

## 3. 议题一续：发射器浏览器的生命周期与异常操作

### 3.1 设计支点

**托管浏览器是"客户端视图"，抓包服务是"会话"，两者生命周期必须解耦。** 浏览器关闭 ≠ 抓包停止，只是该客户端不再发流量（手机/其他客户端仍可抓）。解耦把"用户异常操作"从故障降级为状态迁移。

### 3.2 异常操作清单与对策

| 场景 | 检测 | 处理 |
|---|---|---|
| 正常关窗 | 进程句柄退出 | 状态迁 `CAPTURING(无浏览器)`，非模态三选：**重开 / 结束抓包 / 仅保持抓包** |
| 任务管理器强杀 / 浏览器 crash | 同上路径（进程消失） | 与关窗无差别——**检测只依赖进程存活，绝不在浏览器内埋 hook** |
| App 崩溃，浏览器成孤儿 | 孤儿指着死代理 | 根治：Windows **Job Object** `KILL_ON_JOB_CLOSE`（父死子陪葬）；兜底：启动时扫 cmdline 含托管 profile 路径的残留进程 |
| 用户拿它干别的/登个人账号 | — | profile 独立不污染日常浏览器（隔离是卖点）；无关流量 `include_path` 兜底；**profile 默认持久保留**（录业务系统要登录态），配"重置"按钮 |
| 双击桌面 Chrome "再开一个" | — | 开的是默认 profile 不走代理→表现为"抓不到"；入口收敛在 GUI 按钮 + 托管浏览器首页设为说明页；CDP 驱动时 "controlled by automated software" infobar 是天然指示器 |
| Chrome 后台驻留（关窗进程不死） | 进程存活≠有窗口 | 全新 profile 无后台扩展，概率低；真在意补窗口数检测 |
| 睡眠/关机 | — | 归入现有退出清理路径 + Job Object |

### 3.3 实现选型

- **顺手牌**：playwright-core `launch_persistent_context`——`proxy`/`ignore_https_errors`/`channel="msedge"`（复用系统 Edge 不下载浏览器），白得 `browser.on('disconnected')` 事件与进程句柄；不愿引依赖则 `subprocess.Popen` + QTimer 轮询 + Job Object，几十行；
- **路径探测**：Windows 10+ 必有 Edge（同套 Chromium 参数），探测顺序 Edge→Chrome；不建议捆绑 Chromium（+150MB 不值）。

### 3.4 状态机

```
CAPTURING(浏览器在线) ──browser_exit──> CAPTURING(浏览器已关)
        ↑______________ reopen ______________│
CAPTURING(浏览器已关) ──stop──> STOPPING ──> READY
```

浏览器只是抓包会话里一个可拆卸的客户端，可关可重开，数据面无感。

---

## 4. 议题二：业界 app↔agent 数据交换机制（以 B 站"养鱼潮"为样本）

### 4.1 样本架构：DeepSeek Harness（DSH）+ 插件生态

B 站"养鱼"（live2d 娘化形象自动刷 B 站、发评论、主动给主人发 QQ）不是官方产品，是 **DSH agent 运行时 + 第三方插件**的组合，四层结构：

```
④ 人格层  人设/口头禅/语风样本——本地文件，"成长"=文件积累，模型权重没变
③ 通道层  B站/QQ/贴吧插件——嘴和耳朵，只管"抓得到、发得出"，判断说话全靠模型
② 模型层  DeepSeek API，按 token 计费
① 框架层  DSH：agent loop + 工具注册 + 沙箱 + 定时任务（"生物钟"）
```

### 4.2 agent → app（agent 操作其他应用的梯子）

| 手段 | 实例 | 特点 |
|---|---|---|
| 官方接口 | 官方 REST/MCP/CLI/webhook | 存在永远首选；本仓暴露 MCP 即在当"好应用" |
| **私有 HTTP API 回放** | B 站 `SESSDATA` cookie + wbi 签名 | 主流形态。隐藏难点：签名算法要逆向重现；风控对抗——养鱼教程都叮嘱用小号，封号是真实成本 |
| 协议级重实现/客户端注入 | NapCat/Lagrange 之于 QQ | 比 HTTP 回放更深：注入官方 NTQQ 客户端运行时 / 重实现整套 NTQQ 协议 |
| UI 自动化 | playwright/CDP、browser-use | 免逆向但脆，改版即挂 |
| RPA/无障碍 | UI Automation、UiPath 家族 | 桌面应用无 API 时的成熟产业 |
| computer-use | 截图+键鼠 | 最贵最不稳，兜底 |
| 二进制 hook | Frida/Xposed | 灰色深水区 |

**业界共识：能用 API 就不点像素。** 养鱼"看视频"实际读 CC 字幕文本，弹幕/评论/私信全是 cookie+私有接口直调；"伪操作"效果上是真操作，"伪"的只是通道非官方——真实代价是脆+账号风险+ToS 灰度。

### 4.3 app → agent（agent 获取应用动态的三档形态）

| 档 | 机制 | 前提 | 样本 |
|---|---|---|---|
| 哨兵轮询 | 便宜 watcher 定时拉 API，游标 diff，达标才叫醒大脑 | 平台无推送通道（消费级平台常态） | 养鱼的 B 站侧：`fish.py` 每 30~90s 轮询新 @/评论/私信 |
| webhook/事件订阅 | 平台把事件 POST 到 agent 常驻 endpoint | 平台开放订阅（GitHub/Slack/飞书） + agent 侧有 gateway | OpenClaw gateway 存在的原因 |
| **长连接流** | 适配器持 WS/长连接，事件流式进来 | 既非轮询也无需公网 endpoint | 养鱼的 QQ 侧：NapCat OneBot WS 实时推送——同一条鱼两个方向两种机制 |

**核心结论：agent 侧只有"拉"一个动作**；"推"的实现要么靠平台喂到嘴边（webhook/WS），要么靠便宜组件替它去拉（哨兵）。LLM 本体永远被动，**主动性的全部秘密在唤醒调度**——看和想拆开：便宜的轮询器决定何时醒，贵的模型决定怎么做。

### 4.4 值得抄的安全闸

"B站鱼塘"插件：评论/私信/楼中楼默认全关、@ 只许指向主人 UID、每日额度上限、额度可选代码级硬拦 vs 软提醒。**人格文件管"想不想"，硬代码管"能不能"**——与本项目 `command_template` 白名单思路一致。

### 4.5 对本项目的映射

- 边界纪律"LLM 不进本仓库"= 养鱼架构"插件只管抓得到发得出"——mock server 应做**通道层插件 + 哨兵**：暴露事件与控制面，判断交给外部 harness；
- 本项目是特例：**事件源是自己**——B 站不推所以哨兵只能轮询，本项目可以真推（webhook/CLI spawn/outbox），这是养鱼开发者拿不到的奢侈品；
- 三个方向定位：agent→本项目（拉取/操作）= MCP 工具面 + `list_capture_events`；本项目→agent（推）= webhook/CLI/outbox；agent 操作本项目 = 有 MCP 故**永远不需要逆向**。

---

## 5. 议题三：MCP 契约文档化与防漂移机制

### 5.1 问题与先例

现象：agent 不理解内部匹配机制时会去翻打包目录的 site-packages 逆向猜测。本质不是"agent 爱逆向"，是**契约交付不足时 agent 自己补全信息源**。

Figma 官方 MCP 的成熟先例：`skill://index.json` + `skill://figma/<name>/SKILL.md` 资源 + `get_figma_skill` 工具，工具描述写死"调用前先读 skill"——**progressive disclosure**：工具描述给契约骨架，深层机制按需自取。且 MCP spec 2026-07-28 已把 **Skills over MCP 扶正为官方扩展**，该路线有官方名分。

### 5.2 建议形态（三通道 + 三指路钩子）

- 主通道：`get_server_doc(topic)` **工具**（所有 client 支持最好、不依赖端口）与/或 MCP resource（`mockapi://docs/...`）；static 目录挂同一份 md 当赠品（人能浏览、webview 复用），别当唯一入口；
- 指路钩子：`instructions`（握手/发现阶段返回 10 行定向）→ 工具 docstring 埋"行为不符预期先 `get_server_doc('matching')`" → `get_server_doc('index')` 主题清单；
- 格式按 Agent Skills 规范（`SKILL.md` + frontmatter `name`/`description`），未来可零改造分发为真 skill。

### 5.3 纪律：写"契约"不写"实现"

文档化内容会变成 agent 依赖的**事实 API**，只写行为语义：

| 该写（契约面） | 别写（实现面） |
|---|---|
| 匹配语义（route+method+sorted params+content_type 的 md5 精确匹配）；类型优先级 `TEST_GROUP > USER > MCP > MITMPROXY` 遮蔽规则 | `create_api_map` 等函数名、文件布局、DB 表结构 |
| 变体轮播（`Mock-Server-Device-Id` 语义、pin/sequence、空闲重置） | 轮播内部实现、进程模型 |
| **生效时机**（改数据需重启、切组零重启）——防逆向头号内容；"要热生效用 enable_test_group，不要直接动 mock.db"是护栏 | |
| `include_path` 过滤语义、静态资源本地化、常见 miss FAQ | |

诚实提醒：① 文档漂移是唯一真实成本——md 就近同仓维护，"改机制必改 doc"；② 逆向不会归零只会减少，目标是让查文档成为阻力最小路径。

### 5.4 业界防漂移/辅助理解机制全景（按层）

#### 协议原生（含 2026-07-28 新版）

| 机制 | 用途 |
|---|---|
| Tool annotations | `readOnlyHint`/`destructiveHint`/`idempotentHint`/`openWorldHint`——纯元数据零成本，client 可据以收紧自动批准 |
| `server/discover` | 2026-07-28 起强制：握手已改无状态，server 宣告版本/能力/身份——适配"Qt 侧配套发布多版本"的场景 |
| outputSchema + structuredContent | 返回结构声明 schema，client 可校验、agent 解析稳 |
| elicitation → **MRTR** | "别猜，问"：调用中缺信息返回 `resultType:"input_required"`，client 带答案重试——如 delete 前反问级联影响。**注意 API 形态已重构**，升 SDK 需对版本 |
| Prompts | 服务端预置流程模板（如"排查 mock miss"），最被低估的原语 |
| **Tasks 扩展** | `io.modelcontextprotocol/tasks`：长时任务 handle + `tasks/get` 轮询 + `tasks/update` 中途输入——与 test_run 的 begin/finish 设计同构，规范已趟路 |
| 跨调用状态句柄 | SEP-2567：server 铸句柄当普通参数传——`run_id`/`device_id` 设计恰是规范推荐形态 |
| `listChanged` | 运行时增删工具集 + 通知——场景化工具面裁剪 |

#### 返回形态层（不用协议特性、ROI 最高）

- **自我纠正错误**：错误返回带下一步指引——`{"error":"api_id not found","hint":"call list_mock_apis"}`；`_mcp_result` 适配器是挂 `hint` 的天然位置；
- **生效状态随返回走**：变更类工具返回 `"effective":"requires_restart"`，把最大逆向诱因消灭在返回值里；
- **破坏性操作 dry-run/confirm**：先 preview 看级联，或 `confirm=true`；
- **状态显式化**：列表项带 `enabled`/`type`/`in_active_group`——防漂移首选"状态可观察"而非"文档写清楚"。

#### 工具面设计层（业界共识已收敛）

- **渐进披露**：工具 >30~50 个 agent 选错率显著上升；三层元工具 `search_tools → get_tool_details → 执行`；最新动向是该层已移入 client 侧最佳实践，server 侧对应 `listChanged` + 点分命名空间（`test_group.enable`）；
- **原子工具**为主（每工具一事、扁 schema、深嵌套 `oneOf` 是坏味道）；begin/finish 的 workflow 级协议属有意为之，执行契约写进描述即可；
- **一致性纪律**：同名词/枚举/创建后不可变字段——"让非法状态不可表达"本身就是防漂移；
- 内部工具（`/ping`）走 route 不走 tool（已做对）。

#### 观测反馈层（meta 机制）

- 工具调用日志 + transcript 复盘——真实漂移源都在日志里；
- `agent_note` 自报通道（test_run_step 已有此设计）——让 agent 写回"我遇到什么"；
- `llms.txt`/`llms-full.txt` 约定作伴生品，fetch 型 agent 自取。

### 5.5 本项目按 ROI 排序

1. 返回体带 `hint`/`effective`（`_mcp_result` 加映射，几十行）；
2. Tool annotations（纯元数据）；
3. `get_server_doc` + instructions（<百行）；
4. 测试组工具按 `test_group.*` 命名空间 + 参照 Tasks 语义设计 run handle；
5. 升 SDK 对 MRTR/Tasks 版本，delete 类考虑 `input_required` 确认；
6. `server/discover` 版本宣告 + deprecation 标描述不删除。

一句话：**防漂移的本质是把"agent 必须自己猜的东西"降到零**——协议给语义、返回给状态、文档给机理、观测给反馈环。

---

## 6. 议题四：HTTP 触发器——"合成 webhook"

### 6.1 思路与先例

思路：逆向认知"特定 HTTP 请求必伴随站点数据更新"→ 抓包服务命中该请求即通知 agent。本质是**为没有 webhook 能力的网站人工合成 webhook 语义**。

先例：Playwright `wait_for_response`（网络事件当状态判据）、Whistle 脚本/Charles breakpoint（命中规则执行逻辑）、爬虫圈监控目标 XHR——**本项目的特殊位置是观察点本身就是自有资产**，边际成本近零。

### 6.2 与市面触发源方案对比

| 触发源 | 延迟 | 覆盖面 | 前提 | 本项目方案的位置 |
|---|---|---|---|---|
| 平台 webhook | 低 | 仅平台支持的 | 官方提供 | 不适用 |
| 哨兵轮询 | 高（间隔级） | 任何有 API 的 | 登录态 token | 互补：事件驱动 vs 兜底 |
| cron | 最高 | — | 无 | — |
| DOM/页面变化监控 | 中 | 网页 | UI 改版即碎 | 本方案更精确：网络事件是"因"，DOM 是"果" |
| 浏览器扩展 webRequest | 低 | 单浏览器 | 装扩展 | **本方案更强**：webRequest 读不到响应体，mitmproxy 全看得到 |
| **HTTP 请求触发** | **近零** | **任何走代理的客户端**（网页+手机 App+小程序） | 抓包会话开着+逆向出信号 | —— |

独有优势：① 看得到响应体——触发条件可断言响应字段（"`order.status==paid`"）；② 事件自带 payload——比只说"变了，自己来拉"的平台 webhook 信息量还富；③ 蹭真实登录态——用户浏览器会话发流量，没有哨兵最烦的凭证保鲜问题。

### 6.3 边界与失效语义（诚实清单）

1. **关联脆弱性是头号风险**："X 请求必伴随 Y 更新"是经验因果非平台承诺，站点改版即静默失效。缓解：① 钩子挂 `response()` 不挂 `request()`（发出≠成功）；② 条件含响应字段断言，断了表现为"不触发"而非"误触发"——**fail-silent 优于 fail-wrong**；③ 可选心跳校验；
2. **会话边界**：仅抓包会话内生效，不是 7×24 监控——要常驻需抓包低开销监控模式，属另一产品形态；
3. **别做同步阻塞**：拦请求等 agent 决策（Charles breakpoint 式）会把 agent 延迟塞进浏览体验，异步通知是正确形态。

### 6.4 事件链路设计（用户提出，讨论确认通用）

`http 触发 → 事件枚举 + 描述提示词 + 抓包数据 → agent`——即标准**「触发 → 语义封装 → 投递」三层架构**：

| 业界形态 | 对应 |
|---|---|
| IFTTT/Zapier/n8n trigger→action | 链路骨架 |
| Prometheus alerting rules | 最像：condition + labels（=事件枚举）+ annotations（=描述提示词），区别是写给人看 vs 写给 agent 看 |
| webhook envelope | 事件枚举+payload 形态 |
| **MCP tool call** | **最漂亮同构：tool_name=事件枚举、description=提示词、parameters=抓包数据**——agent 语义词元就是这个形状，通用性有结构性保证 |

工程细节：语义与机制分层；事件枚举用注册表/namespace 约束防漂移；payload 截断+digest+全文引用（按 id 回捞）；条件表达力含响应断言；cooldown+dedupe；sink 不可达时 outbox 兜底；schema 带 version + 加载校验 fail-visible。

**边界纪律**：配置表的"描述提示词"只写"发生了什么+建议动作"，决策留给 agent——配置表是数据面不是智能面，防 prompt 汤。

### 6.5 schema 草案

```jsonc
{
  "version": 1,
  "rules": [{
    "id": "rule_xxx", "name": "订单支付成功", "enabled": true,
    "trigger": {
      "source": "capture",                 // 预留: timer / file / test_run
      "method": ["POST"], "url_pattern": "api/order/pay",
      "response_status": 200,
      "response_json_assert": {"data.status": "PAID"}
    },
    "event": {
      "type": "order.paid",
      "description": "支付完成，订单数据已更新。建议：刷新本地 mock 或通知测试 agent 复验"
    },
    "dispatch": { "sinks": ["webhook_main", "outbox"], "cooldown_seconds": 60 },
    "payload": { "include_request": true, "max_bytes": 8192 }
  }]
}
```

`trigger.source` 留扩展位——非 HTTP 触发源（定时器/文件/test_run 状态）可复用同一事件包与投递层。另可加 `create_capture_rule`/`list_capture_rules` MCP 工具，**让 agent 自助注册钩子**。

---

## 7. 议题五：架构重构——事件溯源式传感器

### 7.1 方向判定与先例

把录制逻辑剥离、抓包器改为"观测到 flow 就发标准事件"、录制/通知/统计皆为事件消费者——即 **event-sourced sensor** 模式，方向成立：

- **Zeek**（网络安全监控事实标准）：流量→类型化事件→脚本订阅；
- **mitmproxy 自身**：DumpMaster + addon 订阅 request/response 钩子——在应用层复刻 addon 模型，有官方背书；
- eBPF 观测（Cilium Hubble flow event）、CDC 管道，同形态。

### 7.2 对现货收益（非"为通用而通用"）

1. **治 `done()` 崩溃全丢**：recorder 消费者改 micro-batch 增量入库，损失从"全部"变"最后一批"——**最硬立项理由**；
2. **解锁"只触发不录制" watch 模式**：触发与录制解耦，关 recorder 留规则消费者即轻量监控态；
3. **UI 实时预览成赠品**：事件到主进程，webview 实时滚动列表只是渲染问题；
4. **可测试性**：消费者单测喂构造 flow dict，不再绑 mitmproxy 运行时；
5. `include_path` 从"抓包器职责"归位为"录制消费者订阅条件"。

### 7.3 风险刹车：两个消费者不需要事件总线

别引 pub/sub 框架——类型化事件+顺序派发 30 行够，抽象对、基建别贪。真正要设计的三个决策点：

1. **进程边界与载荷**：全部 flow 过 in-proc 派发可行（钩子本就逐个看 flow），**跨进程只放行命中事件**；守红线"子进程不做网络 I/O"，投递全在主进程；
2. **payload 仓库**：recorder 存全量，派发事件只带摘要+记录 id 回捞；录制关闭时事件自带截断摘要；
3. **失败隔离与顺序**：消费者异常 try/except 隔离不拖死事件源；`done()` 归位为消费者 flush 钩子；micro-batch 节奏注意，别逐条 sync。

### 7.4 拓扑与三步走

```
mitmproxy 子进程（传感层）
  FlowAddon ──emit──> 轻量 dispatch
    ├─ RecorderConsumer       include_path 订阅条件 → micro-batch 增量入库
    ├─ StaticRecorderConsumer static_include_path → 同上
    └─ RuleMatchConsumer      capture_rules.json → 命中事件 → mp.Queue
Qt 主进程（投递层）
  queue reader → sinks：webhook / CLI spawn / outbox / MCP 事件表 / toast / UI 预览
```

1. 抽消费者缝（纯重构，行为零变化）；2. 录制改 micro-batch 增量入库（治崩溃丢数据）；3. 规则消费者 + 主进程投递层。

### 7.5 "通知 agent"的落地评估

- **机制层好加**：缝+Queue 现成（`get_log_queue` 已是同套 IPC 先例），`capture_rules.json` 走 `ConfigFileManager`；
- **真正工作量**：规则引擎（条件类型+cooldown+dedupe）、投递 sinks、规则编辑 GUI（可后补，v1 用 JSON 或 MCP 工具顶）；
- **诚实排序**：通知功能不严格依赖重构（可先 bolt-on 贴在 `response()` 钩子里），重构买的是干净长期位置；**最省的第一版"通知"是 MCP 拉模型——`list_capture_events` 一个工具即闭环**。

---

## 8. 收敛结论

### 8.1 三支柱框架

抓包系统优化方向收束为 **进 → 转 → 出** 三支柱 + 一条暗线：

| 支柱 | 内容 |
|---|---|
| **① 入口扩展**（流量怎么进来） | 发射器浏览器（近期）→ `mode:local` 按进程抓（中期）→ 反向代理"边用边录"（与路线图第二层合流）；横切面：CA 证书 UX 是真门槛 |
| **② 内核事件化**（flow 怎么变事件） | 消费者缝 + 类型化 FlowEvent + 顺序派发；治 done() 崩溃丢数据、解锁 watch 模式/实时预览/可测试 |
| **③ 语义与投递层**（事件怎么到 agent） | 合成 webhook：条件→事件包（枚举+描述提示词+payload 摘要）→ sinks；配套 `capture_event` 表 + `list_capture_events`（拉）+ 规则 MCP 工具（agent 自助） |

拆出③的原因：②是内部架构，③是对外契约——②做完只保证"事件能发"，③才决定 agent"收到什么、懂不懂"（MCP 文档化、自我纠正错误、annotations 等防漂移机制全归③）。

**暗线：边界纪律不变**——工具做数据与控制面，LLM 不进本仓库；事件源是传感层，规则引擎是哨兵，语义封装是通用语，MCP 是出口，判断永远在外部 agent。

### 8.2 建议落地序（每步独立可交付）

1. 抽消费者缝（纯重构，行为零变化）；
2. 录制改 micro-batch 增量入库（治崩溃丢数据）；
3. 发射器浏览器 + CA 一键引导（干掉插件摩擦）；
4. `capture_event` 持久化 + `list_capture_events`（agent 拉模型，最便宜闭环）；
5. 规则引擎 + 投递 sinks（推模型 + 事件包语义层）；
6. `mode:local` 打包验证 / 反向代理"边用边录"（并进第二层迭代立项）。

一句话：**让流量更好进来（入口），让 flow 变成事件（内核），让事件变成 agent 听得懂的通知（出口）。**

### 8.3 遗留问题清单

| 项 | 说明 |
|---|---|
| `mode:local` 打包 | PyInstaller 集成 WinDivert redirector 可执行文件待验证（提权+签名） |
| `--ignore-certificate-errors-spki-list` | 新版 Chrome 兼容性需实测；备选 playwright `ignore_https_errors` |
| 规则引擎条件 DSL | 响应 JSON 字段断言的表达式语法待定（JSONPath/点路径/限定子集） |
| 投递失败语义 | sink 重试/丢弃/outbox 降级的策略矩阵未细化 |
| watch 常驻模式 | 低开销常驻抓包的产品形态未展开（与"会话内触发器"边界） |
| 同步 hook | 拦请求等 agent 决策（breakpoint 式）列为远期选项，未评估 |

## 续：2026-11-29 —— 定位边界判定与两处澄清

### 定位试金石

针对"这批方向是否在定位内"的问题，逐项对照 PRODUCT_DIRECTION §4 定位锚（"mock 驱动的可复现测试工作台"）判定：

- ✅ **定位内**：发射器浏览器 / `mode:local` / CA UX（录制入口咽喉）、反向代理"边用边录"（路线图第二层）、录制事件化+增量入库（治短板#6）、`capture_event`+`list_capture_events`（数据面扩展+时序回放原材料）、规则→**mock 域动词**（重录/自保鲜/入测试组）、MCP 文档化与防漂移；
- ⚠️ **有条件通过**：规则→**通用通知 sinks**——若泛化为"通知 agent 干任何事"即在 mock 工具里长出 n8n-lite。收窄方式：v1 规则动作限定 mock 域动词 + 仅一个通用 sink，通用自动化停留在能力层、不进产品叙事层；
- **可复用判据**："该功能离开『录制真实数据→结构化→可复现回放/测试』主链路还成立吗？"——成立即第二产品，不成立即为主链路供血。

### 澄清一：桌宠单向出声原则

桌宠气泡通知定位为**单向通知面**（事件总线的 toast sink），不提供用户输入对话；后续调剂功能限预设台词库/随机动作等确定性内容。**边界准则：桌宠可以开口，但话的来源必须是确定性内容或外部 agent（经 MCP/webhook 推送），不得由本仓模型生成**——"agent 的声音、桌宠的嘴"，人感来自外部脑子而非仓内 LLM。

### 澄清二：sinks 锚定测试编排，按 run 生命周期分流推拉

通知 sinks 的真实服务对象是 TEST_GROUP 的 playwright 编排管线，叙事锚点为"**测试编排的触发面**"而非通用自动化平台。由此导出生命周期分流：

| 时机 | 场景 | 通道 |
|---|---|---|
| run 前（冷启动） | 目标流量出现 → 叫醒 agent 开跑 | **推**（webhook/CLI spawn）——agent 未连接，只能戳醒 |
| run 中（会话内） | 第 N 步执行时捕获断言响应 | **拉**——`capture_event` 轮询或会话内 MCP notification，无需推送基建 |

推解决"开跑"，拉解决"跑中感知"；v1 推送面可收窄至"一个冷启动 webhook"。事件包预留 `run_id`/`step_seq` 关联位，命中事件可直接挂入 `test_run_step`，接上"传感器→测试编排"闭环。

## 续：2026-12-29 —— 落地状态快照

> 性质：实施进度对账，非新议题；权威状态以 `plans/README.md` 状态列与各 plan 文档为准，本节不随每次提交即时刷新。

### §8.2 落地序对账

| 落地序 | 状态 | 依据 |
|---|---|---|
| 1. 抽消费者缝 | ✅ 已实施 | v0_1_6 `capture-consumer-seam-plan`：`FlowDispatcher` 顺序派发 + `CaptureConsumer` 协议 + 单消费者异常隔离，`done()` 归位为 `flush_all()` |
| 2. 录制改 micro-batch | ✅ 已实施 | v0_1_6 `capture-micro-batch-plan`：`incremental_save`/`flush_batch_size` + pending/key_index/dead_keys 三层去重 + `capture_session_id` 溯源列；开关关 = 旧语义向后兼容 |
| 3. 发射器浏览器 + CA 引导 | ✅ 主路径已实施 | v0_1_6 `capture-managed-browser-plan`：Chrome/Edge 探测（auto/chrome/edge 档）+ SPKI pin 免装 CA（缺失回落整旗豁免）+ Job Object 父死陪葬 + 孤儿清扫 + 退出可重开 + profile 持久/重置；系统级 CA 一键安装 UX 未做（SPKI pin 绕道解了证书门槛） |
| 4. `capture_event` + `list_capture_events` | ❌ 未实施 | 事件仍内存 deque 环形缓冲 + 日志行，无表无 MCP 拉取——「叫醒有、抓手无」 |
| 5. 规则引擎 + 投递 sinks | ✅ 主干已实施 | v0_1_7 系列：method/url_pattern/response_status 谓词 + cooldown/dedupe/suppressed_count + `mask_sensitive` 脱敏 + `capture.db` 五表（词表/规则/rule_sink/sink/类型子表）+ `devin_cli` sink（session_locked 驻留、解锁聚合 digest、`agent_dispatch` 总闸默认关）+ webview 三实体 CRUD；webhook/outbox/toast sink 未起步 |
| 6. `mode:local` / 反向代理 | ❌ 未实施 | 仍 regular 正向代理；redirector 打包验证未做 |

### 对讨论正文的增量修正

- **§1.2 现状快照已过账**：录制不再是「`response_cache_dict` 攒批、`done()` 一次性入库」；规则集不在 `capture_rules.json` 而是走了 capture.db 路线（五表范式化 + FK 引用完整性），装配期快照经 share_dict 下传子进程；`include_path` 已归位为录制消费者订阅条件。
- **§4.5/§5 的 MCP 文档化方向已先行实施**：`get_mock_guide`（topic/url/file_path 三通道）+ instructions 握手注入 + docstring 机制摘要 + `_mcp_result` 补 `requires_restart` + `docs/mcp` 文档集（v0_1_6 `mcp-agent-guide-plan` 系列）；§5.5 后段（annotations、错误 `hint`、MRTR/Tasks、`server/discover`）未起步。
- **§6.5 schema 草案与实际定形差异**：规则主键定为 `code`（CODE_PATTERN 手填语义，非 `id`）；`response_json_assert` 未实现（谓词仍 method/url_pattern/response_status 三项）；`trigger.source` 仅 `capture`；事件载荷定形为 `CaptureEventPayload`（`dedupe_key`/`suppressed_count`/`resp_md5`/`resp_size`/截断 excerpt）。
- **澄清二的推拉分流**：「推」= `devin_cli` 单执行体落地；「拉」（`capture_event` 持久化）未建，`run_id`/`step_seq` 关联位未加，test_run 联动未起步。
- **澄清一的桌宠 toast**：单向出声原则仍无实现承接，桌宠未接事件管线（纯展示）。
- **gap 台账时效**：[CAPTURE_WATCH_AGENT_DISPATCH_GAP_REVIEW](../reports/CAPTURE_WATCH_AGENT_DISPATCH_GAP_REVIEW.md)（2026-12-13）中 A1–A3/B1/E1/E2 已随 `capture-config-db-plan` 等落地；剩余有效缺口为 B2 成本闸（`min_interval`/`daily_cap`）、C 批（事件持久化/MCP 拉取/明细 UI）、D 批（断言 DSL、会话发现引导、sink 生态、`run_id`/`step_seq` 关联位）。

## 9. 关联文档

- [PRODUCT_DIRECTION_DISCUSSION](PRODUCT_DIRECTION_DISCUSSION.md) —— 上位讨论（定位、竞品、迭代方向；本文档第 2/8 节与其"第二层/第三层"衔接）
- [TEST_GROUP_DESIGN_DISCUSSION](TEST_GROUP_DESIGN_DISCUSSION.md) —— 测试组方案（begin/finish 布防闭环、Tasks 同构的 run handle、哨兵联动点）
- [CAPTURE_WATCH_AGENT_DISPATCH_GAP_REVIEW](../reports/CAPTURE_WATCH_AGENT_DISPATCH_GAP_REVIEW.md) —— watch×投递差距台账（2026-12-13，部分缺口已由 capture.db 外置落地，见上文续节）
