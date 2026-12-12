# -*- coding: utf-8 -*-
"""module/mcp_server.py 的 agent 引导面（get_mock_guide / instructions / requires_restart）单测"""
import os

import pytest

import app_env
from config.enum.BIZ_CODE import BIZ_SUCCESS
from lib.db import MockDBCache
from module.mcp_server import (
  MCP_SERVER_INSTRUCTIONS,
  McpServer,
  _jsonish_str,
  _mcp_result,
  _normalize_guide_topic,
  _parse_guide_frontmatter,
  _scan_guide_docs,
)

DOCS_REL = './appServer/static/docs/mcp'

DOC_A = '''---
name: mock-alpha
description: 第一篇 alpha doc
---

> readonly

# Alpha
'''
DOC_B = '''---
name: mock-beta
description: second beta doc
---
# Beta
'''


@pytest.fixture()
def docs_dir(tmp_path, monkeypatch):
  """tmp_path 下造假 docs 目录并 chdir（docs_root 依赖 cwd 口径）；返回目录 Path"""
  target = tmp_path / 'appServer' / 'static' / 'docs' / 'mcp'
  target.mkdir(parents=True)
  (target / 'ALPHA.md').write_text(DOC_A, encoding='utf-8')
  (target / 'BETA.md').write_text(DOC_B, encoding='utf-8')
  monkeypatch.chdir(tmp_path)
  return target


class TestGuideFrontmatter:
  def test_parse_normal(self):
    meta = _parse_guide_frontmatter(DOC_A)
    assert meta == {'name': 'mock-alpha', 'description': '第一篇 alpha doc'}

  def test_parse_no_fence(self):
    assert _parse_guide_frontmatter('# no frontmatter\n') == {}

  def test_parse_extra_keys_ignored(self):
    meta = _parse_guide_frontmatter('---\nname: x\nother: y\ndescription: z\n---\n')
    assert meta == {'name': 'x', 'description': 'z'}

  def test_parse_unclosed_fence(self):
    meta = _parse_guide_frontmatter('---\nname: x\n# body without closing')
    assert meta == {'name': 'x'}


class TestNormalizeTopic:
  @pytest.mark.parametrize('raw,expected', [
    ('match-mechanism', 'MATCH_MECHANISM'),
    ('Match_Mechanism.md', 'MATCH_MECHANISM'),
    ('  variants  ', 'VARIANTS'),
    ('INDEX', 'INDEX'),
  ])
  def test_normalize(self, raw, expected):
    assert _normalize_guide_topic(raw) == expected


class TestScanGuideDocs:
  def test_scan_listing(self, docs_dir):
    # 混入非 md 文件与子目录，只收 *.md
    (docs_dir / 'NOTE.txt').write_text('x', encoding='utf-8')
    (docs_dir / 'subdir').mkdir()
    docs = _scan_guide_docs(str(docs_dir))
    assert [d['topic'] for d in docs] == ['ALPHA', 'BETA']
    assert docs[0]['name'] == 'mock-alpha'
    assert docs[0]['description'] == '第一篇 alpha doc'
    assert docs[0]['file_path'] == os.path.abspath(docs_dir / 'ALPHA.md')

  def test_scan_missing_dir(self, tmp_path):
    assert _scan_guide_docs(str(tmp_path / 'nonexistent')) is None

  def test_scan_no_frontmatter_fallback(self, docs_dir):
    (docs_dir / 'GAMMA.md').write_text('# plain\n', encoding='utf-8')
    docs = _scan_guide_docs(str(docs_dir))
    gamma = [d for d in docs if d['topic'] == 'GAMMA'][0]
    assert gamma['name'] == 'GAMMA'
    assert gamma['description'] == ''


