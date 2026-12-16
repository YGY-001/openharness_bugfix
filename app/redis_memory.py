import asyncio
import json
import logging

from redis.exceptions import RedisError


logger = logging.getLogger(__name__)


class ShortTermMemory:
    """管理当前任务的 Redis 短期记忆。"""

    def __init__(
        self,
        client,
        username: str,
        session_id: str,
        plan_id: str,
        ttl: int = 3600,
    ):
        self.client = client

        self.key = (
            f"bugfix:stm:{username}:{session_id}:{plan_id}"
        )

        self.ttl = ttl

    async def save(
        self,
        cache: dict[str, str],
    ) -> None:
        """将摘要缓存保存到 Redis。"""

        if self.client is None:
            return

        try:
            data = json.dumps(
                cache,
                ensure_ascii=False,
            )

            await asyncio.wait_for(
                self.client.set(
                    self.key,
                    data,
                    ex=self.ttl,
                ),
                timeout=1,
            )

        except (
            RedisError,
            OSError,
            asyncio.TimeoutError,
        ) as exc:
            logger.warning(
                "STM write failed: %s",
                type(exc).__name__,
            )

    async def load(self) -> dict[str, str]:
        """从 Redis 恢复摘要缓存。"""

        if self.client is None:
            return {}

        try:
            data = await asyncio.wait_for(
                self.client.get(self.key),
                timeout=1,
            )

            if not data:
                return {}

            cache = json.loads(data)

            if not isinstance(cache, dict):
                return {}

            return {
                k: v
                for k, v in cache.items()
                if isinstance(v, str) and v.strip()
            }

        except (
            RedisError,
            OSError,
            asyncio.TimeoutError,
            ValueError,
        ) as exc:
            logger.warning(
                "STM read failed: %s",
                type(exc).__name__,
            )

            return {}

class LongTermMemory:
    """管理用户跨任务的长期事实记忆。"""

    def __init__(
        self,
        client,
        username: str,
    ):
        self.client = client

        self.key = f"bugfix:ltm:{username}"

    async def store_fact(
            self,
            field: str,
            value: str,
    ) -> bool:
        """保存一条长期事实。"""

        if self.client is None:
            return False

        try:
            await asyncio.wait_for(
                self.client.hset(
                    self.key,
                    field,
                    value,
                ),
                timeout=1,
            )

            return True

        except (
                RedisError,
                OSError,
                asyncio.TimeoutError,
        ) as exc:
            logger.warning(
                "LTM write failed: %s",
                type(exc).__name__,
            )

            return False

    async def get_fact(
        self,
        field: str,
    ) -> str | None:
        """读取一条长期事实。"""

        if self.client is None:
            return None

        try:
            value = await asyncio.wait_for(
                self.client.hget(
                    self.key,
                    field,
                ),
                timeout=1,
            )

            if isinstance(value, str) and value.strip():
                return value[:300]

        except (
            RedisError,
            OSError,
            asyncio.TimeoutError,
        ) as exc:
            logger.warning(
                "LTM read failed: %s",
                type(exc).__name__,
            )

        return None

    async def get_facts(
        self,
        fields: list[str],
    ) -> dict[str, str]:
        """批量读取多条长期事实。"""

        if self.client is None or not fields:
            return {}

        try:
            values = await asyncio.wait_for(
                self.client.hmget(
                    self.key,
                    fields,
                ),
                timeout=1,
            )

        except (
            RedisError,
            OSError,
            asyncio.TimeoutError,
        ) as exc:
            logger.warning(
                "LTM batch read failed: %s",
                type(exc).__name__,
            )

            return {}

        # 将 Field 和 Value 重新组合成字典。
        return {
            field: value.strip()[:300]
            for field, value in zip(fields, values)
            if isinstance(value, str) and value.strip()
        }
