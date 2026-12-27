# -*- coding: utf-8 -*-
# 攒批入库默认阈值（mitmproxy_config.json 缺失/非法时回落值）
DEFAULT_FLUSH_BATCH_SIZE = 20
# pending 缓冲上限（unique key 数）：flush 持续失败时的内存保险丝，触顶仅丢新 key
PENDING_MAX_KEYS = 2000
# 事件载荷截断上限（params_trunc / resp_excerpt 字符数）
PAYLOAD_TRUNC_LIMIT = 2048
# watch 事件 queue 上限（条）：保险丝防 reader 停摆时子进程无限积压（E1）
WATCH_EVENT_QUEUE_CAP = 1000
