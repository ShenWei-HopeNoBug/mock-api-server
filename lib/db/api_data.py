# -*- coding: utf-8 -*-
import sqlite3
import threading
from typing import Callable, ContextManager, List, Optional

from app_types.db_types import (
  ApiData,
  ApiDataDetail,
  ApiQuery,
  ApiRecord,
  ApiResponseUpdate,
  BatchOperationResult,
  OperationResult,
  OperationResultWithOptionalId,
)
from config.enum import DATABASE
from config.enum.BIZ_CODE import (
  BIZ_CONSTRAINT_VIOLATION,
  BIZ_DATA_EMPTY,
  BIZ_DATA_NOT_FOUND,
  BIZ_DB_ERROR,
  BIZ_PARAM_INVALID,
  BIZ_PARAM_MISSING,
  BIZ_UNKNOWN_ERROR,
)
from config.enum.DATABASE import VALID_HTTP_METHODS, VALID_REQUEST_CONTENT_TYPES
from lib.logger_lib import DB_LOGGER
from lib.utils_lib import JsonFormat, generate_uuid

from .utils import (
  _ensure_open,
  _fail,
  _normalize_enabled,
  _normalize_response_variant_ids,
  _ok,
  _parse_enabled,
  _parse_response_variant_ids,
)


class ApiDataMixin:
  """
  api_data 表的数据访问 Mixin

  提供 api_data 表的 CRUD 操作，依赖宿主类提供 _conn / _lock / _transaction 等基础设施。
  需与 BaseSQLiteDB 组合使用。
  """

  # 基础设施属性声明（由宿主类 BaseSQLiteDB 提供，此处仅用于 IDE 类型提示）
  _conn: sqlite3.Connection
  _lock: threading.Lock
  _closed: bool
  _transaction: Callable[[], ContextManager[sqlite3.Connection]]
  _column_exists: Callable[[str, str], bool]
  _wal_checkpoint_passive: Callable[[], None]

  def _fetch_variants(self, api_id: str) -> list:
    """Hook：获取指定 api 的变体列表，默认返回空列表，宿主类可覆写以注入真实实现

    get_api_detail 需要关联查询 response 变体列表，但变体数据的 CRUD 属于
    ApiResponseVariantMixin 的职责。为避免 Mixin 之间隐式耦合，这里通过
    私有 hook 解耦：
      - 默认实现返回空列表（安全降级，单独使用 ApiDataMixin 不会崩溃）
      - MockDB 作为组合根覆写此 hook，委托给 ApiResponseVariantMixin.get_variants_by_api_id
    """
    return []

  def _migrate_api(self, from_version: int, to_version: int) -> None:
    """api_data 表的 schema 版本迁移，逐版本升级（列已存在则跳过，保证幂等）"""
    if from_version < 2 <= to_version:
      # v1 → v2: api_data 新增 timeout 字段
      if not self._column_exists('api_data', 'timeout'):
        self._conn.execute('ALTER TABLE api_data ADD COLUMN timeout INTEGER NOT NULL DEFAULT 0')
      # v1 → v2: api_data 新增 request_content_type 字段
      if not self._column_exists('api_data', 'request_content_type'):
        self._conn.execute("ALTER TABLE api_data ADD COLUMN request_content_type TEXT NOT NULL DEFAULT 'NONE'")
      DB_LOGGER.info('ApiDataMixin schema 迁移: v1 → v2, api_data 新增 timeout 和 request_content_type 字段')
    if from_version < 3 <= to_version:
      # v2 → v3: api_data 新增 response_variant_ids 与 enabled 字段
      if not self._column_exists('api_data', 'response_variant_ids'):
        self._conn.execute("ALTER TABLE api_data ADD COLUMN response_variant_ids TEXT NOT NULL DEFAULT '[]'")
      if not self._column_exists('api_data', 'enabled'):
        self._conn.execute('ALTER TABLE api_data ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1')
      DB_LOGGER.info('ApiDataMixin schema 迁移: v2 → v3, api_data 新增 response_variant_ids 和 enabled 字段')
    if from_version < 4 <= to_version:
      # v3 → v4: api_data 新增 operator 字段
      if not self._column_exists('api_data', 'operator'):
        self._conn.execute("ALTER TABLE api_data ADD COLUMN operator TEXT NOT NULL DEFAULT ''")
      DB_LOGGER.info('ApiDataMixin schema 迁移: v3 → v4, api_data 新增 operator 字段')
    if from_version < 6 <= to_version:
      # v5 → v6: api_data 新增 group_id 字段（测试组归属，仅 type='TEST_GROUP' 行有值，创建后不可变）
      if not self._column_exists('api_data', 'group_id'):
        self._conn.execute("ALTER TABLE api_data ADD COLUMN group_id TEXT NOT NULL DEFAULT ''")
      DB_LOGGER.info('ApiDataMixin schema 迁移: v5 → v6, api_data 新增 group_id 字段')
    if from_version < 7 <= to_version:
      # v6 → v7: api_data 新增 capture_session_id 字段（抓包会话溯源，仅抓包写入行有值，创建后不可变）
      if not self._column_exists('api_data', 'capture_session_id'):
        self._conn.execute("ALTER TABLE api_data ADD COLUMN capture_session_id TEXT NOT NULL DEFAULT ''")
      DB_LOGGER.info('ApiDataMixin schema 迁移: v6 → v7, api_data 新增 capture_session_id 字段')

  # 新增插入（纯 INSERT，不去重），返回是否成功
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, "插入失败", id=None))
  def insert_api(self, record: ApiRecord) -> OperationResultWithOptionalId:
    """插入一条 API 数据，成功返回 {"id": "uuid", "status_code": 0, "status_msg": "成功"}"""
    api_id = generate_uuid()
    data = {**DATABASE.API_INSERT_DEFAULTS, **record}
    data['params'] = JsonFormat.format_json_string(data['params'])
    data['response_variant_ids'] = _normalize_response_variant_ids(data.get('response_variant_ids'))
    data['enabled'] = _normalize_enabled(data.get('enabled'))

    # 参数校验
    if not data.get('url'):
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: url", id=None)
    if data['method'] not in VALID_HTTP_METHODS:
      return _fail(BIZ_PARAM_INVALID, f"不支持的 HTTP 方法: {data['method']}，仅支持 {VALID_HTTP_METHODS}", id=None)
    if data['request_content_type'] not in VALID_REQUEST_CONTENT_TYPES:
      return _fail(BIZ_PARAM_INVALID, f"不支持的 request_content_type: {data['request_content_type']}，仅支持 {VALID_REQUEST_CONTENT_TYPES}", id=None)
    # GET 请求固定 request_content_type 为 NONE
    if data['method'] == 'GET':
      data['request_content_type'] = 'NONE'

    try:
      with self._transaction() as conn:
        conn.execute(
          'INSERT INTO api_data (id, type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator, group_id, capture_session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
          (api_id, data['type'], data['url'], data['method'], data['params'], data['response'],
           data['response_variant_ids'], data['enabled'], data.get('timeout', 0),
           data.get('request_content_type', 'NONE'), data.get('operator', ''), data.get('group_id', ''),
           data.get('capture_session_id', '')),
        )
      return _ok(id=api_id)
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"数据库操作失败: {str(e)}", id=None)

  # 批量写入 API 数据到 DB
  @_ensure_open(
    default=_fail(BIZ_UNKNOWN_ERROR, "批量插入失败", affected_count=0))
  def batch_insert_api(self, records: List[ApiRecord]) -> BatchOperationResult:
    """
    批量插入 API 数据，写入后触发 PASSIVE checkpoint

    不判断 id 是否重复，全部走 INSERT。重复数据的判断由应用层自行处理。
    id 统一用 generate_uuid 生成，字段缺失时用 API_INSERT_DEFAULTS 兜底，params 做 JSON 格式化。
    返回成功状态和影响的记录数。
    """
    if not records:
      return _fail(BIZ_DATA_EMPTY, "数据为空", affected_count=0)

    insert_sql = 'INSERT INTO api_data (id, type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator, group_id, capture_session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    insert_data = []
    # 插入行 id 列表，顺序与入参 records 一致（调用方按位置回填 key→id 索引）
    insert_ids: List[str] = []
    for r in records:
      api_id = generate_uuid()
      data = {**DATABASE.API_INSERT_DEFAULTS, **r}
      data['id'] = api_id
      data['params'] = JsonFormat.format_json_string(data['params'])
      data['response_variant_ids'] = _normalize_response_variant_ids(data.get('response_variant_ids'))
      data['enabled'] = _normalize_enabled(data.get('enabled'))
      # 校验 method 和 request_content_type
      if data['method'] not in VALID_HTTP_METHODS:
        return _fail(BIZ_PARAM_INVALID, f"不支持的 HTTP 方法: {data['method']}，仅支持 {VALID_HTTP_METHODS}", affected_count=0)
      if data['request_content_type'] not in VALID_REQUEST_CONTENT_TYPES:
        return _fail(BIZ_PARAM_INVALID, f"不支持的 request_content_type: {data['request_content_type']}，仅支持 {VALID_REQUEST_CONTENT_TYPES}", affected_count=0)
      # GET 请求固定 request_content_type 为 NONE
      if data['method'] == 'GET':
        data['request_content_type'] = 'NONE'
      insert_ids.append(api_id)
      insert_data.append(
        (api_id, data['type'], data['url'], data['method'], data['params'], data['response'],
         data['response_variant_ids'], data['enabled'], data.get('timeout', 0),
         data.get('request_content_type', 'NONE'), data.get('operator', ''), data.get('group_id', ''),
         data.get('capture_session_id', '')))

    try:
      with self._transaction() as conn:
        conn.executemany(insert_sql, insert_data)
      DB_LOGGER.info(f'MockDB batch_insert_api 写入 {len(records)} 条')
      return _ok(affected_count=len(insert_data), ids=insert_ids)
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"批量插入失败: {str(e)}", affected_count=0)
    finally:
      try:
        self._wal_checkpoint_passive()
      except Exception as e:
        DB_LOGGER.error(f'MockDB batch_insert_api checkpoint 失败: {e}')

  # 批量更新 api_data 行的 response（micro-batch 同 key 重复命中覆盖写），返回未命中 id 列表
  @_ensure_open(
    default=_fail(BIZ_UNKNOWN_ERROR, "批量更新失败", affected_count=0))
  def batch_update_api_response(self, updates: List[ApiResponseUpdate]) -> BatchOperationResult:
    """
    按 id 批量更新 response + updated_at，其余字段一律不动

    抓包去重 key 由 url/method/params/content_type 组成，同 key 重复命中唯一变量是
    响应体，故只写 response；enabled/timeout/operator/变体绑定等用户配置不受影响，
    capture_session_id 作为创建属性保持不变。
    返回 missing_ids：目标行已被外部删除（如用户在抓包中删行）的 id 列表，
    供调用方做死信标记。
    """
    if not updates:
      return _fail(BIZ_DATA_EMPTY, "数据为空", affected_count=0)

    update_sql = "UPDATE api_data SET response=?, updated_at=strftime('%Y-%m-%d %H:%M:%f', 'now', 'localtime') WHERE id=?"
    update_data = [(u['response'], u['id']) for u in updates]
    update_ids = [u['id'] for u in updates]

    try:
      with self._transaction() as conn:
        conn.executemany(update_sql, update_data)
        # 差集求未命中 id：executemany 无法逐条取 rowcount，统一回查存在性
        placeholders = ','.join('?' * len(update_ids))
        existing_ids = {
          row[0]
          for row in conn.execute(
            f'SELECT id FROM api_data WHERE id IN ({placeholders})', update_ids).fetchall()
        }
      missing_ids = [uid for uid in update_ids if uid not in existing_ids]
      hit_count = len(update_ids) - len(missing_ids)
      DB_LOGGER.info(f'MockDB batch_update_api_response 更新 {hit_count} 条，未命中 {len(missing_ids)} 条')
      return _ok(affected_count=hit_count, missing_ids=missing_ids)
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"批量更新失败: {str(e)}", affected_count=0)
    finally:
      try:
        self._wal_checkpoint_passive()
      except Exception as e:
        DB_LOGGER.error(f'MockDB batch_update_api_response checkpoint 失败: {e}')

  # 查询 api 数据列表
  @_ensure_open(default=[])
  def get_api_list(
      self,
      query: Optional[ApiQuery] = None,
      reverse: bool = False,
  ) -> List[ApiData]:
    """查询 API 数据列表，支持 ApiQuery 全部筛选条件，按时间正序/倒序排列"""
    if query is None:
      query = ApiQuery()

    order = 'DESC, id DESC' if reverse else 'ASC, id ASC'
    where_sql, sql_params = self._build_api_where(query)
    order_sql = 'ORDER BY created_at {}'.format(order)
    sql = 'SELECT id, type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator, group_id, capture_session_id, created_at, updated_at FROM api_data{} {}'.format(
      where_sql, order_sql)

    with self._lock:
      cursor = self._conn.execute(sql, tuple(sql_params))
      rows = cursor.fetchall()
    result = []
    for row in rows:
      result.append({
        'id': row[0],
        'type': row[1],
        'url': row[2],
        'method': row[3],
        'params': row[4],
        'response': row[5],
        'response_variant_ids': _parse_response_variant_ids(row[6]),
        'enabled': _parse_enabled(row[7]),
        'timeout': row[8],
        'request_content_type': row[9],
        'operator': row[10],
        'group_id': row[11],
        'capture_session_id': row[12],
        'created_at': row[13],
        'updated_at': row[14],
      })
    return result

  def _build_api_where(self, query: ApiQuery) -> tuple:
    """构建 api_data 查询的 WHERE 子句和参数，返回 (where_sql, sql_params)"""
    where_clauses = []
    sql_params: list = []
    api_type = query.get('api_type')
    api_types = query.get('api_types')
    url_like = query.get('url_like')
    params_like = query.get('params_like')
    response_like = query.get('response_like')
    method = query.get('method')
    request_content_type = query.get('request_content_type')
    enabled = query.get('enabled')
    create_start_time = query.get('create_start_time')
    create_end_time = query.get('create_end_time')
    operator = query.get('operator')
    group_id = query.get('group_id')
    capture_session_id = query.get('capture_session_id')
    api_id = query.get('id')
    if api_type is not None:
      where_clauses.append('type = ?')
      sql_params.append(api_type)
    if api_types:
      placeholders = ','.join('?' * len(api_types))
      where_clauses.append(f'type IN ({placeholders})')
      sql_params.extend(api_types)
    if url_like:
      where_clauses.append('url LIKE ?')
      sql_params.append(f'%{url_like}%')
    if params_like:
      where_clauses.append('params LIKE ?')
      sql_params.append(f'%{params_like}%')
    if response_like:
      where_clauses.append('response LIKE ?')
      sql_params.append(f'%{response_like}%')
    if method:
      where_clauses.append('method = ?')
      sql_params.append(method)
    if request_content_type:
      where_clauses.append('request_content_type = ?')
      sql_params.append(request_content_type)
    if enabled is True:
      where_clauses.append('enabled = 1')
    elif enabled is False:
      where_clauses.append('enabled = 0')
    if create_start_time and create_end_time:
      where_clauses.append('datetime(created_at) >= datetime(?)')
      sql_params.append(create_start_time)
      where_clauses.append('datetime(created_at) <= datetime(?)')
      sql_params.append(create_end_time)
    if operator:
      where_clauses.append('operator = ?')
      sql_params.append(operator)
    if group_id:
      where_clauses.append('group_id = ?')
      sql_params.append(group_id)
    if capture_session_id:
      where_clauses.append('capture_session_id = ?')
      sql_params.append(capture_session_id)
    if api_id:
      where_clauses.append('id = ?')
      sql_params.append(api_id)
    where_sql = (' WHERE ' + ' AND '.join(where_clauses)) if where_clauses else ''
    return where_sql, sql_params

  # 分页查询 api 数据列表
  @_ensure_open(default=[])
  def get_api_list_page(
      self,
      query: ApiQuery,
      reverse: bool = False,
      page_num: int = 1,
      page_size: int = 20,
  ) -> List[ApiData]:
    """分页查询 API 数据列表，支持 url/params/response 模糊查询、method 精确查询、created_at 时间区间查询"""
    order = 'DESC, id DESC' if reverse else 'ASC, id ASC'
    offset = (page_num - 1) * page_size

    where_sql, sql_params = self._build_api_where(query)
    order_sql = 'ORDER BY created_at {}'.format(order)
    sql = 'SELECT id, type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator, group_id, capture_session_id, created_at, updated_at FROM api_data{} {} LIMIT ? OFFSET ?'.format(
      where_sql, order_sql)
    sql_params.extend([page_size, offset])

    with self._lock:
      cursor = self._conn.execute(sql, tuple(sql_params))
      rows = cursor.fetchall()
    result = []
    for row in rows:
      result.append({
        'id': row[0],
        'type': row[1],
        'url': row[2],
        'method': row[3],
        'params': row[4],
        'response': row[5],
        'response_variant_ids': _parse_response_variant_ids(row[6]),
        'enabled': _parse_enabled(row[7]),
        'timeout': row[8],
        'request_content_type': row[9],
        'operator': row[10],
        'group_id': row[11],
        'capture_session_id': row[12],
        'created_at': row[13],
        'updated_at': row[14],
      })
    return result

  # 查询 api 数据总数
  @_ensure_open(default=0)
  def get_api_count(self, query: ApiQuery) -> int:
    """查询 API 数据总数，支持 url/params/response 模糊查询、method 精确查询、created_at 时间区间查询"""
    where_sql, sql_params = self._build_api_where(query)
    sql = f'SELECT COUNT(*) FROM api_data{where_sql}'
    with self._lock:
      return self._conn.execute(sql, tuple(sql_params)).fetchone()[0]

  # 按 id 查询单条 api 数据详情（含变体列表）
  @_ensure_open(default=None)
  def get_api_detail(self, api_id: str) -> Optional[ApiDataDetail]:
    """获取单条 API 数据详情，关联查询其 response 变体列表，不存在时返回 None"""
    if not api_id:
      return None
    with self._lock:
      row = self._conn.execute(
        'SELECT id, type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator, group_id, capture_session_id, created_at, updated_at FROM api_data WHERE id=?',
        (api_id,),
      ).fetchone()
    if row is None:
      return None

    # 通过 hook 获取变体列表，具体实现由宿主类（MockDB）注入
    response_variants = self._fetch_variants(api_id)

    result: ApiDataDetail = {
      'id': row[0],
      'type': row[1],
      'url': row[2],
      'method': row[3],
      'params': row[4],
      'response': row[5],
      'response_variant_ids': _parse_response_variant_ids(row[6]),
      'response_variants': response_variants,
      'enabled': _parse_enabled(row[7]),
      'timeout': row[8],
      'request_content_type': row[9],
      'operator': row[10],
      'group_id': row[11],
      'capture_session_id': row[12],
      'created_at': row[13],
      'updated_at': row[14],
    }

    return result

  # 按 id 更新 api 数据（字段级合并）
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, "更新失败"))
  def update_api(self, record: ApiRecord) -> OperationResult:
    """
    按 id 更新 API 数据，字段级合并

    前端只传修改的字段时旧值保留，记录不存在时返回 {"status_code": -30001, "status_msg": "记录不存在"}。
    成功返回 {"status_code": 0, "status_msg": "成功"}。
    """
    api_id = record.get('id')
    if not api_id:
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: id")

    # 1. 事务外查询旧记录，不存在则直接返回，避免空事务
    with self._lock:
      row = self._conn.execute(
        'SELECT type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator FROM api_data WHERE id=?',
        (api_id,),
      ).fetchone()
    if row is None:
      return _fail(BIZ_DATA_NOT_FOUND, f"记录不存在: {api_id}")

    try:
      with self._transaction() as conn:
        # 2. 字段级合并：record 中非空字段覆盖旧值，id 仅作 WHERE 条件不参与合并
        #    type 为创建来源类型、group_id 为测试组归属、capture_session_id 为抓包会话归属，
        #    均创建后不可变更，同样排除不参与合并
        old = {
          'type': row[0],
          'url': row[1],
          'method': row[2],
          'params': row[3],
          'response': row[4],
          'response_variant_ids': row[5],
          'enabled': row[6],
          'timeout': row[7],
          'request_content_type': row[8],
          'operator': row[9],
        }
        merged = {**old, **{k: v for k, v in record.items() if k not in ('id', 'type', 'group_id', 'capture_session_id') and v is not None}}
        merged['params'] = JsonFormat.format_json_string(merged['params'])
        merged['response_variant_ids'] = _normalize_response_variant_ids(merged.get('response_variant_ids'))
        merged['enabled'] = _normalize_enabled(merged.get('enabled'))

        # 校验合并后的 method 和 request_content_type
        if merged['method'] not in VALID_HTTP_METHODS:
          return _fail(BIZ_PARAM_INVALID, f"不支持的 HTTP 方法: {merged['method']}，仅支持 {VALID_HTTP_METHODS}")
        if merged['request_content_type'] not in VALID_REQUEST_CONTENT_TYPES:
          return _fail(BIZ_PARAM_INVALID, f"不支持的 request_content_type: {merged['request_content_type']}，仅支持 {VALID_REQUEST_CONTENT_TYPES}")
        # GET 请求固定 request_content_type 为 NONE
        if merged['method'] == 'GET':
          merged['request_content_type'] = 'NONE'

        # 3. 写入合并后的完整记录（type 不参与更新，保持创建时的值）
        cursor = conn.execute(
          '''UPDATE api_data
             SET url=?,
                 method=?,
                 params=?,
                 response=?,
                 response_variant_ids=?,
                 enabled=?,
                 timeout=?,
                 request_content_type=?,
                 operator=?,
                 updated_at=strftime('%Y-%m-%d %H:%M:%f', 'now', 'localtime')
             WHERE id = ?''',
          (merged['url'], merged['method'],
           merged['params'], merged['response'], merged['response_variant_ids'], merged['enabled'],
           merged.get('timeout', 0), merged.get('request_content_type', 'NONE'), merged.get('operator', ''), api_id),
        )
        if cursor.rowcount == 0:
          return _fail(BIZ_DATA_NOT_FOUND, f"记录不存在: {api_id}")
        return _ok()
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"数据库操作失败: {str(e)}")

  # 重新排序 api_data 绑定的 response_variant_ids
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, "排序失败"))
  def reorder_response_variant_ids(self, api_data_id: str, variant_ids: List[str]) -> OperationResult:
    """
    重新排序 api_data 的 response_variant_ids，返回是否修改成功

    校验传入的 variant_ids 与当前绑定的 id 列表元素完全一致（仅顺序不同），
    不一致直接返回 {"status_code": -30004, "status_msg": "变体 ID 列表与当前绑定不一致"}。
    成功更新后返回 {"status_code": 0, "status_msg": "成功"}。
    """
    if not api_data_id:
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: api_data_id")

    # 事务外查询当前绑定的 variant_ids
    with self._lock:
      row = self._conn.execute(
        'SELECT response_variant_ids FROM api_data WHERE id=?',
        (api_data_id,),
      ).fetchone()
    if row is None:
      return _fail(BIZ_DATA_NOT_FOUND, f"记录不存在: {api_data_id}")

    current_ids = _parse_response_variant_ids(row[0])

    # 校验：传入的 id 列表与当前绑定的 id 列表元素完全一致（仅顺序不同）
    if len(variant_ids) != len(current_ids) or set(variant_ids) != set(current_ids):
      return _fail(BIZ_CONSTRAINT_VIOLATION, "变体 ID 列表与当前绑定不一致")

    try:
      with self._transaction() as conn:
        conn.execute(
          '''UPDATE api_data
             SET response_variant_ids=?,
                 updated_at=strftime('%Y-%m-%d %H:%M:%f', 'now', 'localtime')
             WHERE id = ?
          ''',
          (_normalize_response_variant_ids(variant_ids), api_data_id),
        )
        return _ok()
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"数据库操作失败: {str(e)}")

  # 按 id 删除 api 数据
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, "删除失败"))
  def delete_api(self, api_id: str) -> OperationResult:
    """按 id 删除 API 数据，同时级联删除其 response 变体，记录不存在时返回 {"status_code": -30001, "status_msg": "记录不存在"}"""
    if not api_id:
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: id")
    try:
      with self._transaction() as conn:
        conn.execute('DELETE FROM api_response_variants WHERE api_data_id=?', (api_id,))
        cursor = conn.execute('DELETE FROM api_data WHERE id=?', (api_id,))
        if cursor.rowcount == 0:
          return _fail(BIZ_DATA_NOT_FOUND, f"记录不存在: {api_id}")
        return _ok()
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"数据库操作失败: {str(e)}")

  # 批量删除 api 数据（按 ApiQuery 筛选条件，与 get_api_list_page 一致）
  @_ensure_open(
    default=_fail(BIZ_UNKNOWN_ERROR, "批量删除失败", affected_count=0))
  def batch_delete_api(self, query: ApiQuery) -> BatchOperationResult:
    """
    批量删除 API 数据，筛选条件与 get_api_list_page 完全一致

    支持 api_type 精确匹配、url/params/response 模糊查询、method 精确查询、created_at 时间区间查询。
    没有任何筛选条件时拒绝执行（防止全表删除），返回失败状态。
    删除成功（含 0 条匹配）返回成功状态和影响的记录数。
    """
    where_sql, sql_params = self._build_api_where(query)
    if not where_sql:
      DB_LOGGER.warning('MockDB batch_delete_api 拒绝执行：未提供有效筛选条件')
      return _fail(BIZ_PARAM_MISSING, "未提供有效筛选条件，拒绝执行", affected_count=0)

    try:
      with self._transaction() as conn:
        # 先查出要删除的 api_data id，再级联删除其变体
        rows = conn.execute(f'SELECT id FROM api_data{where_sql}', tuple(sql_params)).fetchall()
        api_ids = [row[0] for row in rows]
        if api_ids:
          placeholders = ','.join('?' * len(api_ids))
          conn.execute(f'DELETE FROM api_response_variants WHERE api_data_id IN ({placeholders})', api_ids)
        cursor = conn.execute(f'DELETE FROM api_data{where_sql}', tuple(sql_params))
      DB_LOGGER.info(f'MockDB batch_delete_api 删除 {cursor.rowcount} 条')
      return _ok(affected_count=cursor.rowcount)
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"批量删除失败: {str(e)}", affected_count=0)

  # 复制一条 API 数据（不含变体），副本 type 和 operator 取当前操作者值，enabled 固定禁用
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, "复制失败", id=None))
  def copy_api(
      self,
      api_id: str,
      operator: str = '',
      api_type: str = 'USER',
  ) -> OperationResultWithOptionalId:
    """复制一条 API 数据（不含变体），副本 type 和 operator 取当前操作者值，enabled 固定禁用。

    - 源数据不变
    - 副本 enabled 固定为 False（默认不启用），不复制源数据的启用状态
    - 副本 response_variant_ids 重置为 '[]'（不复制变体绑定，变体属于源 API）
    - 副本 type 和 operator 用传入的当前操作者值，不继承源数据

    api_id: 源 API 数据 ID
    operator: 当前操作者（如 'USER' / 'MCP'），作为副本的 operator 值
    api_type: 当前操作者身份（如 'USER' / 'MCP'），作为副本的 type 值（创建后不可变更）

    返回：成功返回 {"id": "新API_ID", "status_code": 0, "status_msg": "成功"}，失败返回 {"id": None, "status_code": 具体错误码, "status_msg": "具体错误信息"}
    """
    if not api_id:
      return _fail(BIZ_PARAM_MISSING, "缺少必填参数: api_id", id=None)

    with self._lock:
      # 只取需要复制的业务字段，不取 type/operator/enabled（副本用当前操作者值，enabled 固定禁用）
      row = self._conn.execute(
        'SELECT url, method, params, response, timeout, request_content_type FROM api_data WHERE id=?',
        (api_id,),
      ).fetchone()
    if row is None:
      return _fail(BIZ_DATA_NOT_FOUND, f"源 API 数据不存在: {api_id}", id=None)

    url, method, params, response, timeout, request_content_type = row
    new_api_id = generate_uuid()

    try:
      with self._transaction() as conn:
        conn.execute(
          'INSERT INTO api_data (id, type, url, method, params, response, response_variant_ids, enabled, timeout, request_content_type, operator, group_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
          (new_api_id, api_type, url, method,
           JsonFormat.format_json_string(params), response, '[]',
           False, timeout, request_content_type, operator, ''),
        )
      return _ok(id=new_api_id)
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"数据库操作失败: {str(e)}", id=None)
