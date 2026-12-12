# MCP 空库 grounding 与响应透传语义开发方案

> 关联文档：[mcp-agent-guide-plan](mcp-agent-guide-plan.md)（引导体系，本方案为其下「空库无参考数据」场景的补强）
> 状态：已实施
> 范围：`module/mcp_server.py` / `appServer/static/docs/mcp/` / `tests/module/test_mcp_server.py` / `CHANGELOG.md`

## 1. 背景与范围

**问题**：agent 造数据前习惯先 `list_mock_apis` 拉现有记录当结构参考。空库时无参考，agent 不清楚两件事——

1. `response` 与线上 body 的关系（代码事实：`handle()` → `jsonify(entry['response'])` 原样透传，mock 层**无任何信封包装**）；
2. 目标应用响应契约（`{status_code, data, status_msg}` 这类信封形状）从哪获取——于是可能跑到打包 exe 目录逆向。

现有 5 篇文档讲透「怎么命中」，但没讲「response 写什么、契约去哪儿找」。

**本期做**：

- 文档面：`MATCH_MECHANISM.md` 补透传硬声明；`CRUD_GUIDE.md` 新增「空库起步：response 结构从哪来」一节（契约 grounding 顺序 + 端到端对照样例）；`INDEX.md` 联动。
- 提示词面：`MCP_SERVER_INSTRUCTIONS` +1 行透传/空库声明；`create_mock_api` / `create_response_variant` docstring 补透传语义。

**本期不做**：

- `list_mock_apis` 空结果 hint 注入（缓办项：引导嵌进 agent 必经路径的增强，视本期效果再定）；
- 种子示例数据 / 示例返回工具（污染用户库，不做）；
- mock 命中链路、DB、Qt、web-v3 零改动。

## 2. 决策汇总

| 决策点 | 结论 |
|---|---|
| 信封归属 | 明确写死两层分离：mock 层透传零包装；`status_code`/`status_msg` 类信封是**目标应用契约**，mock 文档不定义也不提供默认值 |
| 是否给"默认信封模板" | **不给**——写死默认信封会把 agent 的猜测正当化，造出不匹配目标应用的假契约数据；文档只给「找契约的顺序」 |
| 新节位置 | CRUD_GUIDE 追加 §10 而非插入重排——`MATCH_MECHANISM.md` 已引用 §9，重排会破坏既有交叉引用；高频入口靠 INDEX 工作流与 instructions 点名引导 |
| grounding 顺序中谁最可信 | `type='MITMPROXY'` 抓包记录——真实线上响应，比 USER/MCP 手造数据更接近目标契约；默认 list 白名单已含，无需特殊参数 |
| 契约未知时的兜底 | 向用户索要真实响应样例 → 拿不到按通用约定造**并向用户声明假设**；明确禁止去安装目录/exe 找答案 |
| 文档改动是否动代码 | instructions/docstring 是代码内字符串，同批提交；文档本体零代码 |

## 3. 文档契约（改动文案）

### 3.1 `MATCH_MECHANISM.md` §6「命中后返回什么」

节首插入一条（现有 bullets 之前）：

> - **透传语义**：命中后 `response` 字段原文即 HTTP 响应体（JSON）。mock 层**不追加任何信封**——不存在默认的 `{status_code, data, status_msg}` 包装；唯一例外是 request_key 未命中时的 `404 {"error":"No valid mock data"}`。信封形状属于目标应用的 API 契约，由你在 `response` 里自行书写。

### 3.2 `CRUD_GUIDE.md` 新增 §10「空库起步：response 结构从哪来」

透传复述 + 「记录形态 vs 响应契约」两层拆解 + grounding 顺序（同 path 记录 → MITMPROXY 抓包 → 空库常态 → 索要样例/声明假设 → 禁翻安装目录）+ 端到端对照样例（create 调用 → curl → wire body），样例内显式标注信封是演示契约写法、不写就没有。

