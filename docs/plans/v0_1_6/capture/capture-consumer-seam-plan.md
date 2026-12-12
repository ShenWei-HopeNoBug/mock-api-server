# 抓包录制管线消费者缝重构方案

> 来源讨论：[CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION §7 架构重构——事件溯源式传感器](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md)
> 范围定位：该方向「三步走」的第 1 步——抽消费者缝（纯重构，行为零变化）
> 范围收敛：保留 `done()` 结束后统一写库逻辑；micro-batch 增量入库、规则消费者 + 投递层不在本次范围，后续单独立项

## 1. 背景与目标

`RequestRecorder` 是单体 mitmproxy addon：钩子内同时承担过滤判断、参数提取、内存攒批、静态资源检查、终止批量入库五类职责。本次改造把它拆成「传感层 + 消费者」结构：

- addon 壳只负责 mitmproxy 生命周期钩子、停止信号门控、消费者装配；
- 录制（API 记录）与静态资源录制各自成为消费者，订阅 flow 事件；
- `done()` 归位为「全部消费者 flush → 关库」的收尾编排。

目标收益：为后续增量入库（第 2 步）与规则消费者（第 3 步）提供干净挂点；消费者脱离 mitmproxy 运行时可单测。

非目标：

- 不改变任何可观察行为（过滤条件、去重语义、入库时机、日志、配置来源均不变）；
- 不引入 pub/sub 框架、消息总线；
- 不动 `asyncio_mitmproxy_server.py` / `qt_win` / `lib` / 配置文件 / 前端。

## 2. 现状与目标结构

### 2.1 现状职责清单（`module/request_catch.py`，228 行）

| 成员 | 职责 |
|---|---|
| `__init__` / `init` | 建 `MockDB`、持 `response_cache_dict`/`static_cache_dict`、`create_work_files` + `load_mitmproxy_config`（一次性读 `include_path`/`static_include_path`） |
| `running()` | 置 `ready_event`，通知父进程就绪 |
| `request(flow)` | stop 门控 → `__check_and_save_static`（`is_file_request` + `is_url_match(static_include_path)` → `save_static_to_cache`） |
| `response(flow)` | stop 门控 → `__check_response`（response 非空 + 非文件 + `include_path` + `application/json`）→ 按 content-type/method 提取 params → 组 `ApiRecord` → `save_response_to_cache` |
| `done()` | 提取全部 records → `batch_insert_api` → 清缓存；提取 urls → `batch_insert_static` → 清缓存；`mock_db.close()` |
| `__check_stop_signal` | `stop_event` 置位后不再保存（`mitmproxy_stop_signal` 标记），关闭职责归外部轮询任务 |

### 2.2 目标结构

```
mitmproxy 子进程
  RequestRecorder（addon 壳，module/request_catch.py）
    ├─ 生命周期钩子：running / request / response / done
    ├─ stop 门控：__check_stop_signal 命中则不派发（语义同现状）
    └─ FlowDispatcher（module/capture_consumers.py）
         dispatch(phase, flow) 顺序派发 + 单消费者异常隔离
         flush_all() 按注册序收尾
           ├─ ApiRecordConsumer    订阅 RESPONSE → 过滤 → params 提取 → response_cache_dict
           │                       flush → batch_insert_api + 清缓存
           └─ StaticAssetConsumer  订阅 REQUEST  → 过滤 → static_cache_dict
                                   flush → batch_insert_static + 清缓存
```

## 3. 详细设计

### 3.1 事件形态：`(phase, flow)` 传引用，不做归一化快照

- 事件 = `CapturePhase` 枚举 + `http.HTTPFlow` 引用，零拷贝、零额外提取；
- 关键理由：`flow.response.get_text()` 现状只在过滤命中后执行——若事件层对全量 flow 做归一化提取，静态资源/大二进制等非目标流量也付提取成本，属净亏；消费者「先过滤后提取」保住现状成本曲线；
- 消费者按 phase 自行短路（`ApiRecordConsumer` 只认 `RESPONSE`，`StaticAssetConsumer` 只认 `REQUEST`）；
- 可测试性由 `mitmproxy.test.tflow.tflow()` 构造真 `HTTPFlow` 兑现（已验证 mitmproxy 12.2.3 可用），不依赖事件本身是 dict。

```python
class CapturePhase(Enum):
  REQUEST = 'request'
  RESPONSE = 'response'
```

