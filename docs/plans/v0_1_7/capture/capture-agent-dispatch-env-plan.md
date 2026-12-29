# agent_dispatch 环境域统一方案（devin_path 全局化）

> 来源讨论：2026-12-29 会话（sink 数据结构评审 → devin_path 属环境属性错位到 sink；acp 探索结论两执行体共用同一 devin.exe 二进制 → 环境层应单点）
> 前置方案：[capture-agent-sink-plan](capture-agent-sink-plan.md)（devin_cli sink 已落地）、[capture-agent-acp-explore-plan](capture-agent-acp-explore-plan.md)（AC spike 已完成，本文为其环境层配套）
> 性质：**破坏性改造（未发布窗口）**——`mitmproxy_config.json` 的 `agent_dispatch` 由 bool 提升为对象域，`agent_sink_devin_cli.devin_path` 删列；零迁移/零兼容码（存量实例仅本机，直改）
> 桥契约红线：`captureConfig` sink 契约去 `devin_path` 键，Qt 仓与 web-v3 仓**同批发布**

## 1. 背景与目标

`devin.exe` 是机器级环境属性：`devin -r`（`devin_cli` sink）与 `devin acp`（`devin_acp` sink）是同一二进制的两个子命令。现状 `devin_path` 平铺在 per-sink 字段——N 个 sink 填 N 份，UI 观感像必填，改路径要改 N 处：环境属性错位到 sink 上。

本方案把环境层收敛成单点，为 `devin_acp` 立项铺平：

- `mitmproxy_config.json` 的 `agent_dispatch`：`bool` → `{"enabled": bool, "devin_path": str}`
- `agent_sink_devin_cli.devin_path` 删列；解析优先级收敛为 `全局配置 → PATH → Windsurf 捆绑位`
- 装配时一次解析注入各 sink；探测失败 = devin 系 sink 全体跳过（单条 warn）
- 对象域预留扩展位：`default_model`/`permission_mode`/成本闸 `daily_cap` 等日后同域塞

非目标：`devin_acp` sink 本体（单独 plan）；配置弹窗 `devin_path` 输入框（UI 批）；webhook/toast 等其他 sink 类型。

## 2. 目标形态

```json
// server/config/mitmproxy_config.json
"agent_dispatch": {
  "enabled": false,
  "devin_path": ""        // 空 = 自动探测（PATH → Windsurf 捆绑位）
}
```

- `enabled`：投递总闸（原 bool 语义不变；付费副作用安全向默认关）
- `devin_path`：全局 devin.exe 覆盖路径，空 = 自动探测
- sink 字段只剩投递语义：`session_id`/`workdir`/`retry_seconds`/`queue_cap`

## 3. 读取语义

- `is_agent_dispatch_enabled(work_dir)`：读 `agent_dispatch` dict → `get('enabled') is True`；非 dict → warn + `False`；缺失 → `False`
- `get_agent_dispatch_env(work_dir) -> Dict`：读 dict → `{'devin_path': str}`；值非 str → warn + `''`
- **无 bool 兼容**：非 dict 一律回落 warn，不识别旧形态
- 弹窗写保：**读改写整对象**（`obj['enabled'] = checked`，其余键原样保留）——env 键扩增弹窗代码不抖

## 4. 改动清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `config/work_file.py:108` | 默认 `"agent_dispatch": False` → `{"enabled": False, "devin_path": ""}` |
| 2 | `lib/capture/rules.py` | `is_agent_dispatch_enabled` 读 dict.enabled；新增 `get_agent_dispatch_env(work_dir)`；`_read_mitmproxy_switch` 通用化为 `_read_mitmproxy(key)`（bool 开关与 dict 域分流，`capture_record`/`capture_watch` 仍走 bool 分支） |
| 3 | `qt_win/mitmproxy_config_dialog.py` | 读：`(cfg or {}).get('enabled') is True` 回填 checkbox；写：读改写整对象保 `devin_path`。**UI 输入框本期不加** |
| 4 | `schema/capture/v1.sql:65` | `agent_sink_devin_cli` 删 `devin_path` 列（就地改 v1，code rename 同窗口先例） |
| 5 | `lib/db/capture_db.py` | `validate_agent_sink` 删 devin_path 校验（131-133）；SELECT 列清单 ×3（475/515/541）、row→dict（557）、INSERT（584-591）同步删 |
| 6 | `app_types/agent_dispatch_types.py` | `DevinCliSinkConfig` 删 `devin_path` 键 |
| 7 | `lib/agent_dispatch/devin_cli.py` | `resolve_devin_path`/`_devin_candidates` **移至 `config.py`**（装配域）；`DevinCliSink.__init__(..., devin_path: str)` 收已解析路径；删 `available` 属性——探测失败装配层不建 sink，devin 系该字段退役（`AgentDispatcher` 的 `sink.available` 检查保留给将来异类执行体） |
| 8 | `lib/agent_dispatch/config.py` | `create_agent_dispatcher(rules, sinks, enabled, devin_path='')`：入口 `resolve_devin_path` 一次，失败 warn 一次 + devin-* 类 sink 全体跳过；`_build_sink` 收 resolved path 注入构造 |
| 9 | `qt_win/app.py:707` | 调用补 `devin_path=get_agent_dispatch_env(self.work_dir).get('devin_path', '')` |
| 10 | `server/config/mitmproxy_config.json` | 本地实例直改：`"agent_dispatch": {"enabled": true, "devin_path": ""}` |
| 11 | `server/data/capture.db` | 本地库 `ALTER TABLE agent_sink_devin_cli DROP COLUMN devin_path`（抹平残留列） |
| 12 | web-v3 `captureSink` 域 | 删 `devin_path`：`SinkFormModal`/`useFormColumns`/`config.ts`/`type.d.ts`/`types/qt/captureConfig.d.ts`/`enum` |

