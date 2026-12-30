# -*- coding: utf-8 -*-
# watch 域配置库 capture.db 数据访问层：事件类型词表 / 规则 / sink 的 CRUD + 行↔dict 转换
#
# 分层约定：
# - 写入边界校验收敛在本层（拒写即错 > 读时跳过），规则/sink 的领域校验函数同为模块级导出，
#   供 DAO 与未来 MCP/UI 调用方共用；读侧 json.loads 坏行 warn-skip 防手改库。
# - 存储契约（范式化类表继承）与传输契约（CaptureRule/AgentSinkConfig TypedDict）经本层解耦，
#   调用方只与 dict 打交道。
# - 本模块不反向依赖 lib.capture / lib.agent_dispatch（DAO 属存储层，只收 app_types 契约）。
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

from app_types.agent_dispatch_types import AgentSinkConfig
from app_types.db_types import OperationResult
from app_types.mitmproxy_types import (
  AgentSinkQuery,
  CaptureEventTypeQuery,
  CaptureRule,
  CaptureRuleQuery,
)
from config.enum.BIZ_CODE import (
  BIZ_CONSTRAINT_VIOLATION,
  BIZ_DATA_NOT_FOUND,
  BIZ_DB_ERROR,
  BIZ_PARAM_INVALID,
  BIZ_UNKNOWN_ERROR,
)
from lib.logger_lib import DB_LOGGER

from .base import BaseSQLiteDB
from .utils import _ensure_open, _fail, _ok

# code 形态：字母开头 + 字母/数字/_/./-（'order.paid'/'devin_inbox'/'builtin.demo.api' 同款枚举形态）
CODE_PATTERN = re.compile(r'^[a-zA-Z][a-zA-Z0-9_.\-]*$')

# 当前支持的触发源与 sink 执行体类型（未知值写时拒绝；读取侧类型未知 warn-skip 前向兼容）
SUPPORTED_TRIGGER_SOURCES = {'capture'}
SUPPORTED_SINK_TYPES = {'devin_cli', 'devin_acp'}

_UPSERT_TIMESTAMP_SQL = "strftime('%Y-%m-%d %H:%M:%f','now','localtime')"


# -------------------
# 写入边界校验（拒写即错；返回错误描述，None = 通过）
# -------------------

# 事件类型词表行校验：code 必填合规，enabled 严格 bool
def validate_event_type(record: Dict[str, Any]) -> Optional[str]:
  code = record.get('code')
  if not code or not isinstance(code, str) or not CODE_PATTERN.match(code):
    return f'事件类型 code 非法（{code}），须字母开头由字母/数字/_/./-组成'
  enabled = record.get('enabled')
  if enabled is not None and not isinstance(enabled, bool):
    return f'事件类型 enabled 非法（{enabled}），须为 bool'
  return None


# 规则校验：code/url_pattern/event.type 必填；trigger/dispatch 字段形态逐项约束
def validate_capture_rule(rule: CaptureRule) -> Optional[str]:
  rule_code = rule.get('code')
  if not rule_code or not isinstance(rule_code, str) or not CODE_PATTERN.match(rule_code):
    return f'规则 code 非法（{rule_code}），须字母开头由字母/数字/_/./-组成'
  if 'name' in rule and not isinstance(rule.get('name'), str):
    return f'规则 name 非法（{rule.get("name")}），须为字符串'
  if 'enabled' in rule and not isinstance(rule.get('enabled'), bool):
    return f'规则 enabled 非法（{rule.get("enabled")}），须为 bool'

  trigger = rule.get('trigger') or {}
  source = trigger.get('source', 'capture')
  if not isinstance(source, str) or source not in SUPPORTED_TRIGGER_SOURCES:
    return f'触发源非法（{source}），当前仅支持 {sorted(SUPPORTED_TRIGGER_SOURCES)}'
  url_pattern = trigger.get('url_pattern')
  if not url_pattern or not isinstance(url_pattern, str):
    return 'trigger.url_pattern 必填（url 正则）'
  try:
    re.compile(url_pattern)
  except re.error as e:
    return f'trigger.url_pattern 正则不可编译（{url_pattern}）：{e}'
  method = trigger.get('method', [])
  if not isinstance(method, list) or any(not isinstance(m, str) or not m for m in method):
    return f'trigger.method 非法（{method}），须为非空字符串数组'
  err = _validate_response_status(trigger.get('response_status'))
  if err:
    return err

  event = rule.get('event') or {}
  event_type = event.get('type')
  if not event_type or not isinstance(event_type, str):
    return 'event.type 必填（须为已注册事件类型 code）'
  if 'description' in event and not isinstance(event.get('description'), str):
    return f'event.description 非法（{event.get("description")}），须为字符串'

  dispatch = rule.get('dispatch') or {}
  cooldown = dispatch.get('cooldown_seconds', 0)
  if isinstance(cooldown, bool) or not isinstance(cooldown, (int, float)) or cooldown < 0:
    return f'dispatch.cooldown_seconds 非法（{cooldown}），须为非负数值'
  sinks = dispatch.get('sinks', [])
  if not isinstance(sinks, list) or any(not isinstance(s, str) or not s for s in sinks):
    return f'dispatch.sinks 非法（{sinks}），须为非空字符串数组'
  return None