### 3.2 FlowDispatcher

- 持 `consumers: List[CaptureConsumer]`，注册序即派发序/flush 序；
- `dispatch(phase, flow)`：逐消费者 `handle(phase, flow)`，单消费者异常 `try/except` 隔离 + `CATCH_LOGGER.exception` 记堆栈，不拖死事件源与其他消费者；
- `flush_all()`：逐消费者 `flush()`，同样逐隔离（一个 flush 失败不跳过其余）；
- 命名跟随 `lib/bridge_lib.py` 的 `BridgeDispatcher` 先例。

### 3.3 消费者协议

```python
class CaptureConsumer(Protocol):
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None: ...
  def flush(self) -> None: ...
```

### 3.4 ApiRecordConsumer

- 依赖注入：`mock_db`（与壳共享同一实例）、`include_path`；
- `handle`：非 `RESPONSE` 直接返回；其后搬迁 `__check_response` 三项过滤 + params 提取 + 组 `ApiRecord` + `save_response_to_cache`（`lib/mitmproxy_lib` 原样复用，去重键算法不动）；
- `flush`：搬迁 `done()` 前段原逻辑——提取全部 records → `batch_insert_api`（空列表照调，行为一致）→ 清缓存，「正在保存抓包数据，共 N 条」日志文案保持。

### 3.5 StaticAssetConsumer

- 依赖注入：`mock_db`、`static_include_path`；
- `handle`：非 `REQUEST` 直接返回；搬迁 `__check_and_save_static`；
- `flush`：搬迁 `done()` 中段原逻辑——提取 urls → `batch_insert_static` → 清缓存，日志文案保持。

### 3.6 壳（瘦身后的 RequestRecorder）

| 保留项 | 说明 |
|---|---|
| `__init__` / `init` | `create_work_files` + `load_mitmproxy_config` 时机不变；建 `MockDB` → 注入两个消费者 → 建 `FlowDispatcher`（注册序 `[ApiRecordConsumer, StaticAssetConsumer]`，保住 `done()` 内先 API 后静态的日志/写库顺序） |
| `running()` | 原样 |
| `request(flow)` | `__check_stop_signal` → `dispatcher.dispatch(REQUEST, flow)` |
| `response(flow)` | `__check_stop_signal` → `dispatcher.dispatch(RESPONSE, flow)` |
| `done()` | `'mitmproxy done!'` 日志 → `dispatcher.flush_all()` → `mock_db.close()` |
| `__check_stop_signal` / `mitmproxy_stop_signal` / `mitmproxy_master` | 原样 |

### 3.7 顺序与并发

mitmproxy addon 钩子在同一 event loop 串行触发，`dispatch` 顺序同步调用，无并发模型变化；不新增线程/任务。

### 3.8 文件归置

- 新增 `module/capture_consumers.py`：`CapturePhase` + `CaptureConsumer` Protocol + `FlowDispatcher` + `ApiRecordConsumer` + `StaticAssetConsumer`（约 200 行内）；消费者只服务 mitmproxy 子进程录制管线，与 `request_catch` 同域放 `module/`，`lib/` 侧通用工具不动；
- `module/request_catch.py` 瘦身为壳（约 120 行）；
- 不新增 `app_types` 文件：`CapturePhase` 为 Enum 非 TypedDict，且类型仅本域内部使用。

### 3.9 相对现状的新增行为（仅两处，均 additive）

| 点 | 现状 | 改后 |
|---|---|---|
| 消费者异常 | 上抛给 mitmproxy | `dispatch`/`flush_all` try/except 隔离记日志，其他消费者照常——不改 happy path |
| `include_path`/`static_include_path` 存放 | 壳成员 | 壳仍持有（配置加载落点不变），消费者构造时注入——仍是 init 一次性加载，热更语义不变 |

### 3.10 目标代码定稿

两文件完整代码草稿见文末「附录 A」，为实施权威参照；`request_catch.py` 净减重为「钩子 + 门控 + 装配 + 收尾编排」，过滤/提取/攒批/双缓冲 dict 及对应 import 全部迁入消费者。

### 3.11 为后续步骤留的挂点（不在本次工作量）

