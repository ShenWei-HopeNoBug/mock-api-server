# -*- coding: utf-8 -*-
import sqlite3
import threading
from typing import Callable, ContextManager, List

from app_types.db_types import BatchOperationResult, StaticData
from config.enum.BIZ_CODE import (
  BIZ_DATA_EMPTY,
  BIZ_DB_ERROR,
  BIZ_UNKNOWN_ERROR,
)
from lib.logger_lib import DB_LOGGER
from lib.utils_lib import generate_uuid

from .utils import _ensure_open, _fail, _ok


class StaticDataMixin:
  """
  static_data 表的数据访问 Mixin

  提供 static_data 表的 CRUD 操作，依赖宿主类提供 _conn / _lock / _transaction 等基础设施。
  需与 BaseSQLiteDB 组合使用。
  """

  # 基础设施属性声明（由宿主类 BaseSQLiteDB 提供，此处仅用于 IDE 类型提示）
  _conn: sqlite3.Connection
  _lock: threading.Lock
  _closed: bool
  _transaction: Callable[[], ContextManager[sqlite3.Connection]]
  _column_exists: Callable[[str, str], bool]
  _wal_checkpoint_passive: Callable[[], None]

  def _migrate_static(self, from_version: int, to_version: int) -> None:
    """static_data 表的 schema 版本迁移，逐版本升级"""
    if from_version < 3 <= to_version:
      # v2 → v3: 删除未使用的 idx_static_url 索引
      self._conn.execute('DROP INDEX IF EXISTS idx_static_url')
      DB_LOGGER.info('StaticDataMixin schema 迁移: v2 → v3, 删除未使用的 idx_static_url 索引')
    if from_version < 4 <= to_version:
      # v3 → v4: static_data 新增 operator 字段
      if not self._column_exists('static_data', 'operator'):
        self._conn.execute("ALTER TABLE static_data ADD COLUMN operator TEXT NOT NULL DEFAULT ''")
      DB_LOGGER.info('StaticDataMixin schema 迁移: v3 → v4, static_data 新增 operator 字段')
    if from_version < 7 <= to_version:
      # v6 → v7: static_data 新增 capture_session_id 字段（抓包会话溯源，仅抓包写入行有值）
      if not self._column_exists('static_data', 'capture_session_id'):
        self._conn.execute("ALTER TABLE static_data ADD COLUMN capture_session_id TEXT NOT NULL DEFAULT ''")
      DB_LOGGER.info('StaticDataMixin schema 迁移: v6 → v7, static_data 新增 capture_session_id 字段')

  # 批量写静态资源到 DB
  @_ensure_open(default=_fail(BIZ_UNKNOWN_ERROR, "批量插入失败", affected_count=0))
  def batch_insert_static(self, urls: List[str], capture_session_id: str = '') -> BatchOperationResult:
    """
    批量写入静态资源 URL，写入后触发 PASSIVE checkpoint

    纯 INSERT 不去重，id 统一用 generate_uuid 生成。
    返回成功状态、实际插入的记录数与插入行 id 列表（顺序与入参一致）。
    """
    if not urls:
      return _fail(BIZ_DATA_EMPTY, "数据为空", affected_count=0)

    insert_sql = 'INSERT INTO static_data (id, url, type, operator, capture_session_id) VALUES (?, ?, ?, ?, ?)'
    insert_data = []
    # 插入行 id 列表，顺序与入参一致（调用方按位置回填 key→id 索引）
    insert_ids: List[str] = []
    for url in urls:
      if not url or not url.strip():
        continue
      static_id = generate_uuid()
      insert_ids.append(static_id)
      insert_data.append((static_id, url, 'MITMPROXY', '', capture_session_id))

    try:
      with self._transaction() as conn:
        conn.executemany(insert_sql, insert_data)
      DB_LOGGER.info(f'MockDB batch_insert_static 写入 {len(insert_data)}/{len(urls)} 条')
      return _ok(affected_count=len(insert_data), ids=insert_ids)
    except Exception as e:
      return _fail(BIZ_DB_ERROR, f"批量插入失败: {str(e)}", affected_count=0)
    finally:
      try:
        self._wal_checkpoint_passive()
      except Exception as e:
        DB_LOGGER.error(f'MockDB batch_insert_static checkpoint 失败: {e}')

  # 查静态资源列表
  @_ensure_open(default=[])
  def get_static_list(self, reverse: bool = False) -> List[StaticData]:
    """查询全部静态资源列表，可按时间正序/倒序排列"""
    order = 'DESC, url DESC' if reverse else 'ASC, url ASC'
    sql = f'SELECT id, url, type, operator, capture_session_id, created_at, updated_at FROM static_data ORDER BY created_at {order}'
    with self._lock:
      cursor = self._conn.execute(sql)
      rows = cursor.fetchall()
    result = []
    for row in rows:
      result.append({
        'id': row[0],
        'url': row[1],
        'type': row[2],
        'operator': row[3],
        'capture_session_id': row[4],
        'created_at': row[5],
        'updated_at': row[6],
      })
    return result