# response_status 谓词：List[int]，空 = 任意（'Nxx' 通配与标量 int 形态均下线，拒写）
def _validate_response_status(value: Any) -> Optional[str]:
  if value is None:
    return None
  if not isinstance(value, list):
    return f'trigger.response_status 非法（{value}），须为 int 数组（空=任意）'
  for s in value:
    if isinstance(s, bool) or not isinstance(s, int) or not 100 <= s <= 599:
      return f'trigger.response_status 元素非法（{s}），须为 100-599 的 int'
  return None


# sink 校验：code 必填合规 + 类型判别 + 类型必填字段
def validate_agent_sink(code: str, config: AgentSinkConfig) -> Optional[str]:
  if not code or not isinstance(code, str) or not CODE_PATTERN.match(code):
    return f'sink code 非法（{code}），须字母开头由字母/数字/_/./-组成'
  if 'enabled' in config and not isinstance(config.get('enabled'), bool):
    return f'sink enabled 非法（{config.get("enabled")}），须为 bool'
  sink_type = config.get('type')
  if sink_type not in SUPPORTED_SINK_TYPES:
    return f'sink type 非法（{sink_type}），当前仅支持 {sorted(SUPPORTED_SINK_TYPES)}'
  # 共享字段：workdir 必填、retry_seconds/queue_cap 正数（两执行体同语义）
  if not config.get('workdir') or not isinstance(config.get('workdir'), str):
    return f'{sink_type} sink 缺 workdir（spawn cwd = agent 作业目录）'
  retry_seconds = config.get('retry_seconds', 60)
  if isinstance(retry_seconds, bool) or not isinstance(retry_seconds, (int, float)) or retry_seconds <= 0:
    return f'retry_seconds 非法（{retry_seconds}），须为正数'
  queue_cap = config.get('queue_cap', 50)
  if isinstance(queue_cap, bool) or not isinstance(queue_cap, int) or queue_cap <= 0:
    return f'queue_cap 非法（{queue_cap}），须为正整数'
  if sink_type == 'devin_cli':
    if not config.get('session_id') or not isinstance(config.get('session_id'), str):
      return 'devin_cli sink 缺 session_id（目标会话须 Desktop 亲生）'
  elif sink_type == 'devin_acp':
    # session_id 可空：空 = 首事件自建专用会话；非空 = 领养既有会话
    session_id = config.get('session_id', '')
    if not isinstance(session_id, str):
      return f'session_id 非法（{session_id}），须为字符串（空=自建）'
    prompt_timeout = config.get('prompt_timeout', 300)
    if isinstance(prompt_timeout, bool) or not isinstance(prompt_timeout, (int, float)) or prompt_timeout <= 0:
      return f'prompt_timeout 非法（{prompt_timeout}），须为正数'
  return None