- 第 2 步 micro-batch：`ApiRecordConsumer.flush` 改为可被「计数/时间阈值」周期调用，`done()` 退化为终 flush；届时需处理去重缓存与已入库行的 UPDATE 语义（讨论 §7 评审已识别，届时单独设计）；
- 第 3 步规则消费者：`RuleMatchConsumer` 订阅 `RESPONSE` 命中后 `mp.Queue` 出队到主进程，投递层全在主进程（红线：子进程不做网络 I/O）。

## 4. 行为保持清单（验收基线）

| # | 行为 | 校验方式 |
|---|---|---|
| 1 | `include_path`/`static_include_path` 来源 `mitmproxy_config.json`、init 一次性加载 | 单测 + 代码审查 |
| 2 | `request()` 仅静态资源检查、`response()` 仅 API 检查 | 单测 |
| 3 | API 过滤三项：response 非空 + 非文件 + `include_path` 命中 + `application/json` | 单测过滤矩阵 |
| 4 | params 提取：GET query / POST form-urlencoded / json / multipart，键序排序去重 | 单测逐分支 |
| 5 | 去重语义：`search_key`/`md5_key` 算法不变，同 key 后到覆盖先到 | 单测 |
| 6 | `done()`：先 API 后静态、日志文案、`close()` 收尾、空表照调批量接口 | 单测 + 手工回归 |
| 7 | `stop_event` 置位后不再保存任何数据 | 单测 |
| 8 | `running()` 置 `ready_event` | 现有启动链路回归 |

## 5. 影响面

| 文件 | 变更 | 说明 |
|---|---|---|
| `module/request_catch.py` | 重写为壳 | mitmproxy addon 契约（钩子方法名）不变 |
| `module/capture_consumers.py` | 新增 | phase + 协议 + 派发器 + 两消费者 |
| `tests/module/test_capture_consumers.py` | 新增 | 消费者单测（`tflow` 造 flow） |
| `tests/module/test_request_catch.py` | 新增 | 壳层 stop 门控 / `done()` 编排 |
| `module/asyncio_mitmproxy_server.py` | 不变 | 仍 `RequestRecorder` 单一 addon |
| `qt_win/`、`lib/`、`config/`、前端仓 | 不变 | 零契约影响、零 UI 影响 |
| `mitmproxy_config.json`、DB schema | 不变 | 无配置/表结构变化 |

进程/线程边界、WAL 写入方、IPC 通道全部不动——本步无跨进程改动。

## 6. 测试方案

### 6.1 测试基建

- `tflow.tflow()` 构造真 `http.HTTPFlow`，`http.Request.make`/`http.Response.make` 定制请求与响应（已验证）；
- `MockDB` 用 `tmp_work_dir` 真 sqlite（参考 `tests/conftest.py` 的 `mock_db` fixture；注意 `MockDBCache` 类级缓存 teardown 需 `close_all`）；
- 壳层测试直接 `RequestRecorder(work_dir=tmp_path)`——`create_work_files` 对空目录自供给默认 `mitmproxy_config.json` + `mock.db`；
- flow 工厂与 fixture 定稿见「附录 B」。

### 6.2 用例矩阵

| 目标 | 用例 |
|---|---|
| `ApiRecordConsumer.handle` | json+include 命中→入缓存；非 json 过滤；文件请求过滤；include miss；response=None；GET/POST 各 content-type params 提取；同 key 两次→覆盖去重；REQUEST phase 忽略 |
| `ApiRecordConsumer.flush` | 缓存→`batch_insert_api` 落库可查、缓存清空；空缓存行为与现状一致 |
| `StaticAssetConsumer` | 文件+static_include 命中→入缓存；非文件跳过；RESPONSE phase 忽略；flush 落 `batch_insert_static` |
| `FlowDispatcher` | phase 路由；消费者异常隔离（一个抛错其余照常）；flush 按注册序 |
| 壳 | stop_event 置位→request/response 不派发；done→两消费者 flush 顺序 + `close()` |

### 6.3 手工回归

启动抓包 → 浏览器过一条 `include_path` 命中的 JSON API + 一条静态资源 → 停止抓包 → 数据管理列表出现记录、静态资源入库；全程日志与现版一致。

## 7. 实施步骤

1. 新增 `module/capture_consumers.py`；
2. 重写 `module/request_catch.py` 为壳；
3. 新增 `tests/module/` 两个测试文件；
4. `uv run ruff check .` 归零 + `uv run pytest` 全绿 + 手工回归；
5. 单 commit 交付（重构与测试同提交）。

