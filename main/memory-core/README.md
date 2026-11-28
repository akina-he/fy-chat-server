# fy-memory-core 记忆核心服务

> 自托管长期记忆服务（compose 服务名 `memory-core`）：消费 Redis Stream 中的会话消息，经规则过滤 → 分块 → LLM 事实抽取 → 向量入库（Qdrant），并承担写侧仲裁、用户画像、记忆衰减与管理 API。
>
- 技术底座：[`mem0ai==2.1.0`](https://github.com/mem0ai/mem0)（Python 库方式集成，锁版本）+ Qdrant + Redis Stream
- 配套生产/读取端：`xiaozhi-server` 的 mem0ai provider（`main/xiaozhi-server/core/providers/memory/mem0ai/mem0ai.py`，OSS 模式）
- 完整技术方案见 [`fyai-plan/memory-plan/YUECHAT_MEM_PLAN.md`](../../fyai-plan/memory-plan/YUECHAT_MEM_PLAN.md)，线上运维口径见 `fyai-plan/CLOUD_DEPLOY_SOP_0916.md` §12/§13

---

## 1. 架构总览

```
                          写链（异步，主对话零阻塞）
 xiaozhi-server 断连                 memory-core 容器（本服务，port 8090）
 ┌───────────────┐   XADD      ┌──────────────────────────────────────────────┐
 │ mem0ai        │ ──────────▶ │ Redis Stream fyai:mem:stream                 │
 │ provider(oss) │  fire-and   │   consumer group: mem-worker                 │
 │ save_memory() │  forget     │      │ XREADGROUP + XAUTOCLAIM(5min 僵死)    │
 └───────────────┘             │      ▼                                       │
                               │ ① rules 阈值过滤（寒暄/敏感红线，零 LLM）      │
                               │ ② chunker 按轮分块（20 轮 / 3000 字先到为准）  │
                               │ ③ 串行 mem0.add（LLM 抽取 + embedding + 去重）│
                               │ ④ arbitration 写侧仲裁（矛盾旧记忆取代判定）  │
                               │ ⑤ mem:done 幂等标记 + 画像候选注册            │
                               └───────────────┬──────────────────────────────┘
                                               ▼
                              ┌──────────────────────────┐
                              │ Qdrant  collection:      │
                              │ fyai_memory（Cosine）    │
                              │ + SQLite history（/data）│
                              └──────────────────────────┘

 读链（不在本服务内，xiaozhi-server 直查 Qdrant，无 LLM，0.3s fail-open）
 query_memory() → DashScope embedding → Qdrant query_points（user_id 过滤 + score 阈值）
                → 命中回写 last_hit_at（衰减记账）→ ≤1200 字符预算注入 system prompt

 后台线程（本服务进程内，随 uvicorn 启动）
   profile-cron  每日 04:00  画像重写（仅刷有新记忆的用户，结果存 Redis）
   decay-cron    每日 04:30  冷却删除（30 天未命中/更新的事实物理删除，审计留痕）
 宿主机 crontab  每日 05:30  scripts/reconcile.py 崩溃漏入队补录对账
```

**设计要点**

- 写读分离：重 LLM 的抽取链路异步化，对话主进程只做一次 `XADD`（毫秒级、失败丢弃不阻塞断连）；读链不引 mem0 库，httpx + qdrant-client 直查，超时可控。
- 设备级隔离：Qdrant 中 `user_id = device_id`（`memory_scope=device` 映射），检索强制带 `user_id` 过滤，杜绝同角色多设备记忆串台。
- 全链路幂等：块级标记 + 会话哨兵，消息重投/崩溃重消费不产生重复事实。

---

## 2. 目录结构

```
memory-core/
├── app/
│   ├── main.py            # 入口：Qdrant 引导 → 后台线程启动 → uvicorn
│   ├── config.py          # 全部配置（环境变量，禁止写死）+ Redis key/TTL 口径
│   ├── consumer.py        # Redis Stream 消费者：consumer group、XAUTOCLAIM、NOGROUP 自愈
│   ├── pipeline.py        # 写链主编排：过滤→分块→逐块抽取→仲裁→完成标记
│   ├── rules.py           # 阈值过滤规则层（纯规则、零 LLM：寒暄/长度/敏感红线）
│   ├── chunker.py         # 按"轮"分块（user+assistant 一轮，保指代语境）
│   ├── mem0_client.py     # mem0 隔离层：单例、千问配置注入、429 指数退避、签名兼容
│   ├── embedder.py        # DashScope 原生协议 embedder（mem0 无内置，工厂注入）
│   ├── arbitration.py     # 写侧去旧仲裁：LLM 判定矛盾旧记忆是否"取代"并删除
│   ├── profile.py         # 画像层：天级 cron 全量重写 JSON，存 Redis
│   ├── decay.py           # 衰减：三时间戳冷却删除
│   ├── qdrant_init.py     # collection 引导 + payload index 补建
│   ├── audit.py           # 合规审计 JSONL 落盘（删除权/衰减共用）
│   └── api.py             # FastAPI 管理面（鉴权中间件 + 记忆/画像/历史接口）
├── scripts/
│   ├── smoke_test.py          # 联调冒烟（灌 2 个会话，验中文/隔离/红线）
│   ├── manual_e2e.sh          # ECS 最小闭环验证（XADD → 消费 → API 查询 → 幂等重放）
│   ├── reconcile.py           # 补录对账（MySQL 权威源反查漏入队会话，重新 XADD）
│   └── evaluate_extraction.py # 抽取质量离线评估（LLM 判定 confirmed/unconfirmed/unsupported）
├── Dockerfile
├── docker-compose.snippet.yml # 并入主 compose 的参考片段（实际部署以 deploy/docker-compose.yml 为准）
├── requirements.txt
└── .env.example
```

---

## 3. 写链详解（pipeline）

### 3.1 入队消息契约

producer（xiaozhi-server `_enqueue`）向 Stream `fyai:mem:stream` 写入单字段 `payload`（JSON）：

```json
{
  "session_id": "会话ID（幂等主键）",
  "device_id": "设备 MAC，作为 Qdrant user_id",
  "agent_id": "角色ID（写入 metadata，可空）",
  "memory_scope": "device",
  "owner_user_id": "scope=agent 时的归属校验（缺失则降级 device 并告警）",
  "messages": [{"role": "user|assistant", "content": "..."}]
}
```

### 3.2 处理步骤（`pipeline.process_session`）

1. **重放保护**：`mem:done:{session_id}` 中存在哨兵 `c{ROUNDS}-{MAXCHARS}:completed` → 整会话跳过。
2. **阈值过滤**（`rules.py`，纯规则）：
   - 敏感红线命中 → **整条丢弃**并告警（手机号、证件号、具体校名、细粒度住址等；城市级住址/泛指上学放行）；
   - 超短（<4 字）且命中寒暄词表 → 丢弃。
3. **分块**（`chunker.py`）：按对话轮累计，满 `CHUNK_ROUNDS=20` 轮或超 `CHUNK_MAX_CHARS=3000` 字先到成块；按轮而非按消息切，避免丢失 user/assistant 间的指代语境。
4. **串行逐块 `mem0.add`**：块间必须串行——mem0 相似度去重按入库顺序比对，并行会破坏去重。每块成功后写块级标记 `c{指纹}:{块序号}`。
5. **会话级仲裁**（`arbitration.py`）：全部块完成后，对 mem0 返回的 `linked_memory_ids` 旧记忆做**一次**小 LLM 取代判定（如「儿子6岁」被「儿子7岁」取代 → 删旧留新，history 留痕）。
6. **完成标记**：写哨兵，TTL 48h。
7. **画像注册**：用户加入 `mem:profile:users` 注册表；若有记忆但画像缺失，立即触发一次刷新（不等天级 cron）。

### 3.3 可靠性机制

| 机制 | 实现 | 行为 |
|---|---|---|
| 多实例分摊 | Redis consumer group `mem-worker` | 同组多副本水平扩展 |
| 崩溃恢复 | `XAUTOCLAIM` 认领 idle >5min 的 pending | 僵死消息被其他实例接管重消费 |
| ACK 粒度 | 整个 session 成功才 `XACK` | 失败留 pending，靠认领重试 + 块级幂等续跑 |
| 块级幂等 | Redis Set `mem:done:{sid}`，成员带分块配置指纹 | 已完成块跳过；调分块参数后指纹变化，旧标记自动失效、整体重跑（mem0 去重兜底，不产生重复事实） |
| LLM/网络抖动 | `mem0_client._retry`：6 次指数退避 + 抖动（上限 300s） | 持续失败向上抛，消息回 pending |
| NOGROUP 自愈 | consumer 检测到消费组丢失自动 `XGROUP CREATE` | 应对 Redis 内存逐出导致 stream/组消失 |
| 损坏/非法消息 | JSON 解析失败或缺 session_id/messages | 记录错误后直接 XACK 丢弃，防止毒消息卡死队列 |
| 漏入队补录 | `scripts/reconcile.py`（宿主机 cron 05:30） | 以 MySQL `ai_agent_chat_history` 为权威源反查无哨兵会话，重建 payload 重新入队 |

> Redis key 口径（`config.py`）：`mem:done:{session_id}`（块级集合，TTL 48h）、`mem:profile:{user_id}`（画像缓存）、`mem:profile:users`（画像/衰减候选注册表）。`mem:dedup:{session_id}` 为入队幂等标记的**预留键位**，当前 OSS producer 未写入，重放防护实际由 done 哨兵承担。

---

## 4. 读链（在 xiaozhi-server 侧）

读链不属于本服务进程，但与本服务共享同一 Qdrant collection，理解全貌必读。代码在 `mem0ai.py` 的 OSS 模式：

1. `query_memory()` 包在 `asyncio.wait_for(..., timeout=0.3)` 中——**任何超时/异常 fail-open**，本轮不带记忆正常回答，绝不阻塞对话。
2. DashScope 原生协议调 embedding（httpx 长连接 + 启动预热，避免首次握手吃光 0.3s 预算）。
3. Qdrant `query_points`：filter `user_id = 当前设备`，`limit=5`，`score_threshold` 过滤低相关（代码默认 **0.45**，云端实测分数区间偏窄，生产经 `MEM0_SCORE_THRESHOLD` 调到 **0.40**）。
4. 命中后异步线程回写 `last_hit_at`（衰减记账，fire-and-forget）。
5. 注入预算硬上限 1200 字符（约 800 token），超限截断。
6. 隐私级联：`chat_history_conf=0` 时写链不入队、读链不注入。

payload 兼容 mem0 两个 schema 版本：v2 事实在 `payload.memory`（元数据嵌套 `metadata`），v3 事实在 `payload.data`（元数据扁平化）。

---

## 5. 画像层与衰减

### 画像（`profile.py`）

- 天级 cron 默认 **04:00**，遍历 `mem:profile:users`，仅刷新「画像缺失或有新记忆」的用户（多数天零 LLM 调用），用户间隔 2s 防限流。
- 取最近 `MEMORY_PROFILE_MAX_MEMORIES=100` 条记忆 + 上一版画像，一次小模型全量重写为固定 JSON 结构（nickname/age_group/likes/fears/family/interaction/avoid/others），预算 ≤200 token，存 `mem:profile:{user_id}`。
- 失败保留上一版继续可用；无记忆则清空画像。
- 例外触发：① 有记忆但画像缺失时立即刷新；② 整设备删除后联动重建（API 调用）。
- 注意：画像**生成侧已上线，读侧 `<profile>` 注入尚未上线**（技术方案落地对账第 8 条）。

### 衰减（`decay.py`，默认开启）

- 天级 cron 默认 **04:30**，与画像错峰。
- 对每个注册用户 scroll 全量记忆点，取 `last_hit_at / updated_at / created_at` 三者最新值，仍早于 `DECAY_DAYS=30` 天前 → **物理删除**（不做归档标记），删除前经 `audit()` 留原文。
- 恢复依据 = 审计 JSONL + mem0 SQLite history。设 `MEMORY_DECAY_ENABLED=0` 可关闭。

---

## 6. 合规红线与审计

面向儿童陪玩场景，隐私保护是硬约束，三层防线：

1. **规则层**（`rules.py`，入库前拦截）：手机号/证件号正则、具体校名（专名信号）、细粒度住址（小区/号楼/单元/街道等）；泛指信息（「上幼儿园中班」「住在北京」）放行。
2. **抽取层**（`mem0_client.CUSTOM_INSTRUCTIONS`，8 条约束）：中文陈述、只记客观事实、≤40 字、未成年人红线（真实全名/学校/住址/联系方式/家庭负面/医疗细节禁提）、**归属红线**（AI 提问/推测/举例中的细节未经用户确认一律不写）、禁止时敏表述。
3. **删除权 + 审计**：单条/整设备删除走管理 API，mem0 history 自动留痕，删除动作另写 JSONL 审计（默认 `/data/audit.log`，持久卷，容器日志轮转不影响）。

抽取质量可离线复查：`scripts/evaluate_extraction.py` 用更强模型逐条判定 `confirmed / unconfirmed / unsupported`，识别「把 AI 的话当成用户事实」的过度提炼。

---

## 7. HTTP API（`api.py`，FastAPI 版本 1.1.1）

**鉴权**：`MEMORY_API_TOKEN` 非空时，除 `/healthz` 外所有接口必须带请求头 `X-API-Token: <token>`，否则 401。生产环境 8090 仅绑宿主机回环（`127.0.0.1:8090`），不暴露公网。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/healthz` | 健康检查（豁免鉴权，compose healthcheck 在用） |
| GET | `/memories?user_id=<device_id>` | 按 scope 映射值列全部记忆（走 mem0） |
| GET | `/memories?device_id=<mac>` | 跨 scope 按设备过滤（Qdrant payload filter，scroll 全页翻页） |
| DELETE | `/memories/{memory_id}` | 单条删除（history + 审计留痕），可带 `X-Operator` 头记操作人 |
| DELETE | `/memories?device_id=<mac>&with_profile=true` | 整设备删除，默认联动画像重建 |
| GET | `/history/{memory_id}` | 单条记忆变更史（回答「为什么记得这个」） |
| GET | `/profile?user_id=<device_id>` | 读 Redis 画像缓存（不存在返回 404） |
| POST | `/profile/refresh` | 手动触发画像重刷，body：`{"user_id": "..."}` |

示例：

```bash
# 健康检查
curl -s http://127.0.0.1:8090/healthz

# 列某设备记忆
curl -s -H "X-API-Token: $MEMORY_API_TOKEN" \
  "http://127.0.0.1:8090/memories?user_id=xx:xx:xx"

# 整设备删除（删除权链路）
curl -s -X DELETE -H "X-API-Token: $MEMORY_API_TOKEN" -H "X-Operator: ops" \
  "http://127.0.0.1:8090/memories?device_id=xx:xx:xx"
```

---

## 8. 配置（全部环境变量）

完整样例见 [`.env.example`](.env.example)。生产值以 `deploy/docker-compose.yml` 的 memory-core 段和 `deploy/.env` 为准。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `REDIS_URL` | `redis://xiaozhi-esp32-server-redis:6379/0` | 队列/幂等/画像共用；带密码时密码需 URL 编码 |
| `MEMORY_STREAM_KEY` / `MEMORY_CONSUMER_GROUP` | `fyai:mem:stream` / `mem-worker` | Stream 键与消费组 |
| `MEMORY_STREAM_MAXLEN` | `10000` | 队列缓冲上限（约 50MB，防挤爆 Redis 512mb） |
| `QDRANT_URL` / `QDRANT_COLLECTION` | `http://qdrant:6333` / `fyai_memory` | 向量库地址与 collection |
| `QDRANT_VECTOR_SIZE` | `1024` | 仅在探测值之外兜底；`MEM0_EMBED_DIMS=0` 时以探测为准 |
| `MEM0_LLM_BASE_URL` / `MEM0_LLM_API_KEY` / `MEM0_LLM_MODEL` | 千问 MaaS compatible-mode / — / `qwen-flash` | 抽取/仲裁/画像 LLM。**代码默认 flash，生产 compose 覆盖为 `qwen-plus`**（flash 执行复杂约束不力） |
| `MEM0_EMBED_PROTOCOL` | `dashscope` | `dashscope`=原生协议（自定义 embedder）；`openai`=兼容模式 /embeddings |
| `MEM0_EMBED_BASE_URL` / `MEM0_EMBED_MODEL` / `MEM0_EMBED_DIMS` | 千问原生 endpoint / `qwen3.7-text-embedding-flash` / `0` | **dims=0 启动时发样本自动探测；换 embedding 模型必须保持 0 并全量重嵌重建 collection** |
| `MEM0_HISTORY_DB_PATH` | `/data/mem0_history.db` | mem0 变更史 SQLite，挂持久卷 |
| `MEMORY_EXTRACT_CHUNK_ROUNDS` / `MEMORY_EXTRACT_CHUNK_MAX_CHARS` | `20` / `3000` | 分块参数；改动会使幂等指纹变化、触发整体重跑 |
| `MEMORY_PROFILE_REFRESH_HOUR` / `MEMORY_PROFILE_BUDGET` / `MEMORY_PROFILE_MAX_MEMORIES` | `4` / `200` / `100` | 画像 cron 小时、token 预算、取数上限 |
| `MEMORY_DECAY_ENABLED` / `MEMORY_DECAY_HOUR` / `MEMORY_DECAY_MINUTE` / `MEMORY_DECAY_DAYS` | `1` / `4` / `30` / `30` | 衰减开关与执行时刻、冷却天数 |
| `MEMORY_API_TOKEN` | 空 | 非空启用 `X-API-Token` 鉴权；生成：`openssl rand -hex 24` |
| `MEMORY_AUDIT_LOG_PATH` | `/data/audit.log` | 审计 JSONL 路径（/data 持久卷） |
| `RDS_HOST` / `RDS_PORT` / `RDS_USER` / `RDS_PASSWORD` / `RDS_DB` | — | **仅 `reconcile.py` 补录对账用**，服务主链路不依赖 MySQL |
| `SERVICE_PORT` / `LOG_LEVEL` | `8090` / `INFO` | 服务端口与日志级别 |

---

## 9. 部署

### 9.1 依赖与红线

- **Redis 必须开 AOF + 卷挂载**（部署红线）：Stream 未消费消息、幂等标记、画像都在 Redis 里，宕机丢数据会破坏幂等语义。主 compose 已配 `--appendonly yes` + `./redis-data:/data`，并设 `maxmemory 512mb / allkeys-lru`。
- **Qdrant 卷持久化**：`./qdrant/storage:/qdrant/storage`，仅 expose 内网 6333。
- **/data 持久卷**：`./memory-core/data:/data`，承载 mem0 SQLite history 与审计日志。
- collection 启动时自动引导（`qdrant_init.py`），并补建 mem0 不会建的 payload index：`user_id(keyword)`、`device_id(keyword)`、`metadata.device_id(keyword)`（v2 兼容）、`created_at(datetime)`——缺索引会退化为全表扫描。

### 9.2 构建与上线（ECS 模式）

```bash
# 1. 源码同步到 ECS（脚本头部有 rsync 命令）
# 2. ECS 上构建并推 ACR
cd ~/deploy && ./build_memory_core_image.sh 0.3.1
# 3. 启动
docker compose up -d qdrant memory-core
# 4. 健康检查
curl -s http://127.0.0.1:8090/healthz   # 期望 {"status":"ok","service":"fy-memory-core"}
```

镜像内也可直接 `docker compose build`（参考 `docker-compose.snippet.yml`，注意其中片段并非线上实际编排）。

### 9.3 xiaozhi-server 侧开关

`config.yaml` 中 `selected_module.Memory` 设为 `mem0ai`，连接参数经 compose 环境变量 `MEM0_*` 注入（免动配置下发链）；`mode=oss` 走本服务链路，`mode=saas` 是 Mem0 Platform 旧链路（回滚备用）。回滚手段：mode 切 saas，或整个 Memory 模块切回 `mem_local_short`。

---

## 10. 运维脚本

均在容器内执行（脚本默认 `sys.path=/app`）：

| 脚本 | 用途 | 典型命令 |
|---|---|---|
| `scripts/smoke_test.py` | 灌 2 个双设备会话并校验中文事实/隔离/红线 | `docker compose exec memory-core python scripts/smoke_test.py --enqueue`，90s 后 `--check` |
| `scripts/manual_e2e.sh` | ECS 宿主机上最小闭环 6 步验收（含幂等重放，脚本头部有用法说明） | `bash scripts/manual_e2e.sh`（在 ECS 上、与 `.env` 同目录执行） |
| `scripts/reconcile.py` | 补录对账：扫近 48h MySQL 会话，无完成哨兵的重新 XADD | `... python scripts/reconcile.py --hours 48 --dry-run`；宿主机 crontab 每日 05:30 跑正式模式 |
| `scripts/evaluate_extraction.py` | 抽取质量评估：LLM 逐条判 confirmed/unconfirmed/unsupported | `... python scripts/evaluate_extraction.py --session-id <sid>`（不传则自动取近 24h 消息最多的会话） |

### 常用排查口令

```bash
docker logs memory-core --tail 100 -f
docker exec xiaozhi-redis redis-cli -a "$REDIS_PASSWORD" XLEN fyai:mem:stream     # 队列积压
docker exec xiaozhi-redis redis-cli -a "$REDIS_PASSWORD" XPENDING fyai:mem:stream mem-worker  # 卡住的消息
docker exec xiaozhi-redis redis-cli -a "$REDIS_PASSWORD" SMEMBERS mem:done:<sid>  # 幂等标记
tail -f memory-core/data/audit.log                                                # 删除/衰减审计
```

关键日志 tag：`[分块]` `[抽取]` `[仲裁]` `[会话完成]` `[XACK]` `[红线过滤]` `[阈值过滤]` `[跳过]` `[画像]` `[衰减]` `[consumer 启动]`。

---

## 11. 本地开发

```bash
cd main/memory-core
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 依赖：本地起 Redis + Qdrant
docker run -d --name mem-redis -p 6379:6379 redis:8
docker run -d --name mem-qdrant -p 6333:6333 qdrant/qdrant:v1.12.4

cp .env.example .env   # 填入 MEM0_LLM_API_KEY / MEM0_EMBED_API_KEY，改 REDIS_URL/QDRANT_URL
set -a && source .env && set +a
python -m app.main     # 或 uvicorn app.main:app --reload --port 8090
```

冒烟：`python scripts/smoke_test.py --enqueue --check`（脚本会自动等待消费）。

---

## 12. 已知限制与 TODO

- **仲裁软关联盲区**（`arbitration.py` 顶部 TODO）：mem0 内部相似度不足时不返回 `linked_memory_ids`，「同属性不同值」的矛盾记忆可能并存。计划：linked 为空时用新事实向量同 user 兜底反查 top-K 再交 LLM 判定，远期加天级全量冲突扫描。
- **画像读侧注入未上线**：画像生成/缓存/刷新已就绪，system prompt 的 `<profile>` 注入顺延下一迭代。
- **监控钉钉推送未落地**：当前靠 `docker logs` + 排查口令；智控台记忆管理 UI 也未建，运营操作走本服务 API / Qdrant 兜底。
- **worker kill 恢复演练**待专项验收（机制已具备：pending 认领 + 块级幂等）。
- 换 embedding 模型是**重操作**：维度变化后必须重建 collection 并全量重嵌，历史向量与新模型不兼容。
