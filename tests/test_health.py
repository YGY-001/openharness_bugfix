import asyncio
from unittest.mock import Mock, patch

import httpx
from redis.exceptions import ConnectionError

from app import main
from tempfile import TemporaryDirectory

from app.task_persistence import (
    TaskPersistence,
    TaskItem,
    TaskStatus,
)

async def test_health():
    # 模拟正常工作的 Redis 客户端
    client = Mock()
    client.ping.return_value = True

    # 模拟运行过程中断开的 Redis 客户端
    broken = Mock()
    broken.ping.side_effect = ConnectionError("test")

    cases = [
        (client, "healthy", "connected"),
        (None, "degraded", "memory_fallback"),
        (broken, "degraded", "unavailable"),
    ]
    fake_stats = {
        "total_plans": 0,
        "pending_plans": 0,
        "completed_plans": 0,
        "storage_backend": "redis",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://test",
    ) as api:

        for backend, status, storage in cases:
            with (
                patch.object(
                    main.task_store,
                    "_redis",
                    backend,
                ),
                patch.object(
                    main.task_persistence,
                    "get_stats",
                    return_value=fake_stats,
                ),
            ):
                res = await api.get("/api/health")

                assert res.status_code == 200, res.text

                data = res.json()

                assert data["status"] == status
                assert data["redis"] == storage
                assert data["components"]["agent_registry"] == (
                    "active (4 agents)"
                )

                assert data["components"]["hitl_manager"] == "active"

                assert data["components"]["task_persistence"] == "redis"
                
                assert data["version"] == main.app.version
                assert data["uptime_seconds"] >= 0

                print("PASS", status, storage)
    with TemporaryDirectory() as folder:
        tp = TaskPersistence(storage_dir=folder)

        with (
            patch.object(
                tp,
                "_get_redis",
                return_value=None,
            ),
            patch.object(
                main,
                "task_persistence",
                tp,
            ),
            patch.object(
                main.task_store,
                "redis_status",
                return_value="connected",
            ),
        ):
            # 1. 初始状态没有计划
            assert (await tp.get_stats())["total_plans"] == 0

            # 2. 创建第一份计划
            plan = await tp.write_todos(
                session_id="s1",
                todos=[
                    TaskItem(
                        title="review",
                        agent="code-reviewer",
                    )
                ],
            )

            assert (await tp.get_stats())["pending_plans"] == 1

            # 3. 完成第一份计划
            await tp.update_todo(
                plan.plan_id,
                0,
                TaskStatus.COMPLETED,
            )

            # 4. 创建第二份计划
            other = await tp.write_todos(
                session_id="s2",
                todos=[
                    TaskItem(
                        title="fix",
                        agent="code-fixer",
                    )
                ],
            )

            # 5. 第二份计划执行失败
            await tp.update_todo(
                other.plan_id,
                0,
                TaskStatus.FAILED,
            )

            # 6. 通过健康检查接口读取统计结果
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app),
                base_url="http://test",
            ) as api:

                res = await api.get("/api/health")

                assert res.status_code == 200, res.text

                data = res.json()

                assert data["status"] == "degraded"

                assert data["stats"] == {
                    "total_plans": 2,
                    "pending_plans": 1,
                    "completed_plans": 1,
                    "storage_backend": "file",
                }

                print("PASS: plan stats")

if __name__ == "__main__":
    asyncio.run(test_health())