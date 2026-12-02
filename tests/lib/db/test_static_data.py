# -*- coding: utf-8 -*-
from config.enum.BIZ_CODE import BIZ_SUCCESS


def test_batch_insert_static_returns_ids(mock_db):
  r = mock_db.batch_insert_static(['https://a.com/x.js', 'https://a.com/y.png'])
  assert r['status_code'] == BIZ_SUCCESS
  assert r['affected_count'] == 2
  assert len(r['ids']) == 2
  rows = mock_db.get_static_list()
  assert [row['id'] for row in rows] == r['ids']


def test_batch_insert_static_session_id(mock_db):
  mock_db.batch_insert_static(['https://a.com/x.js'], capture_session_id='sess-s')
  row = mock_db.get_static_list()[0]
  assert row['capture_session_id'] == 'sess-s'


def test_batch_insert_static_default_session_empty(mock_db):
  # 非抓包来源/缺省调用：capture_session_id 默认空串
  mock_db.batch_insert_static(['https://a.com/x.js'])
  assert mock_db.get_static_list()[0]['capture_session_id'] == ''


def test_batch_insert_static_skips_blank_urls(mock_db):
  # 空 url 被跳过：ids 与实际插入行一一对应
  r = mock_db.batch_insert_static(['https://a.com/x.js', '', '  '])
  assert r['affected_count'] == 1
  assert len(r['ids']) == 1
