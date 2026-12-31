# -*- coding: utf-8 -*-
import datetime
import json
import queue
import re
import time
from multiprocessing.queues import Queue
from typing import Any, Dict, List, Optional, Tuple

from mitmproxy import http

from app_types.mitmproxy_types import (
  CaptureEventPayload,
  CapturePhase,
  CaptureRule,
)
from lib import mitmproxy_lib
from lib.capture.constants import PAYLOAD_TRUNC_LIMIT
from lib.capture.rules import match_capture_rule
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import JsonFormat, create_md5

# 敏感键名黑名单（子串匹配、大小写不敏感）：键名命中即掩码其值为 '***'
# 覆盖密码/令牌/密钥/凭据头/会话凭据；结构保留（键在值脱），agent 仍知字段存在
SENSITIVE_KEY_PATTERN = re.compile(
    r'password|passwd|pwd|token|secret|cookie|authorization|session', re.IGNORECASE)
# 敏感键值对兜底正则（非良构 JSON 走此）：兼容 k=v 与 "k":v 两种形态，
# 键名命中黑名单（可带引号/点/连字符）时值段替换 '***'
_SENSITIVE_FORM_PATTERN = re.compile(
    r'(?i)(["\']?[\w.-]*(?:password|passwd|pwd|token|secret|cookie|authorization|session)'
    r'[\w.-]*["\']?\s*[=:]\s*["\']?)[^&\s;"\',}\]]*')


# 敏感字段脱敏：JSON 形态解析后按键名黑名单递归掩码；非 JSON 按 k=v / "k":v 形态正则掩码（B1）
def mask_sensitive(text: str) -> str:
  if not text:
    return text
  stripped = text.strip()
  if stripped.startswith('{') or stripped.startswith('['):
    try:
      return json.dumps(_mask_sensitive_data(json.loads(stripped)), ensure_ascii=False)
    except (json.JSONDecodeError, TypeError, RecursionError):
      pass  # 非良构 JSON 落 form 形态兜底
  return _SENSITIVE_FORM_PATTERN.sub(r'\1***', text)


# 递归掩码：dict 键名命中黑名单值置 '***'（该子树不再递归），其余值递归；list 逐项递归
def _mask_sensitive_data(data: Any) -> Any:
  if isinstance(data, dict):
    return {
      k: '***' if SENSITIVE_KEY_PATTERN.search(k) else _mask_sensitive_data(v)
      for k, v in data.items()
    }
  if isinstance(data, list):
    return [_mask_sensitive_data(item) for item in data]
  return data