## 8. 风险与回滚

| 风险 | 评估与对策 |
|---|---|
| 行为漂移 | 验收基线 §4 逐条对；消费者逻辑为逐行搬迁非重写；单测过滤矩阵兜底 |
| `done()` 编排顺序 | 注册序固定 `[api, static]`，flush 逐隔离不改顺序 |
| 异常隔离属新增行为 | 仅 additive：`dispatch`/`flush_all` 的 try/except 不改变 happy path，异常路径比现状（异常上抛至 mitmproxy）更稳 |
| 回滚 | 单 commit，`git revert` 即回 |

## 9. 关联文档

- [CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md) —— §7 方向判定、§8 三步走
- [multiprocess-logging-queue-plan](../v0_1_5/logging/multiprocess-logging-queue-plan.md) —— `mp.Queue` 跨进程先例（第 3 步复用）

## 附录 A：目标代码定稿

### A.1 `module/capture_consumers.py`（新增）

```python
# -*- coding: utf-8 -*-
from enum import Enum
from typing import Dict, List, Optional, Protocol, Union

from mitmproxy import http

from app_types.db_types import ApiRecord
from app_types.mitmproxy_types import (
  ResponseCacheDict,
  StaticCacheDict,
  StaticRecord,
)
from lib import mitmproxy_lib
from lib.db import MockDB
from lib.logger_lib import CATCH_LOGGER
from lib.utils_lib import (
  JsonFormat,
  get_multipart_dict,
  get_request_content_type,
  is_file_request,
  is_url_match,
)


# 抓包事件阶段：标记 flow 事件来自哪个 mitmproxy 钩子
class CapturePhase(Enum):
  REQUEST = 'request'
  RESPONSE = 'response'


# 抓包事件消费者协议：handle 消费 flow 事件，flush 收尾入库
class CaptureConsumer(Protocol):
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None: ...
  def flush(self) -> None: ...


# flow 事件顺序派发器：逐消费者调用，单消费者异常隔离不拖死事件源
class FlowDispatcher:
  def __init__(self, consumers: List[CaptureConsumer]) -> None:
    self.consumers: List[CaptureConsumer] = consumers

  # 向全部消费者派发 flow 事件
  def dispatch(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    for consumer in self.consumers:
      try:
        consumer.handle(phase, flow)
      except Exception:
        CATCH_LOGGER.exception('抓包消费者处理事件异常：{}'.format(type(consumer).__name__))

  # 按注册序触发全部消费者收尾入库
  def flush_all(self) -> None:
    for consumer in self.consumers:
      try:
        consumer.flush()
      except Exception:
        CATCH_LOGGER.exception('抓包消费者收尾入库异常：{}'.format(type(consumer).__name__))


# API 抓包记录消费者：订阅 RESPONSE 事件，过滤命中后内存攒批，flush 统一入库
class ApiRecordConsumer:
  def __init__(self, mock_db: MockDB, include_path: Union[str, List[str]] = '') -> None:
    self.mock_db: MockDB = mock_db
    # 抓包包含的 path（正则字符串或正则字符串列表）
    self.include_path: Union[str, List[str]] = include_path
    # 抓包缓存数据 dict，结构: {search_key: {md5_key: ApiRecord, ...}, ...}
    self.response_cache_dict: ResponseCacheDict = {}

  # 处理 flow 事件（仅消费 RESPONSE 阶段，其余忽略）
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    if phase is not CapturePhase.RESPONSE:
      return

    url: str = flow.request.url
    # 请求检查
    if not self.__check_response(flow.request, flow.response):
      CATCH_LOGGER.debug('不满足抓取条件：{}'.format(url))
      return

    # 请求链接
    method: str = flow.request.method

    # 请求参数，统一用 json string
    params: str = '{}'

    # 根据请求的 content-type 提取参数，统一转为 json string
    raw_content_type: str = (flow.request.headers.get('content-type') or '').lower()
    if method == 'POST':
      # 表单提交：键值对形式，直接转 dict
      if 'application/x-www-form-urlencoded' in raw_content_type:
        params = JsonFormat.dumps(dict(flow.request.urlencoded_form or {}))
      # JSON 请求体：原始文本可能是非标准 JSON，format_json_string 做容错格式化
      elif 'application/json' in raw_content_type:
        params_json: str = flow.request.get_text() or '{}'
        params = JsonFormat.format_json_string(params_json)
      # 文件上传：multipart 内可能含文件字段，get_multipart_dict 对 file 传参做特殊处理（提取文件名等）
      elif 'multipart/form-data' in raw_content_type:
        CATCH_LOGGER.debug('content-type 为 multipart/form-data，针对内部的 file 传参作特殊处理：\n{}'.format(url))
        multipart_dict: Dict[str, str] = get_multipart_dict(flow.request.multipart_form)
        params = JsonFormat.dumps(multipart_dict)
      # 其他 POST content-type（如 text/plain、application/xml 等）不提取参数，保持默认空对象
    elif method == 'GET':
      # GET 请求参数在 query string 中，直接转 dict
      params = JsonFormat.dumps(dict(flow.request.query.copy()))

    # 响应内容，统一用 json string
    # __check_response 已确保 flow.response 非空
    response: str = '{}' if not flow.response else flow.response.get_text() or '{}'

    request_content_type = get_request_content_type(raw_content_type, method)

    record: ApiRecord = {
      "type": "MITMPROXY",
      "url": url,
      "method": method,
      "request_content_type": request_content_type,
      "params": params,
      "response": response,
    }

    mitmproxy_lib.save_response_to_cache(record, self.response_cache_dict)

  # 收尾：提取全部抓包记录批量入库并清空缓存（原 done() 前段）
  def flush(self) -> None:
    # 从 response_cache_dict 提取全部抓包记录
    # 缓冲结构: {search_key: {md5_key: ApiRecord, ...}, ...}
    records: List[ApiRecord] = []
    for response_data in self.response_cache_dict.values():
      for record in response_data.values():
        records.append(record)

    CATCH_LOGGER.info('----> 正在保存抓包数据，共 {} 条'.format(len(records)))
    self.mock_db.batch_insert_api(records)
    self.response_cache_dict = {}

  # 检查请求是否需要被抓取保存
  def __check_response(self, request: http.Request, response: Optional[http.Response]) -> bool:
    # response 为空，跳过
    if response is None:
      return False

    # 请求链接
    url: str = request.url

    # 排除文件类型的请求
    if is_file_request(url):
      return False

    # 需要包含的请求
    if not is_url_match(url, self.include_path):
      return False

    response_content_type: str = response.headers.get('Content-Type') or ''
    # 忽略 json 以外的响应内容
    if 'application/json' not in response_content_type.lower():
      return False

    return True


# 静态资源录制消费者：订阅 REQUEST 事件，命中后内存攒批，flush 统一入库
class StaticAssetConsumer:
  def __init__(self, mock_db: MockDB, static_include_path: Optional[List[str]] = None) -> None:
    self.mock_db: MockDB = mock_db
    # 静态资源包含的 path（正则字符串列表）
    self.static_include_path: List[str] = static_include_path or []
    # 抓取静态资源缓存数据 dict，结构: {md5_key: StaticRecord, ...}
    self.static_cache_dict: StaticCacheDict = {}

  # 处理 flow 事件（仅消费 REQUEST 阶段，其余忽略）
  def handle(self, phase: CapturePhase, flow: http.HTTPFlow) -> None:
    if phase is not CapturePhase.REQUEST:
      return

    url: str = flow.request.url
    # 非文件请求，跳过
    if not is_file_request(url):
      return

    # 检测链接内容是否符合配置
    if not is_url_match(url, self.static_include_path):
      return

    record: StaticRecord = {
      "type": "MITMPROXY",
      "url": url,
    }
    mitmproxy_lib.save_static_to_cache(record, self.static_cache_dict)

  # 收尾：提取全部静态资源 URL 批量入库并清空缓存（原 done() 中段）
  def flush(self) -> None:
    urls: List[str] = [record.get('url', '') for record in self.static_cache_dict.values()]
    CATCH_LOGGER.info('----> 正在保存静态资源数据，共 {} 条'.format(len(urls)))
    self.mock_db.batch_insert_static(urls)
    self.static_cache_dict = {}
```