## 5. 测试面

| 层 | 用例 |
|---|---|
| `tests/lib/capture` | dict.enabled 读闸四象限（dict/bool/缺失/非法） |
| `tests/config` | work_file 默认值新形态 |
| `tests/lib/db` | `validate_agent_sink` 不校验 devin_path；sink CRUD 无该字段 roundtrip |
| `tests/lib/agent_dispatch` | `DevinCliSink(devin_path=path)` 构造；`create_agent_dispatcher` 注入 resolved path；探测失败 → devin sink 不建 + warn 一次 |

## 6. 影响面

| 面 | 评估 |
|---|---|
| Qt 仓 | 9 源文件 + tests |
| web 仓 | captureSink 表单小 diff，同批（桥契约） |
| 存量数据 | mitmproxy_config.json 直改；capture.db 一行 ALTER；无迁移代码 |
| 行为变化 | 外部可见面唯一：配置文件 `agent_dispatch` 形态 bool→object；投递语义零变化 |
| 关联功能 | `agentDispatchCheckBox` 置灰（ui-disabled-state-plan）只读 `capture_watch`——不受影响；`resolve_devin_path` 搬迁对调用方透明 |
| 风险 | 低：纯删字段 + 改读取 + 搬函数；ACU 计费路径（spawn）零触碰 |

## 7. 实施步骤

1. `work_file` 默认值 + `rules.py` 开关/环境读取 → 开关用例
2. `schema` + `capture_db` DAO + `app_types` 删字段 → DAO 测试
3. `resolve_devin_path` 迁 `config.py` + `DevinCliSink` 签名 + `create_agent_dispatcher` 注入 → 装配测试
4. `app.py` 调用点 + `mitmproxy_config_dialog` 读写
5. 本地两实例直改（json + capture.db ALTER）
6. web-v3 删字段（跨仓同批）
7. `pytest` + `ruff check` 归零；手验：弹窗 roundtrip、探测三分支（空→捆绑位/错路径→warn/显式路径）、抓包实战 `devin -r` 仍通

## 8. 后续衔接（记档不实施）

- `devin_acp` sink plan 直接消费本域：`get_agent_dispatch_env` + `resolve_devin_path` 现成
- UI 批待办：mitmproxy 配置弹窗 `devin_path` 输入框 + sink 表单 `devin_acp` 类型
- env 域扩展位：`default_model`/`permission_mode`/成本闸 `daily_cap`

## 9. 实施记录

按计划 §7 全部落位（v0.1.7 分支）：

- **开关/环境读取**：`work_file` 默认值 `{"enabled": False, "devin_path": ""}`；`rules.py` 拆 `_read_mitmproxy_value`（原值）/`_read_mitmproxy_switch`（bool 域）两层，`is_agent_dispatch_enabled` 严格读 `dict.enabled`（非 dict warn+False，无 bool 兼容），新增 `get_agent_dispatch_env` 返回 `{'devin_path': str}`
- **schema/DAO/类型**：`agent_sink_devin_cli.devin_path` 列删除（v1.sql 就地）；`validate_agent_sink`、SELECT×3、`row→dict`、INSERT 同步去字段（list_sinks_page 行索引 8/9/10→7/8/9）
- **执行体/装配**：`resolve_devin_path`/`_devin_candidates` 迁至 `config.py` 并经 `__init__.py` 再导出（`probe_devin` 桥 handler 调用稳定）；`DevinCliSink(devin_path: str)` 收装配层已解析路径，`available` 字段退役（dispatcher 改 `getattr(sink,'available',True)` 给异类执行体留位）；`create_agent_dispatcher(..., devin_path='')` 仅当被引用 sink 含 devin-* 类型才解析一次，失败 = devin 系全体跳过
- **调用点**：`app.py` 传 `get_agent_dispatch_env(...).devin_path`；`mitmproxy_config_dialog` 读 `dict.enabled` + 读改写整对象保 `devin_path`；`probe_devin` 桥参未传时回落全局环境键
- **本地实例**：`server/config/mitmproxy_config.json` → `{"enabled": true, "devin_path": ""}`；`server/data/capture.db` `ALTER TABLE ... DROP COLUMN devin_path` 已执行
- **web-v3**：`devin_path` 列/表单项/类型/`captureConfig.d.ts`/`pickFile` 链全删；「探测」按钮从行级挪为页级「探测 devin」（`probeDevin({})` 走 env→PATH→安装位全局链，语义对齐全局配置）
- **验证**：`pytest` 全绿、`ruff check` 归零（顺手清理 explore/ 三个存量 lint 位）；web 侧 `lint:changed`/`format:changed` 归零

方案修正：实施期新增 `DEVIN_SINK_TYPES = ('devin_cli', 'devin_acp')` 类型元组做「是否需要解析 devin」的前置判断，为 acp sink 预留位。

待办（留后续批）：mitmproxy 配置弹窗 `devin_path` 输入框 UI；抓包实战 `devin -r` 投递手验（真实会话）。