### 3.3 `INDEX.md`

- 文档地图 CRUD_GUIDE 行描述改为含「空库契约 grounding」
- 快速工作流补一句：空库/无同型参考是正常状态，响应契约按 `CRUD_GUIDE` §10 顺序确定

## 4. 提示词面

| 面 | 改动 |
|---|---|
| `MCP_SERVER_INSTRUCTIONS` | +1 行：「`response` 原样透传为响应体，无信封包装；空库是正常状态，响应契约按 `get_mock_guide('CRUD_GUIDE')` §10 顺序确定」 |
| `create_mock_api` docstring | 「机制要点」段 +一句透传语义；`response` 参数 Annotated 描述尾加「原样透传为响应体」 |
| `create_response_variant` docstring | 同步 +一句透传语义（第二创建入口） |
| 其余工具 docstring | 不动（update_* 面向既有数据修改，与冷启动无关） |

## 5. 测试（`tests/module/test_mcp_server.py`）

文档本体无测试面（测试 fixture 用 ALPHA/BETA 假文档）。仅 `TestInstructions` 增量：

| 用例 | 断言 |
|---|---|
| `test_instructions_injected` | +断言 `'透传' in instructions` 与既有 `'CRUD_GUIDE' in instructions` |

## 6. 影响面矩阵

| 面 | 影响 | 级别 |
|---|---|---|
| `module/mcp_server.py` | instructions +1 行、两处 docstring +一句/一短语 | 极小，纯文案 |
| `appServer/static/docs/mcp/` | `MATCH_MECHANISM.md` +1 bullet、`CRUD_GUIDE.md` +1 节、`INDEX.md` 两处微调 | 低 |
| `tests/module/test_mcp_server.py` | +2 断言 | 极低 |
| mock 命中链路 / DB / Qt UI / Qt Bridge / 构建 | 零改动 | 无 |
| MCP 协议面 | 无工具增删、无签名变更（docstring 变化不改变 schema） | 无 |
| web-v3 仓 | 零改动 | 无 |

## 7. 实施顺序

1. `appServer/static/docs/mcp/` 三篇文档改动（MATCH_MECHANISM bullet → CRUD_GUIDE §10 → INDEX 联动）
2. `module/mcp_server.py`：instructions + docstring
3. 测试断言 + `CHANGELOG.md` Unreleased 条目
4. `docs/plans/README.md` mcp 表登记本篇
5. 门禁：`ruff check .` 归零 + `pytest` 全绿

## 8. 边界与失败模式

| 场景 | 行为 |
|---|---|
| agent 不读文档也不看 instructions | instructions 握手注入已覆盖；仍失败属提示词引导固有限度，空列表 hint 留作后续增强 |
| MITMPROXY 记录为空且用户给不出样例 | SOP 末位：按通用约定造 + 声明假设；文档不写死默认信封防止猜测正当化 |
| 文档声明与代码行为漂移 | 透传语义即 `jsonify(entry['response'])` 现状；文档描述的是既有行为不是新约定，无漂移引入 |
| agent 把 §10 样例信封当成 mock 层默认格式 | 样例内显式标注「信封是演示契约写法，不写就没有」；instructions 同步声明无包装 |

## 9. 预估规模

文档 ~+45 行、`mcp_server.py` ~+4 行、测试 ~+2 行；单 commit 可交付。

## 10. 实施记录

| 日期 | 步骤 | 结果 | 备注 |
|---|---|---|---|
| 2026-12-13 | MATCH_MECHANISM §6 透传 bullet + CRUD_GUIDE §10 空库 SOP 与端到端样例 + INDEX 联动 + instructions/docstring + 测试断言 + CHANGELOG | ruff 0 错误；pytest 352 passed, 1 skipped | —— |

## 11. 方案修正

| 日期 | 修正内容 | 原因 |
|---|---|---|
| — | — | — |