### A.2 `module/request_catch.py`（重写为壳）

```python
# -*- coding: utf-8 -*-
import json
import os
from multiprocessing.synchronize import Event as EventType
from typing import List, Optional, Union

from mitmproxy import http
from mitmproxy.tools.dump import DumpMaster

from app_types.mitmproxy_types import MitmproxyConfig
from config.work_file import (
  DB_DATA_PATH,
  MITMPROXY_CONFIG_PATH,
)
from lib.db import MockDB
from lib.logger_lib import CATCH_LOGGER
from lib.work_file_lib import create_work_files
from module.capture_consumers import (
  ApiRecordConsumer,
  CaptureConsumer,
  CapturePhase,
  FlowDispatcher,
  StaticAssetConsumer,
)


# 抓包 addon 壳：mitmproxy 生命周期钩子 + 停止信号门控 + 消费者装配与收尾编排
class RequestRecorder:
  def __init__(
      self,
      work_dir: str = '.',
      ready_event: Optional[EventType] = None,
      stop_event: Optional[EventType] = None
  ):
    # 工作目录
    self.work_dir: str = work_dir
    # SQLite 数据库路径
    self.db_path: str = f'{work_dir}{DB_DATA_PATH}'
    # MockDB 实例（注入全部消费者共享）
    self.mock_db: MockDB = MockDB(self.db_path)
    # 抓包服务 master 实例
    self.mitmproxy_master: Optional[DumpMaster] = None
    # 就绪信号 Event（跨进程，running 钩子触发后通知父进程服务已启动完毕）
    self.ready_event: Optional[EventType] = ready_event
    # 停止信号 Event（跨进程，由外部轮询任务负责触发 master.shutdown）
    self.stop_event: Optional[EventType] = stop_event
    # 抓包结束标记
    self.mitmproxy_stop_signal: bool = False
    # 抓包包含的 path（正则字符串或正则字符串列表）
    self.include_path: Union[str, List[str]] = ''
    # 静态资源包含的 path（正则字符串列表）
    self.static_include_path: List[str] = []
    # flow 事件派发器（init 装配消费者）
    self.dispatcher: Optional[FlowDispatcher] = None

    # -------------------
    # 初始化
    # -------------------
    self.init()

  def init(self) -> None:
    # 检查工作目录文件完整性
    create_work_files(self.work_dir)
    # 加载抓包配置
    self.load_mitmproxy_config()
    # 装配消费者：注册序即派发/收尾序（先 API 后静态，保持原 done() 顺序）
    consumers: List[CaptureConsumer] = [
      ApiRecordConsumer(mock_db=self.mock_db, include_path=self.include_path),
      StaticAssetConsumer(mock_db=self.mock_db, static_include_path=self.static_include_path),
    ]
    self.dispatcher = FlowDispatcher(consumers)

  # mitmproxy 代理服务完全启动后触发，通知父进程服务已就绪
  def running(self) -> None:
    if self.ready_event is not None:
      self.ready_event.set()

  # 加载抓包配置
  def load_mitmproxy_config(self) -> None:
    # 抓包配置文件路径
    mitmproxy_config_path: str = os.path.abspath(r'{}{}'.format(self.work_dir, MITMPROXY_CONFIG_PATH))
    with open(mitmproxy_config_path, 'r', encoding='utf-8') as fl:
      mitmproxy_config: MitmproxyConfig = json.loads(fl.read())
      self.include_path = mitmproxy_config.get('include_path', '')
      self.static_include_path = mitmproxy_config.get('static_include_path', [])

  # 接口请求
  def request(self, flow: http.HTTPFlow) -> None:
    # 读取全局停止信号，收到信号后不再保存任何数据
    if self.__check_stop_signal():
      return
    self.dispatcher.dispatch(CapturePhase.REQUEST, flow)

  # 接口返回
  def response(self, flow: http.HTTPFlow) -> None:
    # 读取全局停止信号，收到信号后不再保存任何数据
    if self.__check_stop_signal():
      return
    self.dispatcher.dispatch(CapturePhase.RESPONSE, flow)

  # 抓包结束
  def done(self) -> None:
    CATCH_LOGGER.info('mitmproxy done!')
    # 全部消费者收尾入库（注册序：先 API 后静态）
    self.dispatcher.flush_all()
    # 批量写入完成后关闭连接，触发 SQLite 自动 checkpoint 将 -wal 合并回主库
    # mitmproxy 进程为"用完即关"，运行期间不再访问 DB
    self.mock_db.close()

  # 检查停止信号，收到信号后不再保存任何数据（关闭职责由轮询任务负责）
  def __check_stop_signal(self) -> bool:
    if self.stop_event is not None and self.stop_event.is_set():
      self.mitmproxy_stop_signal = True
      return True
    return False
```

