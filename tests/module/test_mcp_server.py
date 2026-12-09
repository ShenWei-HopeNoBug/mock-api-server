# -*- coding: utf-8 -*-
"""module/mcp_server.py 的 agent 引导面（get_mock_guide / instructions / requires_restart）单测"""
import os

import pytest

import app_env
from config.enum.BIZ_CODE import BIZ_SUCCESS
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


class TestInstructions:
  def test_instructions_injected(self):
    server = McpServer(mock_server_port=5123)
    instructions = server.mcp.instructions
    assert instructions
    assert 'Mock-Server-Device-Id' in instructions
    assert 'CRUD_GUIDE' in instructions
    assert 'get_mock_guide' in instructions
    assert '127.0.0.1:5123/api/' in instructions

  def test_instructions_constant(self):
    assert '只读' in MCP_SERVER_INSTRUCTIONS
