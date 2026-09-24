"""记忆补录对账（方案 §7.3 / 风险⑦：进程崩溃导致 _save_and_close 前的会话漏入队）

原理：ai_agent_chat_history（MySQL）是唯一权威数据源。
  1) 扫描近 N 小时（默认 48h，覆盖 mem:done TTL）出现过的 session_id；
  2) 对每个 session 查 Redis 哨兵 SISMEMBER mem:done:{sid} c{ROUNDS}-{MAXCHARS}:completed
     （指纹与 app.config 分块参数同源，改分块参数自动重对账）；
  3) 无哨兵者 → 从 MySQL 捞明细重建 payload 重新 XADD 入队，
     由 mem-worker 正常消费（块级幂等续跑，已完成块不重复抽取）。

用法（ECS 宿主机）：
  docker compose -f deploy/docker-compose.yml exec -T memory-core python scripts/reconcile.py
  docker compose -f deploy/docker-compose.yml exec -T memory-core python scripts/reconcile.py \
      --hours 48 --limit 500 --dry-run

天级 cron（ECS crontab -e，每天 05:30，画像刷新 04:00 之后错峰）：
  30 5 * * * cd /opt/xiaozhi && docker compose -f deploy/docker-compose.yml exec -T \
      memory-core python scripts/reconcile.py >> /var/log/mem_reconcile.log 2>&1

依赖环境变量：RDS_HOST/RDS_PORT/RDS_USER/RDS_PASSWORD（compose 注入），
Redis/队列/分块口径全部复用 app.config（REDIS_URL、MEMORY_STREAM_KEY、MEMORY_EXTRACT_CHUNK_*）。
"""
import argparse
import json
import sys
import time

import pymysql

sys.path.insert(0, "/app")

from app import config  # noqa: E402  复用全局口径（Redis/队列/分块指纹）

import redis  # noqa: E402

SENTINEL = f"c{config.CHUNK_ROUNDS}-{config.CHUNK_MAX_CHARS}:completed"


def _sessions_in_window(conn, hours: int, limit: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT session_id
            FROM ai_agent_chat_history
            WHERE created_at >= NOW() - INTERVAL %s HOUR
              AND session_id IS NOT NULL AND session_id != ''
            ORDER BY session_id
            LIMIT %s
            """,
            (hours, limit),
        )
        return [row[0] for row in cur.fetchall()]


def _session_rows(conn, session_id: str):
    """chat_type: 1-用户, 2-智能体 → role: user/assistant（按 id 保序）；mac_address 反查 device_id"""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT chat_type, content, mac_address
            FROM ai_agent_chat_history
            WHERE session_id = %s
            ORDER BY id ASC
            """,
            (session_id,),
        )
        rows = cur.fetchall()
    messages, device_id = [], ""
    for chat_type, content, mac in rows:
        if mac:
            device_id = mac
        if not content or not str(content).strip():
            continue
        role = "user" if chat_type == 1 else ("assistant" if chat_type == 2 else None)
        if role is None:
            continue
        messages.append({"role": role, "content": str(content)})
    return messages, device_id


def main():
    parser = argparse.ArgumentParser(description="记忆补录对账")
    parser.add_argument("--hours", type=int, default=48, help="回扫窗口（小时），默认 48")
    parser.add_argument("--limit", type=int, default=1000, help="单次最多处理 session 数")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不入队")
    args = parser.parse_args()

    mysql_conf = dict(
        host=config.MYSQL_HOST,
        port=config.MYSQL_PORT,
        user=config.MYSQL_USER,
        password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB,
        charset="utf8mb4",
        connect_timeout=5,
    )
    conn = pymysql.connect(**mysql_conf)
    r = redis.Redis.from_url(
        config.REDIS_URL, decode_responses=True, socket_connect_timeout=3, socket_timeout=3
    )

    sessions = _sessions_in_window(conn, args.hours, args.limit)
    print(f"[对账] 窗口 {args.hours}h，候选 session {len(sessions)} 个（limit={args.limit}）")

    missing, done = [], 0
    for sid in sessions:
        try:
            if r.sismember(config.KEY_DONE.format(session_id=sid), SENTINEL):
                done += 1
                continue
            missing.append(sid)
        except redis.RedisError as e:
            print(f"[错误] Redis 查询失败 session={sid}: {e}——中断本次对账（保守：不下入队决定）")
            conn.close()
            sys.exit(1)

    print(f"[对账] 已有完成哨兵 {done} 个；待补录 {len(missing)} 个")

    enqueued = skipped = 0
    for sid in missing:
        messages, device_id = _session_rows(conn, sid)
        if not device_id:
            print(f"[跳过] session={sid} 无 mac_address，无法定位 user_id（可能为 App 端会话）")
            skipped += 1
            continue
        if len(messages) < 2:
            skipped += 1
            continue
        if args.dry_run:
            print(f"[dry-run] 将补录 session={sid} device={device_id} 消息 {len(messages)} 条")
            enqueued += 1
            continue
        payload = {
            "session_id": sid,
            "device_id": device_id,
            "agent_id": "",
            "memory_scope": "device",
            "messages": messages,
        }
        r.xadd(
            config.STREAM_KEY,
            {"payload": json.dumps(payload, ensure_ascii=False)},
            maxlen=config.STREAM_MAXLEN,
            approximate=True,
        )
        enqueued += 1
        print(f"[补录] session={sid} device={device_id} 消息 {len(messages)} 条已入队")
        time.sleep(0.05)  # 温和限速，避免一次性灌入挤占实时队列

    print(f"[完成] 补录入队 {enqueued}，跳过 {skipped}（dry-run={args.dry_run}）")
    conn.close()


if __name__ == "__main__":
    main()