## 附录 B：测试核心件定稿

`tests/module/test_capture_consumers.py` 的 flow 工厂与 fixture：

```python
def make_flow(
    url: str,
    method: str = 'GET',
    req_headers: Optional[dict] = None,
    req_content: bytes = b'',
    resp_body: Optional[bytes] = b'{}',
    resp_headers: Optional[dict] = None,
) -> http.HTTPFlow:
  """tflow 造真 HTTPFlow，按需定制 method/url/请求体/响应；resp_body=None 模拟无响应"""
  flow = tflow.tflow()
  flow.request = http.Request.make(method, url, content=req_content, headers=req_headers or {})
  flow.response = None if resp_body is None else http.Response.make(
    200, resp_body, resp_headers or {'Content-Type': 'application/json'})
  return flow


@pytest.fixture()
def api_consumer(tmp_work_dir):
  """真实 MockDB（tmp sqlite）的 ApiRecordConsumer；teardown 清类级缓存防串库"""
  db = MockDBCache.get(tmp_work_dir)
  yield ApiRecordConsumer(mock_db=db, include_path=['api.example.com'])
  MockDBCache.close_all()
```

用例类组织：`TestApiRecordConsumerHandle`（过滤矩阵/params 提取/去重覆盖/phase 忽略）、`TestApiRecordConsumerFlush`、`TestStaticAssetConsumer`、`TestFlowDispatcher`（异常隔离 + flush 顺序）；`tests/module/test_request_catch.py` 壳层三用例：命中 flow 进缓存、`stop_event` 置位后不派发、`done()` 落库且 `mock_db` 关闭。

