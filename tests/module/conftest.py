# -*- coding: utf-8 -*-
from typing import Optional

import pytest
from mitmproxy import http
from mitmproxy.test import tflow


@pytest.fixture()
def make_flow():
  """构造真 HTTPFlow 的工厂：按需定制 method/url/请求体/响应；resp_body=None 模拟无响应"""
  def _make(
      url: str,
      method: str = 'GET',
      req_headers: Optional[dict] = None,
      req_content: bytes = b'',
      resp_body: Optional[bytes] = b'{}',
      resp_headers: Optional[dict] = None,
  ) -> http.HTTPFlow:
    flow = tflow.tflow()
    flow.request = http.Request.make(method, url, content=req_content, headers=req_headers or {})
    flow.response = None if resp_body is None else http.Response.make(
      200, resp_body, resp_headers or {'Content-Type': 'application/json'})
    return flow
  return _make
