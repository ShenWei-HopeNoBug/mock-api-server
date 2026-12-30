-- =====================================================
-- capture.db schema v1：watch 域配置库（规则/sink/事件类型词表）
--
-- 范式化判据：
--   实体/关系/标量 → 列与子表；实体内多值参数 → JSON 数组列；
--   实体间引用 → 关联表；枚举词表 → 注册表。
-- 传输契约（CaptureRule/AgentSinkConfig TypedDict）与存储契约解耦，
-- 行↔dict 转换与 JSON 数组编解码收敛在 lib/db/capture_db.py DAO 层。
--
-- 级联语义：
--   删规则/删 sink → rule_sink 关联行随删（规则保留侧 sinks 空=合法不投递态）；
--   删事件类型 → RESTRICT（被引用即拒删）；改 code → 引用级联（ON UPDATE CASCADE）。
--   注：FK 生效依赖连接级 PRAGMA foreign_keys=ON（CaptureDB 初始化设置）。
-- =====================================================

-- 事件类型词表：注册先行（将来 UI 下拉数据源 / agent 订阅发现面）
CREATE TABLE IF NOT EXISTS capture_event_type (
  code        TEXT PRIMARY KEY,                   -- 'order.paid' 订阅/分发键
  name        TEXT NOT NULL DEFAULT '',           -- 展示名
  description TEXT NOT NULL DEFAULT '',           -- 类型规范释义（文档位）
  enabled     INTEGER NOT NULL DEFAULT 1,         -- 预留：停用某类事件的语义位
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime'))
);

CREATE TABLE IF NOT EXISTS capture_rule (
  code                      TEXT PRIMARY KEY,     -- 规则稳定身份（dedupe/cooldown 成分；改名不动）
  name                      TEXT NOT NULL DEFAULT '',  -- 展示名
  enabled                   INTEGER NOT NULL DEFAULT 1,
  -- trigger_*：触发谓词参数组
  trigger_source            TEXT NOT NULL DEFAULT 'capture',
  trigger_url_pattern       TEXT NOT NULL DEFAULT '',   -- 必填谓词
  trigger_method            TEXT NOT NULL DEFAULT '[]', -- JSON str 数组，空=任意方法
  trigger_response_status   TEXT NOT NULL DEFAULT '[]', -- JSON int 数组，空=任意状态，命中其一即触发
  -- event_*：事件语义封装
  event_type                TEXT NOT NULL REFERENCES capture_event_type(code) ON UPDATE CASCADE,
                                                    -- 删除 RESTRICT：被引用类型删不掉
  event_description         TEXT NOT NULL DEFAULT '',   -- 规则级备注（单一来源，空即空）
  -- dispatch_*：投递策略标量
  dispatch_cooldown_seconds REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime'))
);

-- rule ↔ sink 绑定：实体引用唯一保留的关联表（复合 PK 即集合语义，无 ord）
CREATE TABLE IF NOT EXISTS rule_sink (
  rule_code TEXT NOT NULL REFERENCES capture_rule(code) ON DELETE CASCADE ON UPDATE CASCADE,
  sink_code TEXT NOT NULL REFERENCES agent_sink(code) ON DELETE CASCADE ON UPDATE CASCADE,
  PRIMARY KEY(rule_code, sink_code)
);

CREATE TABLE IF NOT EXISTS agent_sink (
  code       TEXT PRIMARY KEY,                 -- 稳定标识：绑定/MCP/用户引用句柄
  type       TEXT NOT NULL,                    -- 'devin_cli'，将来 webhook/toast 等
  enabled    INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime'))
);

-- sink 类型参数表（类表继承：父表判别列 type + 各类型各表，按 code 1:1 join）
CREATE TABLE IF NOT EXISTS agent_sink_devin_cli (
  code          TEXT PRIMARY KEY REFERENCES agent_sink(code) ON DELETE CASCADE ON UPDATE CASCADE,
  session_id    TEXT NOT NULL DEFAULT '',      -- 目标 Devin 本地会话 id（Desktop 亲生）
  workdir       TEXT NOT NULL DEFAULT '',      -- spawn cwd = 会话工作目录 = agent 作业目录
  retry_seconds REAL NOT NULL DEFAULT 120,
  queue_cap     INTEGER NOT NULL DEFAULT 50
);

-- devin_acp sink 类型参数表：常驻 devin acp 进程 + pinned 专用会话
CREATE TABLE IF NOT EXISTS agent_sink_devin_acp (
  code           TEXT PRIMARY KEY REFERENCES agent_sink(code) ON DELETE CASCADE ON UPDATE CASCADE,
  session_id     TEXT NOT NULL DEFAULT '',     -- 目标会话 id；空 = 每抓包轮次 session/new 自建（仅内存），非空 = 每轮 session/load 领养
  workdir        TEXT NOT NULL DEFAULT '',     -- spawn cwd = session/new·load 的 cwd = agent 作业目录
  retry_seconds  REAL NOT NULL DEFAULT 60,     -- -32015 驻留退避（节奏比 CLI 积极）
  queue_cap      INTEGER NOT NULL DEFAULT 50,
  prompt_timeout REAL NOT NULL DEFAULT 300     -- 单回合超时 → session/cancel
);
