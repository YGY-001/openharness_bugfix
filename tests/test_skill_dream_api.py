import asyncio
import os

from secrets import token_hex
from unittest.mock import AsyncMock, patch

import httpx

from app import main
from app import skill_dream_trigger as trigger
from app.auth_security import create_access_token
from app.skill_persistence import SkillPersistence


async def test_dream_api():
    """验证手动 SkillDreamer 接口。"""

    # 模拟 Redis。
    db = AsyncMock()

    # 模拟当前没有任何个人技能。
    db.smembers.return_value = set()

    # 模拟今天还没有运行过整理。
    db.hget.return_value = None

    path = "/api/skills/dream"

    with (

        # 为测试创建独立的 JWT 配置。
        patch.dict(
            os.environ,
            {
                "JWT_SECRET": token_hex(32),
                "JWT_ALGORITHM": "HS256",
            },
        ),

        # 使用独立的日期缓存。
        patch.object(
            trigger,
            "_last_dream_date",
            {},
        ),

        # 使用独立的锁。
        patch.object(
            trigger,
            "_locks",
            {},
        ),

        # 模拟报告使用的 Redis 客户端。
        patch.object(
            main.task_persistence,
            "get_redis_client",
            return_value=db,
        ) as connect,

        # 模拟技能发现。
        patch.object(
            main,
            "discover_skills",
            return_value={},
        ) as discover,

    ):

        # 生成测试用户的请求头。
        def headers(user):

            token = create_access_token(user)

            return {
                "Authorization": f"Bearer {token}",
            }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=main.app,
            ),
            base_url="http://test",
        ) as api:
            # 1. 未登录用户访问。
            response = await api.post(path)

            assert response.status_code == 401

            print("PASS: Authentication required")
            # 2. 创建 Alice 的身份认证请求头。
            alice = headers("alice")

            # 第一次整理。
            first = await api.post(
                path,
                headers=alice,
            )

            assert first.status_code == 200, first.text

            assert first.json()["status"] == "ok"

            assert "memory_key" in first.json()

            print("PASS: First dream request")
            # 模拟 Redis 中已经保存的摘要。
            db.hget.return_value = first.json()["summary"]

            # 3. Alice 再次请求整理。
            again = await api.post(
                path,
                headers=alice,
            )

            assert (
                again.json()["status"]
                == "already_run_today"
            )

            assert (
                again.json()["last_summary"]
                == first.json()["summary"]
            )

            # 不应该重复扫描技能目录。
            assert discover.await_count == 1

            print("PASS: Already run today")
            # 4. 强制执行。
            forced = await api.post(
                path,
                params={
                    "force": True,
                },
                headers=alice,
            )

            assert forced.json()["status"] == "ok"

            # 强制执行时应该重新加载技能目录。
            assert discover.await_count == 2

            print("PASS: Force dream")
            # 5. Bob 今天还没有执行过。
            db.hget.return_value = None

            bob = await api.post(
                path,
                headers=headers("bob"),
            )

            assert bob.json()["status"] == "ok"

            # 检查写入的 Redis Key 是否属于 Bob。
            expected_key = (
                SkillPersistence(db, "bob").prefix
                + ":dream:meta"
            )

            assert db.hset.await_args.args[0] == expected_key

            print("PASS: Personal skill isolation")
            # 6. 模拟 Redis 无法连接。
            connect.return_value = None

            failed = await api.post(
                path,
                headers=alice,
            )

            assert failed.status_code == 503

            print("PASS: Redis unavailable")

            print("PASS: SkillDreamer API")

if __name__ == "__main__":
    asyncio.run(test_dream_api())