class CaptureDB(BaseSQLiteDB):
  """
  capture.db 数据访问层：watch 域配置（事件类型词表 / 规则 / sink）CRUD

  快照语义：装配侧（app.py）在抓包启动时读取，运行中改库不影响进行中会话，
  重启抓包生效（与 mock 数据 CRUD 的 requires_restart 同构）。
  """

  _schema_version = 1
  _schema_package = 'schema.capture'

  def __init__(self, db_path: str):
    super().__init__(db_path)
    # FK 约束与级联生效开关（连接级，每次建连须设）：只开本库不进基类，
    # 防 MockDB 存量声明 FK 突启动 enforcement 影响既有写入
    self._conn.execute('PRAGMA foreign_keys=ON')

  # -------------------
  # 事件类型词表
  # -------------------

  @staticmethod
  def _event_type_row(row: sqlite3.Row) -> Dict[str, Any]:
    return {
      'code': row[0], 'name': row[1], 'description': row[2],
      'enabled': bool(row[3]), 'created_at': row[4], 'updated_at': row[5],
    }

  # 词表查询条件 → WHERE 子句（page/count 共用）
  @staticmethod
  def _event_type_where(query: CaptureEventTypeQuery) -> tuple:
    where_clauses, sql_params = [], []
    if query.get('code_like'):
      where_clauses.append('t.code LIKE ?')
      sql_params.append(f"%{query['code_like']}%")
    if query.get('name_like'):
      where_clauses.append('t.name LIKE ?')
      sql_params.append(f"%{query['name_like']}%")
    enabled = query.get('enabled')
    if enabled is True:
      where_clauses.append('t.enabled = 1')
    elif enabled is False:
      where_clauses.append('t.enabled = 0')
    return (' WHERE ' + ' AND '.join(where_clauses)) if where_clauses else '', sql_params

  # 词表分页：行附 ref_count（被规则引用数，删除禁用的前置信号）；创建时间倒序+code 次级稳定序
  @_ensure_open(default=[])
  def list_event_types_page(
      self,
      query: Optional[CaptureEventTypeQuery] = None,
      page_num: int = 1,
      page_size: int = 20,
  ) -> List[Dict[str, Any]]:
    where_sql, sql_params = self._event_type_where(query or CaptureEventTypeQuery())
    rows = self._conn.execute(
      f'''SELECT t.code, t.name, t.description, t.enabled, t.created_at, t.updated_at,
                 (SELECT COUNT(*) FROM capture_rule r WHERE r.event_type = t.code) AS ref_count
          FROM capture_event_type t{where_sql}
          ORDER BY t.created_at DESC, t.code ASC LIMIT ? OFFSET ?''',
      tuple(sql_params) + (page_size, (page_num - 1) * page_size)).fetchall()
    result = []
    for r in rows:
      record = self._event_type_row(r)
      record['ref_count'] = r[6]
      result.append(record)
    return result

  @_ensure_open(default=0)
  def get_event_type_count(self, query: Optional[CaptureEventTypeQuery] = None) -> int:
    where_sql, sql_params = self._event_type_where(query or CaptureEventTypeQuery())
    return self._conn.execute(
      f'SELECT COUNT(*) FROM capture_event_type t{where_sql}', tuple(sql_params)).fetchone()[0]

  @_ensure_open(default=[])
  def list_event_types(self, enabled_only: bool = False) -> List[Dict[str, Any]]:
    sql = 'SELECT code,name,description,enabled,created_at,updated_at FROM capture_event_type'
    if enabled_only:
      sql += ' WHERE enabled=1'
    rows = self._conn.execute(f'{sql} ORDER BY code').fetchall()
    return [self._event_type_row(r) for r in rows]

  @_ensure_open(default=None)
  def get_event_type(self, code: str) -> Optional[Dict[str, Any]]:
    row = self._conn.execute(
      'SELECT code,name,description,enabled,created_at,updated_at FROM capture_event_type WHERE code=?',
      (code,)).fetchone()
    return self._event_type_row(row) if row else None

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '写入失败'))
  def upsert_event_type(self, record: Dict[str, Any]) -> OperationResult:
    err = validate_event_type(record)
    if err:
      return _fail(BIZ_PARAM_INVALID, err)
    # enabled 缺省语义：传了采用；没传 → INSERT 默认 false（新建默认停用），
    # UPDATE 保留旧值（编辑表单不携带 enabled，COALESCE bind 判缺省而非 excluded）
    enabled = record.get('enabled')
    enabled_int = None if enabled is None else (1 if enabled else 0)
    try:
      with self._transaction() as conn:
        conn.execute(
          f'''INSERT INTO capture_event_type (code, name, description, enabled)
              VALUES (?, ?, ?, COALESCE(?, 0))
              ON CONFLICT(code) DO UPDATE SET
                name=excluded.name, description=excluded.description,
                enabled=COALESCE(?, capture_event_type.enabled),
                updated_at={_UPSERT_TIMESTAMP_SQL}''',
          (record['code'], record.get('name', ''), record.get('description', ''),
           enabled_int, enabled_int))
      return _ok()
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f'数据库操作失败: {e}')

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '删除失败'))
  def delete_event_type(self, code: str) -> OperationResult:
    """删除事件类型；被规则引用即拒删（RESTRICT 语义先于 FK 翻友好错）"""
    with self._lock:
      ref_count = self._conn.execute(
        'SELECT COUNT(*) FROM capture_rule WHERE event_type=?', (code,)).fetchone()[0]
      if ref_count:
        return _fail(
          BIZ_CONSTRAINT_VIOLATION,
          f'事件类型 {code} 被 {ref_count} 条规则引用，先解引用再删除')
      cur = self._conn.execute('DELETE FROM capture_event_type WHERE code=?', (code,))
      if cur.rowcount == 0:
        return _fail(BIZ_DATA_NOT_FOUND, f'事件类型不存在: {code}')
      return _ok()

  # -------------------
  # 规则（行 ↔ CaptureRule dict 组装）
  # -------------------

  # 规则基础行；sinks 名单按 rule_sink 逐行查（集合语义按 code 排序）。
  # event.description 只存规则级备注，不回落词表释义——单一来源，备注就是备注。
  def _rule_rows(
      self,
      where: str = '',
      params: tuple = (),
      order_by: str = 'r.code ASC',
      limit: Optional[int] = None,
      offset: int = 0,
  ) -> List[CaptureRule]:
    sql = f'''SELECT r.code, r.name, r.enabled, r.trigger_source, r.trigger_url_pattern,
                 r.trigger_method, r.trigger_response_status, r.event_type,
                 r.event_description, r.dispatch_cooldown_seconds, r.created_at, r.updated_at
          FROM capture_rule r
          {where} ORDER BY {order_by}'''
    if limit is not None:
      sql += ' LIMIT ? OFFSET ?'
      params = params + (limit, offset)
    rows = self._conn.execute(sql, params).fetchall()
    result: List[CaptureRule] = []
    for r in rows:
      sinks = [s[0] for s in self._conn.execute(
        'SELECT sink_code FROM rule_sink WHERE rule_code=? ORDER BY sink_code', (r[0],)).fetchall()]
      result.append({
        'code': r[0],
        'name': r[1],
        'enabled': bool(r[2]),
        'trigger': {
          'source': r[3],
          'url_pattern': r[4],
          'method': self._json_list(r[5], r[0], 'trigger_method'),
          'response_status': self._json_list(r[6], r[0], 'trigger_response_status'),
        },
        'event': {'type': r[7], 'description': r[8]},
        'dispatch': {'cooldown_seconds': r[9], 'sinks': sinks},
        'created_at': r[10],
        'updated_at': r[11],
      })
    return result

  # 规则查询条件 → WHERE 子句（page/count 共用）；sink_code 走 rule_sink EXISTS，method 走 json_each 值包含
  @staticmethod
  def _rule_where(query: CaptureRuleQuery) -> tuple:
    where_clauses, sql_params = [], []
    if query.get('code_like'):
      where_clauses.append('r.code LIKE ?')
      sql_params.append(f"%{query['code_like']}%")
    if query.get('name_like'):
      where_clauses.append('r.name LIKE ?')
      sql_params.append(f"%{query['name_like']}%")
    if query.get('event_type'):
      where_clauses.append('r.event_type = ?')
      sql_params.append(query['event_type'])
    if query.get('sink_code'):
      where_clauses.append(
        'EXISTS (SELECT 1 FROM rule_sink rs WHERE rs.rule_code = r.code AND rs.sink_code = ?)')
      sql_params.append(query['sink_code'])
    enabled = query.get('enabled')
    if enabled is True:
      where_clauses.append('r.enabled = 1')
    elif enabled is False:
      where_clauses.append('r.enabled = 0')
    if query.get('url_like'):
      where_clauses.append('r.trigger_url_pattern LIKE ?')
      sql_params.append(f"%{query['url_like']}%")
    if query.get('method'):
      where_clauses.append(
        "EXISTS (SELECT 1 FROM json_each(r.trigger_method) j WHERE j.value = ?)")
      sql_params.append(query['method'])
    if query.get('create_start_time'):
      where_clauses.append('datetime(r.created_at) >= datetime(?)')
      sql_params.append(query['create_start_time'])
    if query.get('create_end_time'):
      where_clauses.append('datetime(r.created_at) <= datetime(?)')
      sql_params.append(query['create_end_time'])
    return (' WHERE ' + ' AND '.join(where_clauses)) if where_clauses else '', sql_params

  # 规则分页（UI 管理面）：创建时间倒序 + code 次级稳定序
  @_ensure_open(default=[])
  def list_rules_page(
      self,
      query: Optional[CaptureRuleQuery] = None,
      page_num: int = 1,
      page_size: int = 20,
  ) -> List[CaptureRule]:
    where_sql, sql_params = self._rule_where(query or CaptureRuleQuery())
    return self._rule_rows(
      where_sql, tuple(sql_params),
      order_by='r.created_at DESC, r.code ASC',
      limit=page_size, offset=(page_num - 1) * page_size)

  @_ensure_open(default=0)
  def get_rule_count(self, query: Optional[CaptureRuleQuery] = None) -> int:
    where_sql, sql_params = self._rule_where(query or CaptureRuleQuery())
    return self._conn.execute(
      f'SELECT COUNT(*) FROM capture_rule r{where_sql}', tuple(sql_params)).fetchone()[0]

  # JSON 数组列解码：坏行 warn + 空数组兜底（防手改库）
  @staticmethod
  def _json_list(raw: str, rule_code: str, column: str) -> list:
    try:
      parsed = json.loads(raw or '[]')
      return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
      DB_LOGGER.warning(f'规则 {rule_code} 列 {column} JSON 损坏（{raw}），按空数组处理')
      return []

  @_ensure_open(default=[])
  def list_rules(self, enabled_only: bool = False) -> List[CaptureRule]:
    return self._rule_rows('WHERE r.enabled=1' if enabled_only else '')

  @_ensure_open(default=None)
  def get_rule(self, rule_code: str) -> Optional[CaptureRule]:
    rows = self._rule_rows('WHERE r.code=?', (rule_code,))
    return rows[0] if rows else None

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '写入失败'))
  def upsert_rule(self, rule: CaptureRule) -> OperationResult:
    """规则 upsert：主表行 + rule_sink 整组重建，一个事务包住"""
    err = validate_capture_rule(rule)
    if err:
      return _fail(BIZ_PARAM_INVALID, err)
    rule_code = rule['code']
    trigger = rule.get('trigger') or {}
    event = rule.get('event') or {}
    dispatch = rule.get('dispatch') or {}
    event_type = event.get('type', '')
    sinks = dispatch.get('sinks') or []

    with self._lock:
      if not self._conn.execute(
          'SELECT 1 FROM capture_event_type WHERE code=?', (event_type,)).fetchone():
        return _fail(BIZ_DATA_NOT_FOUND, f'事件类型 {event_type} 未注册，请先 upsert_event_type')
      missing = self._missing_sink_codes(sinks)
      if missing:
        return _fail(BIZ_DATA_NOT_FOUND, f'绑定的 sink 不存在: {missing}')

    # 谓词落列：list 原样（缺省/空 = 任意 → '[]'）；method 同理只收 list
    status_list = trigger.get('response_status') or []
    method_list = trigger.get('method') or []

    # enabled 缺省语义：传了采用；没传 → INSERT 默认 false（新建默认停用），
    # UPDATE 保留旧值（编辑表单不携带 enabled，COALESCE bind 判缺省而非 excluded）
    enabled = rule.get('enabled')
    enabled_int = None if enabled is None else (1 if enabled else 0)

    try:
      with self._transaction() as conn:
        conn.execute(
          f'''INSERT INTO capture_rule
                (code, name, enabled, trigger_source, trigger_url_pattern, trigger_method,
                 trigger_response_status, event_type, event_description, dispatch_cooldown_seconds)
              VALUES (?, ?, COALESCE(?, 0), ?, ?, ?, ?, ?, ?, ?)
              ON CONFLICT(code) DO UPDATE SET
                name=excluded.name, enabled=COALESCE(?, capture_rule.enabled),
                trigger_source=excluded.trigger_source,
                trigger_url_pattern=excluded.trigger_url_pattern,
                trigger_method=excluded.trigger_method,
                trigger_response_status=excluded.trigger_response_status,
                event_type=excluded.event_type,
                event_description=excluded.event_description,
                dispatch_cooldown_seconds=excluded.dispatch_cooldown_seconds,
                updated_at={_UPSERT_TIMESTAMP_SQL}''',
          (rule_code, rule.get('name', ''), enabled_int,
           trigger.get('source', 'capture'), trigger.get('url_pattern', ''),
           json.dumps(method_list), json.dumps(status_list),
           event_type, event.get('description', ''),
           float(dispatch.get('cooldown_seconds', 0)), enabled_int))
        conn.execute('DELETE FROM rule_sink WHERE rule_code=?', (rule_code,))
        for sink in sinks:
          conn.execute('INSERT INTO rule_sink (rule_code, sink_code) VALUES (?, ?)', (rule_code, sink))
      return _ok()
    except sqlite3.IntegrityError as e:
      return _fail(BIZ_CONSTRAINT_VIOLATION, f'引用完整性校验失败: {e}')
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f'数据库操作失败: {e}')

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '删除失败'))
  def delete_rule(self, rule_code: str) -> OperationResult:
    """删除规则；rule_sink 关联行经 ON DELETE CASCADE 随删"""
    cur = self._conn.execute('DELETE FROM capture_rule WHERE code=?', (rule_code,))
    if cur.rowcount == 0:
      return _fail(BIZ_DATA_NOT_FOUND, f'规则不存在: {rule_code}')
    return _ok()

  # -------------------
  # sink（父表 + devin_cli 参数子表，类表继承）
  # -------------------

  # sink code 存在性差集（供 upsert_rule 预检友好错）
  def _missing_sink_codes(self, codes: List[str]) -> List[str]:
    if not codes:
      return []
    placeholders = ','.join('?' * len(codes))
    existing = {r[0] for r in self._conn.execute(
      f'SELECT code FROM agent_sink WHERE code IN ({placeholders})', codes).fetchall()}
    return [c for c in codes if c not in existing]

  # sink 类型参数双 JOIN：d(devin_cli)/a(devin_acp) 互斥命中，共享列 COALESCE
  _SINK_COLUMNS = '''s.code, s.type, s.enabled,
         COALESCE(d.session_id, a.session_id),
         COALESCE(d.workdir, a.workdir),
         COALESCE(d.retry_seconds, a.retry_seconds),
         COALESCE(d.queue_cap, a.queue_cap),
         a.prompt_timeout'''
  _SINK_FROM = '''FROM agent_sink s
         LEFT JOIN agent_sink_devin_cli d ON d.code = s.code
         LEFT JOIN agent_sink_devin_acp a ON a.code = s.code'''
  _SINK_SELECT = f'SELECT {_SINK_COLUMNS} {_SINK_FROM}'

  @_ensure_open(default={})
  def list_sinks(self, enabled_only: bool = False) -> Dict[str, AgentSinkConfig]:
    """sink 全集：code → AgentSinkConfig（含 enabled）；类型未知行 warn-skip 前向兼容"""
    sql = self._SINK_SELECT
    if enabled_only:
      sql += ' WHERE s.enabled=1'
    result: Dict[str, AgentSinkConfig] = {}
    for r in self._conn.execute(f'{sql} ORDER BY s.code').fetchall():
      config = self._sink_row(r)
      if config is not None:
        result[r[0]] = config
    return result

  # sink 查询条件 → WHERE 子句（page/count 共用）
  @staticmethod
  def _sink_where(query: AgentSinkQuery) -> tuple:
    where_clauses, sql_params = [], []
    if query.get('code_like'):
      where_clauses.append('s.code LIKE ?')
      sql_params.append(f"%{query['code_like']}%")
    if query.get('type'):
      where_clauses.append('s.type = ?')
      sql_params.append(query['type'])
    enabled = query.get('enabled')
    if enabled is True:
      where_clauses.append('s.enabled = 1')
    elif enabled is False:
      where_clauses.append('s.enabled = 0')
    return (' WHERE ' + ' AND '.join(where_clauses)) if where_clauses else '', sql_params

  # sink 分页（UI 管理面）：行形态 {code, **config, ref_count, created_at, updated_at}
  # 与全量版 code→dict 返回形态不同——行内 ref_count=被规则绑定数（删除警告的前置信号）
  @_ensure_open(default=[])
  def list_sinks_page(
      self,
      query: Optional[AgentSinkQuery] = None,
      page_num: int = 1,
      page_size: int = 20,
  ) -> List[Dict[str, Any]]:
    where_sql, sql_params = self._sink_where(query or AgentSinkQuery())
    rows = self._conn.execute(
      f'''SELECT {self._SINK_COLUMNS}, s.created_at, s.updated_at,
                (SELECT COUNT(*) FROM rule_sink rs WHERE rs.sink_code = s.code) AS ref_count
          {self._SINK_FROM}
          {where_sql} ORDER BY s.created_at DESC, s.code ASC LIMIT ? OFFSET ?''',
      tuple(sql_params) + (page_size, (page_num - 1) * page_size)).fetchall()
    result = []
    for r in rows:
      config = self._sink_row(r)
      if config is None:
        continue
      result.append({
        'code': r[0], **config,
        'created_at': r[8], 'updated_at': r[9], 'ref_count': r[10],
      })
    return result

  @_ensure_open(default=0)
  def get_sink_count(self, query: Optional[AgentSinkQuery] = None) -> int:
    where_sql, sql_params = self._sink_where(query or AgentSinkQuery())
    return self._conn.execute(
      f'SELECT COUNT(*) FROM agent_sink s{where_sql}', tuple(sql_params)).fetchone()[0]

  @_ensure_open(default=None)
  def get_sink(self, code: str) -> Optional[AgentSinkConfig]:
    row = self._conn.execute(
      f'{self._SINK_SELECT} WHERE s.code=?', (code,)).fetchone()
    return self._sink_row(row) if row else None

  # sink 行 → AgentSinkConfig：类型分派子表参数列（新类型在此加分支）
  # 列序固定 = _SINK_COLUMNS（0..6 共享，7=acp 专属 prompt_timeout）
  @staticmethod
  def _sink_row(row: sqlite3.Row) -> Optional[AgentSinkConfig]:
    sink_type = row[1]
    if sink_type == 'devin_cli':
      return {
        'type': 'devin_cli',
        'enabled': bool(row[2]),
        'session_id': row[3] or '',
        'workdir': row[4] or '',
        'retry_seconds': row[5] if row[5] is not None else 120.0,
        'queue_cap': row[6] if row[6] is not None else 50,
      }
    if sink_type == 'devin_acp':
      return {
        'type': 'devin_acp',
        'enabled': bool(row[2]),
        'session_id': row[3] or '',
        'workdir': row[4] or '',
        'retry_seconds': row[5] if row[5] is not None else 60.0,
        'queue_cap': row[6] if row[6] is not None else 50,
        'prompt_timeout': row[7] if row[7] is not None else 300.0,
      }
    DB_LOGGER.warning(f'sink {row[0]} 类型不支持（{sink_type}），跳过')
    return None

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '写入失败'))
  def upsert_sink(self, code: str, config: AgentSinkConfig) -> OperationResult:
    """sink upsert：父表 + 类型参数子表两写，一个事务包住"""
    err = validate_agent_sink(code, config)
    if err:
      return _fail(BIZ_PARAM_INVALID, err)
    # enabled 缺省语义：传了采用；没传 → INSERT 默认 false（新建默认停用），
    # UPDATE 保留旧值（编辑表单不携带 enabled，COALESCE bind 判缺省而非 excluded）
    enabled = config.get('enabled')
    enabled_int = None if enabled is None else (1 if enabled else 0)
    try:
      with self._transaction() as conn:
        conn.execute(
          f'''INSERT INTO agent_sink (code, type, enabled) VALUES (?, ?, COALESCE(?, 0))
              ON CONFLICT(code) DO UPDATE SET
                type=excluded.type, enabled=COALESCE(?, agent_sink.enabled),
                updated_at={_UPSERT_TIMESTAMP_SQL}''',
          (code, config['type'], enabled_int, enabled_int))
        if config['type'] == 'devin_cli':
          conn.execute(
            '''INSERT INTO agent_sink_devin_cli (code, session_id, workdir, retry_seconds, queue_cap)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(code) DO UPDATE SET
                 session_id=excluded.session_id, workdir=excluded.workdir,
                 retry_seconds=excluded.retry_seconds,
                 queue_cap=excluded.queue_cap''',
            (code, config.get('session_id', ''), config.get('workdir', ''),
             float(config.get('retry_seconds', 120)),
             int(config.get('queue_cap', 50))))
        elif config['type'] == 'devin_acp':
          conn.execute(
            '''INSERT INTO agent_sink_devin_acp (code, session_id, workdir, retry_seconds, queue_cap, prompt_timeout)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(code) DO UPDATE SET
                 session_id=excluded.session_id, workdir=excluded.workdir,
                 retry_seconds=excluded.retry_seconds,
                 queue_cap=excluded.queue_cap,
                 prompt_timeout=excluded.prompt_timeout''',
            (code, config.get('session_id', ''), config.get('workdir', ''),
             float(config.get('retry_seconds', 60)),
             int(config.get('queue_cap', 50)),
             float(config.get('prompt_timeout', 300))))
      return _ok()
    except sqlite3.IntegrityError as e:
      return _fail(BIZ_CONSTRAINT_VIOLATION, f'引用完整性校验失败: {e}')
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f'数据库操作失败: {e}')

  # devin_acp sink 自建会话 id 回写：首事件 session/new 成功后单列领养锚定
  # （子表无时间戳列——参数表与 agent_sink_devin_cli 同构，时间戳语义在父表）
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '回写失败'))
  def update_sink_session_id(self, code: str, session_id: str) -> OperationResult:
    try:
      cur = self._conn.execute(
        'UPDATE agent_sink_devin_acp SET session_id=? WHERE code=?', (session_id, code))
      if cur.rowcount == 0:
        return _fail(BIZ_DATA_NOT_FOUND, f'devin_acp sink 不存在: {code}')
      return _ok()
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f'session_id 回写失败: {e}')

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '删除失败'))
  def delete_sink(self, code: str) -> OperationResult:
    """删除 sink；rule_sink 关联与类型参数行经 ON DELETE CASCADE 随删（引用它的规则 sinks 变空=不投递）"""
    cur = self._conn.execute('DELETE FROM agent_sink WHERE code=?', (code,))
    if cur.rowcount == 0:
      return _fail(BIZ_DATA_NOT_FOUND, f'sink 不存在: {code}')
    return _ok()

  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, '改名失败'))
  def rename_sink(self, old_code: str, new_code: str) -> OperationResult:
    """sink 改名：单条 UPDATE，rule_sink/类型参数子表引用经 ON UPDATE CASCADE 级联"""
    if not new_code or not CODE_PATTERN.match(new_code):
      return _fail(BIZ_PARAM_INVALID, f'sink code 非法（{new_code}），须字母开头由字母/数字/_/./-组成')
    try:
      cur = self._conn.execute('UPDATE agent_sink SET code=? WHERE code=?', (new_code, old_code))
      if cur.rowcount == 0:
        return _fail(BIZ_DATA_NOT_FOUND, f'sink 不存在: {old_code}')
      return _ok()
    except sqlite3.IntegrityError:
      return _fail(BIZ_CONSTRAINT_VIOLATION, f'sink code 已存在: {new_code}')
