import json
import logging
from typing import Any

from redis.exceptions import RedisError

from pathlib import Path
from app.skill_store import get_user_skill_dir
from app.skill_vectors import sync_skill_vector


logger = logging.getLogger(__name__)


class SkillPersistence:
    """管理 Skill 的持久化。"""

    def __init__(
            self,
            client,
            username: str | None = None,
    ):
        self.client = client
        # Redis 写入失败时，临时保存报告。
        self._memory_fallback: dict[str, str] = {}

        # 当前用户的个人技能目录。
        self.user_dir = (
            get_user_skill_dir(username)
            if username
            else None
        )

        # 公共技能使用公共存储空间。
        if self.user_dir is None:
            self.prefix = "bugfix:skill:public"

        # 个人技能使用独立存储空间。
        else:
            self.prefix = (
                f"bugfix:skill:personal:{self.user_dir.name}"
            )
    async def store_memory(
        self,
        key: str,
        value: dict[str, Any],
    ) -> bool:
        """将整理报告保存到 Redis，失败时回退到内存。"""

        # 构建带有存储空间前缀的 Redis Key。
        redis_key = f"{self.prefix}:memory:{key}"

        # 序列化成 JSON 字符串。
        data = json.dumps(
            value,
            ensure_ascii=False,
        )

        # 优先保存到 Redis。
        if self.client is not None:

            try:
                if await self.client.set(redis_key, data):

                    # Redis 保存成功，清理之前的内存副本。
                    self._memory_fallback.pop(key, None)

                    return True

            except (RedisError, OSError) as exc:
                logger.warning(
                    "Cannot store %s: %s",
                    redis_key,
                    exc,
                )

        # Redis 不可用，临时保存在内存。
        self._memory_fallback[key] = data

        return False
    async def get_memory(
        self,
        key: str,
    ) -> dict[str, Any] | None:
        """根据 Key 读取之前保存的整理报告。"""

        redis_key = f"{self.prefix}:memory:{key}"

        # 检查当前对象中是否有未成功持久化的报告。
        data = self._memory_fallback.get(key)

        # 没有内存副本时，从 Redis 读取。
        if data is None and self.client is not None:

            try:
                data = await self.client.get(redis_key)

            except (RedisError, OSError) as exc:
                logger.warning(
                    "Cannot read %s: %s",
                    redis_key,
                    exc,
                )

        # 内存和 Redis 中都没有找到报告。
        if data is None:
            return None

        # 反序列化 JSON。
        try:
            value = json.loads(data)

        except (ValueError, TypeError):
            return None

        # 确保最终返回的是字典。
        return value if isinstance(value, dict) else None
    def _accepts(
        self,
        skill: dict[str, Any],
    ) -> bool:
        """判断当前持久化对象是否负责这个技能。"""

        # 公共存储只接受公共技能。
        if self.user_dir is None:
            return skill.get("editable") is False

        # 个人存储只接受当前用户自己的技能。
        return (
            skill.get("editable") is True
            and skill["scope"] == "user"
            and Path(skill["path"]).parent == self.user_dir
        )
    async def record_usage(
        self,
        skill: dict[str, Any],
    ) -> None:
        """将一次技能使用记录持久化到 Redis。"""

        # Redis 不可用，或者技能不属于当前存储空间。
        if self.client is None or not self._accepts(skill):
            return

        # 当前技能的 Redis 元数据键。
        key = f"{self.prefix}:meta:{skill['name']}"

        # 在 Redis 内部执行原子计数和时间更新。
        script = """
        if redis.call('HEXISTS', KEYS[1], 'name') == 0 then
            return 0
        end

        local count = redis.call(
            'HINCRBY', KEYS[1], 'hit_count', 1
        )

        local last = redis.call(
            'HGET', KEYS[1], 'last_hit_at'
        )

        if not last or ARGV[1] > last then
            redis.call(
                'HSET', KEYS[1], 'last_hit_at', ARGV[1]
            )
        end

        return count
        """

        try:
            count = await self.client.eval(
                script,
                1,
                key,
                skill["last_hit_at"],
            )

            # 使用 Redis 返回的累计次数更新本地统计。
            if count:
                skill["hit_count"] = max(
                    skill["hit_count"],
                    count,
                )

        except (RedisError, OSError) as exc:
            logger.warning(
                "Cannot record usage for %s: %s",
                key,
                exc,
            )
    async def _set_archived(
        self,
        skill: dict[str, Any],
        archived: bool,
    ) -> bool:
        """修改 Skill 的归档状态。"""

        # Redis 不可用，或者技能不属于当前存储空间。
        if self.client is None or not self._accepts(skill):
            return False

        scope = skill["scope"]

        # 当前项目支持 main 和 user 两种来源。
        if scope not in ("main", "user"):
            return False

        # Redis 元数据键。
        key = f"{self.prefix}:meta:{skill['name']}"

        # 原子检查并修改归档状态。
        script = """
        local key = KEYS[1]

        if redis.call('HGET', key, 'scope') ~= ARGV[1]
           or redis.call('HGET', key, 'checksum') ~= ARGV[2] then
            return 0
        end

        if ARGV[3] == 'archive' then
            redis.call(
                'HSET', key, 'archived_from', ARGV[1]
            )
            return 1
        end

        return redis.call(
            'HDEL', key, 'archived_from'
        )
        """

        try:
            result = await self.client.eval(
                script,
                1,
                key,
                scope,
                skill["checksum"],
                "archive" if archived else "restore",
            )

        except (RedisError, OSError) as exc:
            logger.warning(
                "Cannot change archive state for %s: %s",
                key,
                exc,
            )

            return False

        # Redis 操作没有成功。
        if result != 1:
            return False

        # Redis 修改成功后，同步更新内存状态。
        skill["archived_from"] = scope if archived else ""

        return True
    async def archive_skill(
        self,
        skill: dict[str, Any],
    ) -> bool:
        """归档一个技能，保留文件和使用统计。"""

        return await self._set_archived(
            skill,
            True,
        )
    async def restore_skill(
        self,
        skill: dict[str, Any],
    ) -> bool:
        """恢复已归档技能。"""

        return await self._set_archived(
            skill,
            False,
        )


    async def _sync_one(
        self,
        skill: dict[str, Any],
    ) -> bool:
        """同步一个技能，返回是否发生写入。"""

        name = skill["name"]
        scope = skill["scope"]

        meta_key = f"{self.prefix}:meta:{name}"
        scope_key = f"{self.prefix}:scope:{scope}"

        # 查询 Redis 中已有的元数据。
        checksum, path, old_scope = await self.client.hmget(
            meta_key,
            ["checksum", "path", "scope"],
        )

        # 内容、路径、范围、索引均未变化时跳过。
        if (
            checksum == skill["checksum"]
            and path == skill["path"]
            and old_scope == scope
            and await self.client.sismember(scope_key, name)
        ):
            return False

        # 构建需要持久化的元数据。
        metadata = {
            "name": name,
            "scope": scope,
            "description": skill["description"],
            "tags": json.dumps(
                skill["tags"],
                ensure_ascii=False,
            ),
            "version": str(skill.get("version") or ""),
            "created_at": str(skill.get("created_at") or ""),
            "updated_at": str(skill.get("updated_at") or ""),
            "path": skill["path"],
            "checksum": skill["checksum"],
        }

        # 将元数据和范围索引一起提交。
        async with self.client.pipeline(
            transaction=True,
        ) as pipe:

            # 移除旧范围中的索引。
            if old_scope and old_scope != scope:
                pipe.srem(
                    f"{self.prefix}:scope:{old_scope}",
                    name,
                )

            # 写入技能元数据。
            pipe.hset(
                meta_key,
                mapping=metadata,
            )

            # 写入范围索引。
            pipe.sadd(
                scope_key,
                name,
            )

            await pipe.execute()

        return True

    async def sync_all(
            self,
            catalog: dict[str, dict[str, Any]],
    ) -> dict:
        """同步技能元数据和向量索引。"""

        report = {
            "synced": [],
            "skipped": [],
            "errors": [],
        }

        if self.client is None:
            logger.warning(
                "Redis unavailable, skipping Redis metadata sync."
            )

        for name, skill in catalog.items():

            # 判断当前技能是否归属于这个存储空间。
            if not self._accepts(skill):
                continue

            # 独立同步 ChromaDB 向量索引。
            await sync_skill_vector(
                self.prefix,
                skill,
            )

            # Redis 不可用时跳过元数据同步。
            if self.client is None:
                continue

            try:
                changed = await self._sync_one(skill)

                key = "synced" if changed else "skipped"

                report[key].append(name)

            except (RedisError, OSError) as exc:
                report["errors"].append(name)

                logger.warning(
                    "Cannot sync %s: %s",
                    name,
                    exc,
                )

        logger.info(
            "Skill sync: %s",
            report,
        )

        return report

    async def restore_from_store(
            self,
            local: dict[str, dict[str, Any]],
            *,
            strict: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """从 Redis 恢复已经持久化的公共技能元数据。"""

        restored = {}

        # Redis 不可用时，由调用方使用本地目录。
        if self.client is None:

            if strict:
                raise RedisError(
                    "Skill snapshot unavailable"
                )

            return restored

        try:
            scopes = (
                ("user",)
                if self.user_dir
                else ("main", "user")
            )

            for scope in scopes:

                names = await self.client.smembers(
                    f"{self.prefix}:scope:{scope}"
                )

                for name in names:

                    # 检查本地是否仍然存在该技能。
                    current = local.get(name)

                    if (
                        not current
                        or current["scope"] != scope
                        or not self._accepts(current)
                    ):
                        continue

                    # 获取 Redis 中的技能元数据。
                    data = await self.client.hgetall(
                        f"{self.prefix}:meta:{name}"
                    )
                    # Redis 版本必须与本地版本一致。
                    if data.get("version") != str(
                        current.get("version") or ""
                    ):
                        continue

                    # 校验 Redis 记录是否与当前文件一致。
                    if any(
                        data.get(key) != current[key]
                        for key in (
                            "name",
                            "scope",
                            "path",
                            "checksum",
                        )
                    ):
                        continue

                    # 恢复标签列表。
                    try:
                        tags = json.loads(
                            data.get("tags", "")
                        )

                    except json.JSONDecodeError:
                        continue

                    # 检查描述和标签是否一致。
                    if (
                        tags != current["tags"]
                        or data.get("description")
                        != current["description"]
                    ):
                        continue
                    # 恢复 Redis 中的使用次数。
                    try:
                        hits = int(
                            data.get("hit_count") or 0
                        )
                    except (TypeError, ValueError):
                        hits = 0
                    # 重建技能元数据。
                    restored[name] = {
                        "name": name,
                        "scope": scope,
                        "description": data["description"],
                        "tags": tags,
                        "version": data.get("version") or None,
                        "created_at": data.get("created_at") or None,
                        "updated_at": data.get("updated_at") or None,
                        "path": current["path"],
                        "checksum": data["checksum"],
                        "editable": current["editable"],

                        # 新增使用统计。
                        "hit_count": hits,
                        "last_hit_at": data.get("last_hit_at") or "",
                        "archived_from": data.get("archived_from") or "",
                    }


        except (RedisError, OSError) as exc:
            # 离线整理要求完整读取，连接异常时停止整理。
            if strict:
                raise
            logger.warning(
                "Skill restore interrupted: %s",
                exc,
            )

        return restored
