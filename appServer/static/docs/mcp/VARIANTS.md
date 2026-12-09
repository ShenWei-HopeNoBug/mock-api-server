---
name: mock-variants
description: mock-api-server 响应变体 response variants：Mock-Server-Device-Id 前置、按 device 顺序命中且停末尾不循环、variant.timeout 为 idle 重置窗而非延时
---

> 本文档为 mock-api-server 运行时只读资源，请勿修改。

# 响应变体（Response Variants）

## 1. 前置条件：device_id 请求头

变体**不是**按请求条件分流——它是「同一命中键下按调用次序推进的响应序列」。
参与序列的硬性前置：客户端请求头必须带 `Mock-Server-Device-Id: <任意标识>`。

- 带 header → 该 device 在命中的 api 记录上有独立序列游标
- **不带 header → 变体完全不生效，恒返回 api.response 主响应**
  （「建了一堆变体却永远返回同一个响应」的头号原因）

## 2. 序列语义

enabled 变体按 api 的 `response_variant_ids` 绑定顺序排列（未绑定项排最后）：

| 次序 | 命中 |
|---|---|
| 该 device 首次请求 | `variants[0]` |
| 第 2..n 次 | 依次推进 `next_index` |
| 命中最后一个后 | **停在最后一个，不循环** |

典型应用：轮询状态机（待扫码→已扫码→已确认）、前 N 次失败后成功、一次性引导流。

## 3. timeout 语义（易误读）

- **variant.timeout** = idle 重置窗：距该 device 上次命中超过该值（毫秒）后，
  游标重置回 `variants[0]`；`0` = 不重置
- **它不是响应延时**——响应延时看 api 记录的 `timeout` 字段
- `enabled=False` 的变体不进序列（不影响次序）

## 4. 状态维度

- 游标按 (device_id, api_id) 独立：不同 device 互不干扰
- 服务端按 device_id LRU 最多记 1000 个 device 状态；同 device 并发按到达序推进
- 状态在 mock 服务进程内存中，重启即清零（回到 variants[0]）

## 5. 建造配方

```python
r = create_mock_api(url='https://api.x.com/login/poll', method='POST',
                    request_content_type='APPLICATION_JSON',
                    params='{"scene":"a1"}', response='{"status":"INIT"}')
create_response_variant(r['id'], response='{"status":"WAITING"}', name='待扫码')
create_response_variant(r['id'], response='{"status":"SCANNED"}', name='已扫码')
create_response_variant(r['id'], response='{"status":"CONFIRMED","token":"t"}', name='已确认')
```

注意：

- `copy_response_variant` 副本 `enabled=False`——先启用才进序列
- `copy_mock_api` 副本 `enabled=False` 且**不含变体绑定**
- 想让序列重置回第一个：让客户端换 device_id，或等上次命中变体的 timeout 窗口过去
- 变体序列同样需重启 mock 服务后才生效（见 [LIFECYCLE.md](LIFECYCLE.md)）