## 实施记录

- 实施内容：按附录 A 定稿落地 `module/capture_consumers.py`（新增 196 行）+ `module/request_catch.py` 重写为壳（228→117 行）；新增 `tests/module/`（conftest `make_flow` 工厂 + `test_capture_consumers.py` 22 例 + `test_request_catch.py` 7 例）；
- 验证：`ruff check .` 归零；`pytest` 全量 217 passed / 1 skipped（含新增 29 例）；运行时导入链 `asyncio_mitmproxy_server → request_catch` 冒烟通过；
- 与附录的偏离：
  - `make_flow` 工厂由「`test_capture_consumers.py` 内部函数」调整为 `tests/module/conftest.py` 共享 fixture（复用现有 `make_handler` 工厂夹具模式，供两个测试文件共用）；
  - 去重用例修正：初版「GET query 键序乱序去重」前提不成立——`search_key` 含 URL，`?a=1&b=2`/`?b=2&a=1` 本就不同 key；真实乱序去重场景为「同 URL + POST 体键序乱序」（md5_key 经 `format_and_sort_json_string` 排序后相同），用例按此修正并另补「同 URL GET 重复抓取去重」；
- 待人工回归：GUI 抓包会话「抓→停→数据管理列表出记录」端到端验证（自动化已覆盖过滤/提取/攒批/入库链路，剩余为 mitmproxy 真链路冒烟）。

## 方案修正

### 2026-12-02 —— 类型定义抽离至 `app_types`

- 修正点：`CapturePhase`（Enum）、`CaptureConsumer`（Protocol）由 `module/capture_consumers.py` 抽离至 `app_types/mitmproxy_types.py`，并新增 `IncludePath = Union[str, List[str]]` 别名供 `MitmproxyConfig.include_path`、壳成员、`ApiRecordConsumer` 构造参三处复用；修订 §3.8「不新增 app_types 文件」的决定——按「类型按业务域分文件」约定归置既有抓包域文件，未新建 `capture_types.py`；
- 依赖处理：`mitmproxy.http` 仅 `TYPE_CHECKING` 守卫引入 + 字符串前向引用，避免 `qt_win` 侧经 `MitmproxyRunConfig` 间接把 mitmproxy 重依赖拖进 GUI 进程 import 链；
- `FlowDispatcher` 与两消费者属行为体非类型定义，留 `module/` 不动；调用点与测试 import 同步重指；
- 验证：`ruff check .` 归零、`pytest` 217 passed / 1 skipped（行为零变化，纯类型归置）。