class TestGetMockGuide:
  def _server(self, **kwargs) -> McpServer:
    return McpServer(app_server_port=5051, **kwargs)

  def test_index(self, docs_dir):
    server = self._server()
    result = server._get_mock_guide()
    assert result['success'] is True
    assert result['docs_readonly'] is True
    assert result['version'] == app_env.VERSION
    assert result['base_url'] == 'http://127.0.0.1:5051/static/docs/mcp'
    topics = {t['topic']: t for t in result['topics']}
    assert set(topics) == {'ALPHA', 'BETA'}
    assert topics['ALPHA']['url'].endswith('/ALPHA.md')
    assert topics['ALPHA']['file_path'].endswith('ALPHA.md')

  def test_topic_content(self, docs_dir):
    server = self._server()
    result = server._get_mock_guide('alpha')
    assert result['success'] is True
    assert result['topic'] == 'ALPHA'
    assert result['content'].startswith('---')
    assert '# Alpha' in result['content']
    assert result['url'] == 'http://127.0.0.1:5051/static/docs/mcp/ALPHA.md'

  def test_topic_normalize(self, docs_dir):
    server = self._server()
    assert server._get_mock_guide('Beta.md')['success'] is True
    assert server._get_mock_guide('beta')['topic'] == 'BETA'

  def test_unknown_topic(self, docs_dir):
    result = self._server()._get_mock_guide('nonexistent')
    assert result['success'] is False
    assert set(result['available_topics']) == {'ALPHA', 'BETA'}

  def test_path_traversal_rejected(self, docs_dir, tmp_path):
    # 目录外存在同名文件也不可经 ../ 取到
    (tmp_path / 'appServer' / 'static' / 'docs' / 'OUTSIDE.md').write_text('x', encoding='utf-8')
    result = self._server()._get_mock_guide('../OUTSIDE')
    assert result['success'] is False
    assert 'content' not in result

  def test_missing_docs_dir(self, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = self._server()._get_mock_guide()
    assert result['success'] is False
    assert 'docs directory not found' in result['error']
    assert result['expected_path'].endswith(os.path.join('docs', 'mcp'))


class TestMcpResult:
  def test_success_derived_and_restart_flag(self):
    result = _mcp_result({'status_code': BIZ_SUCCESS})
    assert result['success'] is True
    assert result['requires_restart'] is True

  def test_failure_derived(self):
    result = _mcp_result({'status_code': -1, 'status_msg': 'x'})
    assert result['success'] is False
    assert result['requires_restart'] is True

  def test_non_result_passthrough_keeps_flag(self):
    result = _mcp_result({'foo': 'bar'})
    assert result['foo'] == 'bar'
    assert result['requires_restart'] is True


class TestJsonishStr:
  """_jsonish_str 归一化：dict/list 还原 JSON 字符串，str/None 透传"""

  def test_str_passthrough(self):
    assert _jsonish_str('{"a":1}') == '{"a":1}'

  def test_dict_to_json_string(self):
    assert _jsonish_str({'a': 1}) == '{"a": 1}'

  def test_list_to_json_string(self):
    assert _jsonish_str([1, 2]) == '[1, 2]'

  def test_none_passthrough(self):
    assert _jsonish_str(None) is None


class TestJsonValueArgs:
  """SDK pre_parse_json 边界回归：非 str 注解字段收到的 JSON 形字符串会被
  预解析成 dict/list 再校验（Optional[str] 声明会因 input_type=dict 被拒）；
  JsonValue 注解保证字符串与对象两种输入都通过参数校验"""

  @staticmethod
  def _validate(tool_name: str, args: dict) -> dict:
    tool = McpServer().mcp._tool_manager.get_tool(tool_name)
    return tool.fn_metadata.validate_arguments(args)

  def test_update_mock_api_response_json_string(self):
    # 复现历史 bug：JSON 字符串经 pre_parse 成 dict，校验不得再失败
    out = self._validate('update_mock_api', {'api_id': 'x', 'response': '{"a": 1}'})
    assert out['response'] == {'a': 1}

  def test_update_mock_api_response_dict(self):
    out = self._validate('update_mock_api', {'api_id': 'x', 'response': {'a': 1}})
    assert out['response'] == {'a': 1}

  def test_update_mock_api_params_json_string(self):
    out = self._validate('update_mock_api', {'api_id': 'x', 'params': '{"p": "1"}'})
    assert out['params'] == {'p': '1'}

  def test_update_response_variant_response_json_string(self):
    out = self._validate('update_response_variant', {'variant_id': 'v', 'response': '{"ok": true}'})
    assert out['response'] == {'ok': True}

  def test_create_mock_api_dict_params(self):
    out = self._validate('create_mock_api', {'url': 'u', 'method': 'GET', 'params': {'p': '1'}})
    assert out['params'] == {'p': '1'}

  def test_create_response_variant_response_dict(self):
    out = self._validate('create_response_variant', {'api_id': 'x', 'response': {'e': 1}})
    assert out['response'] == {'e': 1}

  def test_list_mock_apis_response_like_json_string(self):
    out = self._validate('list_mock_apis', {'response_like': '{"code": 0}'})
    assert out['response_like'] == {'code': 0}

  def test_plain_str_fields_unaffected(self):
    # 纯字符串字段不受 pre_parse 影响：普通字符串原样通过
    out = self._validate('update_mock_api', {'api_id': 'x', 'response': 'plain text'})
    assert out['response'] == 'plain text'


@pytest.fixture()
def tool(tmp_work_dir):
  """tool.fn 直调入口：McpServer 挂 tmp_work_dir 真实 DB；teardown 清类级缓存避免串库"""
  server = McpServer(work_dir=tmp_work_dir, mcp_log=False)
  yield lambda name: server.mcp._tool_manager.get_tool(name).fn
  MockDBCache.close_all()


class TestTestGroupTools:
  """测试组 MCP 工具面：tool.fn + 真实 SQLite 集成测试"""

  def test_group_crud_lifecycle(self, tool):
    r = tool('create_test_group')(name='回归组')
    assert r['success'] is True and r['requires_restart'] is True
    gid = r['id']

    detail = tool('get_test_group')(group_id=gid)
    assert detail['name'] == '回归组' and detail['enabled'] is False and detail['items'] == []

    listed = tool('list_test_groups')(name_like='回归')
    assert listed['total'] == 1 and listed['list'][0]['item_count'] == 0

    assert tool('update_test_group')(group_id=gid, name='回归组v2')['success'] is True
    assert tool('get_test_group')(group_id=gid)['name'] == '回归组v2'

    assert tool('delete_test_group')(group_id=gid)['success'] is True
    assert tool('get_test_group')(group_id=gid) is None

  def test_enable_atomic_takeover_and_disable(self, tool):
    g1 = tool('create_test_group')(name='g1')['id']
    g2 = tool('create_test_group')(name='g2')['id']
    assert tool('enable_test_group')(group_id=g1)['success'] is True
    assert tool('get_enabled_test_group')()['id'] == g1
    # 原子顶替：全局唯一 enabled=1
    assert tool('enable_test_group')(group_id=g2)['success'] is True
    assert tool('get_enabled_test_group')()['id'] == g2
    assert sum(1 for g in tool('list_test_groups')()['list'] if g['enabled']) == 1
    assert tool('disable_test_group')()['success'] is True
    assert tool('get_enabled_test_group')() is None

  def test_enable_missing_group_fails(self, tool):
    assert tool('enable_test_group')(group_id='missing')['success'] is False

  def test_copy_api_to_test_group_with_variants(self, tool):
    api = tool('create_mock_api')(url='/src', method='GET', response='{"a":1}')
    tool('create_response_variant')(api_id=api['id'], response='{"v":1}')
    gid = tool('create_test_group')(name='g')['id']

    r = tool('copy_api_to_test_group')(api_id=api['id'], group_id=gid)
    assert r['success'] is True and r['id']
    item = tool('get_test_group')(group_id=gid)['items'][0]
    assert item['type'] == 'TEST_GROUP' and item['group_id'] == gid and item['enabled'] is True
    assert len(item['response_variant_ids']) == 1  # 变体随拷且重建绑定（新 id）

  def test_copy_missing_source_or_group_fails(self, tool):
    gid = tool('create_test_group')(name='g')['id']
    assert tool('copy_api_to_test_group')(api_id='missing', group_id=gid)['success'] is False
    api = tool('create_mock_api')(url='/src', method='GET')['id']
    assert tool('copy_api_to_test_group')(api_id=api, group_id='missing')['success'] is False

  def test_create_mock_api_into_group_and_dangling_rejected(self, tool):
    gid = tool('create_test_group')(name='g')['id']
    r = tool('create_mock_api')(url='/in-group', method='GET', group_id=gid)
    assert r['success'] is True
    detail = tool('get_api_detail')(api_id=r['id'])
    assert detail['type'] == 'TEST_GROUP' and detail['group_id'] == gid
    # 悬空组 ID 拒绝（孤儿行防回归锚点）
    r2 = tool('create_mock_api')(url='/orphan', method='GET', group_id='missing')
    assert r2['success'] is False and r2['id'] is None

  def test_list_mock_apis_test_group_filters(self, tool):
    gid = tool('create_test_group')(name='g')['id']
    tool('create_mock_api')(url='/in-group', method='GET', group_id=gid)
    tool('create_mock_api')(url='/base', method='GET')
    # 默认白名单不漏 TEST_GROUP
    assert all(i['type'] != 'TEST_GROUP' for i in tool('list_mock_apis')()['list'])
    grp = tool('list_mock_apis')(api_type='TEST_GROUP', group_id=gid)
    assert grp['total'] == 1 and grp['list'][0]['url'] == '/in-group'

  def test_delete_test_group_cascades_items_and_variants(self, tool):
    gid = tool('create_test_group')(name='g')['id']
    api = tool('create_mock_api')(url='/x', method='GET', group_id=gid)['id']
    vid = tool('create_response_variant')(api_id=api, response='{}')['id']
    assert tool('delete_test_group')(group_id=gid)['success'] is True
    assert tool('get_api_detail')(api_id=api) is None
    assert tool('get_variant_by_id')(variant_id=vid) is None

  def test_group_item_via_existing_tools(self, tool):
    gid = tool('create_test_group')(name='g')['id']
    api = tool('create_mock_api')(url='/gi', method='GET', group_id=gid)['id']
    assert tool('update_mock_api')(api_id=api, response='{"n":1}')['success'] is True
    assert tool('get_api_detail')(api_id=api)['response'] == '{"n":1}'
    assert tool('delete_mock_api')(api_id=api)['success'] is True
    assert tool('get_api_detail')(api_id=api) is None


class TestInstructions:
  def test_instructions_injected(self):
    server = McpServer(mock_server_port=5123)
    instructions = server.mcp.instructions
    assert instructions
    assert 'Mock-Server-Device-Id' in instructions
    assert 'CRUD_GUIDE' in instructions
    assert 'get_mock_guide' in instructions
    assert 'list_mock_assets' in instructions
    assert '127.0.0.1:5123/api/' in instructions
    # 透传语义与空库 grounding 指引（空库防逆向 exe 场景）
    assert '透传' in instructions
    assert '空库' in instructions
    assert '信封' in instructions

  def test_instructions_constant(self):
    assert '只读' in MCP_SERVER_INSTRUCTIONS


class TestListMockAssets:
  """list_mock_assets：work_dir/static 顶层文件分页清单 + host 双口径"""

  @staticmethod
  def _populate(static_dir, mtimes=None) -> None:
    static_dir.mkdir(parents=True)
    (static_dir / 'b.png').write_bytes(b'png')
    (static_dir / 'a.mp4').write_bytes(b'mp4')
    (static_dir / 'c.txt').write_text('x', encoding='utf-8')
    (static_dir / '.hidden').write_text('x', encoding='utf-8')
    sub = static_dir / 'sub'
    sub.mkdir()
    (sub / 'nested.png').write_bytes(b'nested')
    if mtimes:
      for name, ts in mtimes.items():
        os.utime(static_dir / name, (ts, ts))

  def test_basic_listing(self, tool, tmp_path):
    static_dir = tmp_path / 'static'
    # 显式控制 mtime 断言倒序：b.png 最新、a.mp4 居中、c.txt 最旧
    self._populate(static_dir, mtimes={'b.png': 3000, 'a.mp4': 2000, 'c.txt': 1000})

    r = tool('list_mock_assets')()
    assert r['static_dir'] == str(static_dir)
    assert r['total'] == 3 and r['has_more'] is False
    assert r['page_num'] == 1 and r['page_size'] == 50
    assert [f['file_name'] for f in r['files']] == ['b.png', 'a.mp4', 'c.txt']
    by_name = {f['file_name']: f for f in r['files']}
    assert by_name['a.mp4']['kind'] == 'video' and by_name['a.mp4']['ext'] == '.mp4'
    assert by_name['b.png']['kind'] == 'image' and by_name['b.png']['size'] == 3
    assert by_name['c.txt']['kind'] == 'other'
    # 隐藏文件与子目录文件均不列出（serve 端 basename 语义服务不到）
    assert '.hidden' not in by_name and 'nested.png' not in by_name
    assert r['usage_hint']

  def test_host_default_and_lan(self, tool, tmp_path):
    self._populate(tmp_path / 'static')
    r = tool('list_mock_assets')()
    assert r['base_url'] == 'http://127.0.0.1:5000/static'
    assert all(f['url'].startswith(r['base_url']) for f in r['files'])
    assert r['lan_base_url'].startswith('http://') and r['lan_base_url'].endswith(':5000/static')
    assert '127.0.0.1' not in r['lan_base_url']

    r_lan = tool('list_mock_assets')(use_lan_ip=True)
    assert r_lan['base_url'] == r_lan['lan_base_url']
    assert all(f['url'].startswith(r_lan['lan_base_url']) for f in r_lan['files'])

  def test_kind_filter(self, tool, tmp_path):
    self._populate(tmp_path / 'static')
    assert [f['file_name'] for f in tool('list_mock_assets')(kind='image')['files']] == ['b.png']
    assert [f['file_name'] for f in tool('list_mock_assets')(kind='video')['files']] == ['a.mp4']
    assert [f['file_name'] for f in tool('list_mock_assets')(kind='other')['files']] == ['c.txt']

  def test_name_like_filter(self, tool, tmp_path):
    static_dir = tmp_path / 'static'
    static_dir.mkdir()
    (static_dir / 'Banner.PNG').write_bytes(b'x')
    (static_dir / 'logo.png').write_bytes(b'x')
    # 排序主键 mtime 倒序：钉死同值走 file_name 兜底，消 Windows mtime 时间片抖动
    for name in ('Banner.PNG', 'logo.png'):
      os.utime(static_dir / name, (1000000000, 1000000000))
    # 大小写不敏感子串过滤
    assert [f['file_name'] for f in tool('list_mock_assets')(name_like='banner')['files']] == ['Banner.PNG']
    assert [f['file_name'] for f in tool('list_mock_assets')(name_like='.PNG')['files']] == ['Banner.PNG', 'logo.png']
    assert tool('list_mock_assets')(name_like='zzz')['total'] == 0

  def test_pagination(self, tool, tmp_path):
    static_dir = tmp_path / 'static'
    static_dir.mkdir()
    for i in range(5):
      p = static_dir / f'f{i}.png'
      p.write_bytes(b'x')
      os.utime(p, (1000 + i, 1000 + i))

    p1 = tool('list_mock_assets')(page_size=2)
    assert p1['total'] == 5 and p1['has_more'] is True
    assert [f['file_name'] for f in p1['files']] == ['f4.png', 'f3.png']
    p2 = tool('list_mock_assets')(page_size=2, page_num=2)
    assert [f['file_name'] for f in p2['files']] == ['f2.png', 'f1.png'] and p2['has_more'] is True
    p3 = tool('list_mock_assets')(page_size=2, page_num=3)
    assert [f['file_name'] for f in p3['files']] == ['f0.png'] and p3['has_more'] is False
    # 越界页码：空页不报错
    p9 = tool('list_mock_assets')(page_num=9)
    assert p9['files'] == [] and p9['has_more'] is False

  def test_pagination_clamp(self, tool, tmp_path):
    self._populate(tmp_path / 'static')
    r = tool('list_mock_assets')(page_num=0, page_size=999)
    assert r['page_num'] == 1 and r['page_size'] == 200
    r = tool('list_mock_assets')(page_size=0)
    assert r['page_size'] == 1

  def test_empty_dir(self, tool, tmp_path):
    (tmp_path / 'static').mkdir()
    r = tool('list_mock_assets')()
    assert r['files'] == [] and r['total'] == 0 and r['has_more'] is False
    assert r['static_dir'].endswith('static') and r['usage_hint']

  def test_missing_dir(self, tool, tmp_work_dir):
    r = tool('list_mock_assets')()
    assert r['files'] == [] and r['total'] == 0 and r['has_more'] is False
