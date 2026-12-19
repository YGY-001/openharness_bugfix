import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from redis.exceptions import RedisError

from app.offline_memory import SkillDreamer, _parse_ts
from app.skill_persistence import SkillPersistence
Catalog = dict[str, dict[str, Any]]

# 记录不同存储空间最近一次整理日期。
_last_dream_date: dict[str, str] = {}

# 为不同存储空间分别提供异步锁。
_locks: dict[str, asyncio.Lock] = {}

async def maybe_run_dream(
    store: SkillPersistence,
    catalog: Catalog | Callable[[], Awaitable[Catalog]],
    *,
    force: bool = False,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """根据每日执行记录，判断是否需要运行 SkillDreamer。"""

    # 1. 获取当前技能存储空间。
    prefix = store.prefix

    # Redis 中的整理执行记录。
    key = f"{prefix}:dream:meta"

    # 2. 获取当前存储空间对应的异步锁。
    lock = _locks.setdefault(
        prefix,
        asyncio.Lock(),
    )

    async with lock:

        # 3. 获取当前 UTC 时间。
        current = (
            _parse_ts(now)
            if now is not None
            else datetime.now(timezone.utc)
        )

        if current is None:
            raise ValueError("Invalid dream time")

        # 只保留年月日。
        today = current.date().isoformat()

        # 4. 优先检查进程内存。
        if (
            not force
            and _last_dream_date.get(prefix) == today
        ):
            return None

        # 5. 获取 Redis 客户端。
        client = store.client

        if client is None:
            raise RedisError(
                "SkillDreamer requires Redis"
            )

        # 6. 检查 Redis 保存的日期。
        if not force:

            last_date = await client.hget(
                key,
                "last_date",
            )

            # 今天已经执行过。
            if last_date == today:

                # 恢复进程内存中的日期缓存。
                _last_dream_date[prefix] = today

                return None
        # 只有确实需要执行整理时，才加载技能目录。
        if callable(catalog):
            catalog = await catalog()
        # 7. 执行真正的技能整理。
        report = await SkillDreamer().dream(
            store,
            catalog,
            current,
        )

        # 8. 保存本次整理日期和摘要。
        await client.hset(
            key,
            mapping={
                "last_date": today,
                "last_summary": report["summary"],
            },
        )

        # 9. 更新内存缓存。
        _last_dream_date[prefix] = today

        return report