# 触发规则消费者：订阅 RESPONSE 事件，规则命中后向事件 queue 发事件包
#
# 与两 recorder 消费者正交：零 DB 接触，只产事件 dict。
# cooldown 抑制在内存：按 (rule_code, dedupe_key) 记 last_emit_at，
# 窗口内重复命中只计数不 emit（suppressed_count 并入下次 emit 载荷带出）；
# flush() 以最近一次命中 payload 补发残余 suppressed，会话尾巴计数不丢。
class RuleMatchConsumer:
  def __init__(
      self,
      rules: List[CaptureRule],
      event_queue: Optional[Queue] = None,
      session_id: str = '',
  ) -> None:
    # 启用规则集（enabled=False 不进评估循环）
    self.rules: List[CaptureRule] = [r for r in rules if r.get('enabled', True)]
    # 事件出进程的 mp.Queue（None 时 emit 静默跳过）
    self.event_queue: Optional[Queue] = event_queue
    # 抓包会话 id（载荷溯源字段）
    self.session_id: str = session_id
    # (rule_code, dedupe_key) → 上次 emit 时间戳（monotonic）
    self.last_emit_at: Dict[Tuple[str, str], float] = {}
    # (rule_code, dedupe_key) → 窗口内被压制的最近一次命中 payload（累计 suppressed_count 记在载荷内）
    self.suppressed_payloads: Dict[Tuple[str, str], CaptureEventPayload] = {}
    # queue 满丢弃计数（节流告警用）
    self.dropped_count: int = 0

  # 处理 flow 事件（仅消费 RESPONSE 阶段，无响应不触发）
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    if phase is not CapturePhase.RESPONSE or flow.response is None:
      return

    url: str = flow.request.url
    method: str = flow.request.method
    status_code: int = flow.response.status_code

    hit_rules = [r for r in self.rules if match_capture_rule(r, method, url, status_code)]
    if not hit_rules:
      return

    # 命中才提取 params/响应摘要，省每 flow 无谓开销
    params: str = mitmproxy_lib.extract_request_params(flow)
    resp_excerpt, resp_md5, resp_size = self._response_digest(flow)

    now = time.monotonic()
    for rule in hit_rules:
      payload: CaptureEventPayload = self._build_payload(
        rule, method, url, status_code, params, resp_excerpt, resp_md5, resp_size)
      key = (rule.get('code', ''), payload['dedupe_key'])
      in_window = (
        self._cooldown_of(rule) > 0
        and key in self.last_emit_at
        and now - self.last_emit_at[key] < self._cooldown_of(rule)
      )
      if in_window:
        # 窗口内重复命中：计数并入待发载荷（suppressed_count 累计含自身），保留最新载荷
        backlog = self.suppressed_payloads.get(key)
        payload['suppressed_count'] = (backlog or {}).get('suppressed_count', 0) + 1
        self.suppressed_payloads[key] = payload
        continue
      # 窗口外 emit：计数带出窗口内积压
      backlog = self.suppressed_payloads.pop(key, None)
      payload['suppressed_count'] = (backlog or {}).get('suppressed_count', 0)
      self._emit(key, payload)

  # 收尾：残余 suppressed 以最近一次命中 payload 补 emit（计数不丢）
  def flush(self) -> None:
    for key, payload in self.suppressed_payloads.items():
      self._emit(key, payload)
    self.suppressed_payloads.clear()

  # 事件入队（fire-and-forget）：满即丢 + 节流告警；None queue 静默跳过
  def _emit(self, key: Tuple[str, str], payload: CaptureEventPayload) -> None:
    if self.event_queue is None:
      return
    try:
      self.event_queue.put_nowait(payload)
      self.last_emit_at[key] = time.monotonic()
    except queue.Full:
      self.dropped_count += 1
      # 节流告警：首次及每满百次丢弃打一次，防刷日志
      if self.dropped_count == 1 or self.dropped_count % 100 == 0:
        CATCH_LOGGER.warning('watch 事件队列已满，丢弃命中事件（累计 {}）'.format(self.dropped_count))

  # 构造事件载荷（dedupe_key 含 rule_code 防跨规则折叠；params 排序对齐 build_response_cache_keys 思路）
  def _build_payload(
      self,
      rule: CaptureRule,
      method: str,
      url: str,
      status_code: int,
      params: str,
      resp_excerpt: str,
      resp_md5: str,
      resp_size: int,
  ) -> CaptureEventPayload:
    rule_code = rule.get('code', '')
    dedupe_key = create_md5('{}-{}-{}-{}'.format(
      rule_code, method, url, JsonFormat.format_and_sort_json_string(params or '{}')))
    event = rule.get('event') or {}
    return {
      'event_type': event.get('type', ''),
      'rule_code': rule_code,
      'rule_name': rule.get('name', ''),
      'description': event.get('description', ''),
      'type_description': event.get('type_description', ''),
      'session_id': self.session_id,
      'method': method,
      'url': url,
      'status_code': status_code,
      'dedupe_key': dedupe_key,
      'params_trunc': mask_sensitive(params or '')[:PAYLOAD_TRUNC_LIMIT],
      'resp_md5': resp_md5,
      'resp_size': resp_size,
      'resp_excerpt': mask_sensitive(resp_excerpt)[:PAYLOAD_TRUNC_LIMIT],
      'suppressed_count': 0,
      'hit_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
    }

  # 响应摘要：md5/size 全量；excerpt 仅文本类响应截断，二进制留空
  @staticmethod
  def _response_digest(flow: http.HTTPFlow) -> Tuple[str, str, int]:
    resp = flow.response
    if resp is None:
      return '', '', 0
    content: bytes = resp.raw_content or b''
    resp_md5 = create_md5(content)
    resp_size = len(content)
    content_type = (resp.headers.get('Content-Type') or '').lower()
    textish = any(t in content_type for t in ('json', 'text', 'xml', 'html', 'javascript', 'urlencoded'))
    excerpt = (resp.get_text() or '')[:PAYLOAD_TRUNC_LIMIT] if textish else ''
    return excerpt, resp_md5, resp_size

  # 规则 cooldown 窗口（秒），缺失/非法回落 0 = 不抑制
  @staticmethod
  def _cooldown_of(rule: CaptureRule) -> float:
    raw = (rule.get('dispatch') or {}).get('cooldown_seconds', 0)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
      return float(raw)
    return 0.0
