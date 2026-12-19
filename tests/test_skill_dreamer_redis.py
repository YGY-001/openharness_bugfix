import asyncio

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from redis.asyncio import Redis

from app import skill_loader, skill_store
from app.offline_memory import SkillDreamer
from app.skill_persistence import SkillPersistence

async def test_lifecycle():
    """验证 Skill 从创建、使用到归档恢复的完整生命周期。"""

    user = "dream-test"

    name = "leap-year-check"

    # 固定测试开始时间。
    start = datetime(
        2026, 12, 1, 12,
        tzinfo=timezone.utc,
    )

    # 创建独立的 Redis 测试空间。
    prefix = f"qa:skill-dream:{uuid4().hex}"

    # 连接真实 Redis。
    db = Redis(
        host="127.0.0.1",
        port=6379,
        decode_responses=True,
    )

    try:

        # 验证 Redis 服务可用。
        await db.ping()

        with (
            TemporaryDirectory() as tmp,

            # 将个人技能写入临时目录。
            patch.object(
                skill_store,
                "USER_SKILLS_DIR",
                Path(tmp),
            ),

            # 控制技能创建时间。
            patch.object(
                skill_store,
                "datetime",
            ) as creation,

            # 控制技能使用时间。
            patch.object(
                skill_loader,
                "datetime",
            ) as usage,

            # 不调用真实 Embedding 服务。
            patch(
                "app.skill_loader.search_skill_vectors",
                return_value=[],
            ),

            # 不向真实 ChromaDB 写入数据。
            patch(
                "app.skill_persistence.sync_skill_vector",
            ),
        ):
            creation.now.return_value = start

            usage.now.return_value = start

            store = SkillPersistence(
                db,
                username=user,
            )

            # 覆盖默认的 Redis 前缀。
            store.prefix = prefix

            catalog = {}

            dreamer = SkillDreamer()
            # 构建真实的 Skill 工具。
            tools = skill_loader.build_skill_tools(
                catalog,
                username=user,
                personal_store=store,

                # 本次只记录使用次数，
                # 单独验证 Dreamer 的离线恢复能力。
                on_skill_loaded=store.record_usage,
            )

            # 通过真实创建工具创建技能。
            result = await tools["create_skill"](
                problem="leapyear feb29",
                name=name,
                description="leapyear feb29",
                body="Check February 29.",
            )

            assert result["success"], result

            # 第一次使用技能。
            first = await tools["load_skill"](name)

            assert first["success"]

            async def refresh():
                """重新从 Redis 读取最新技能状态。"""

                snapshot = await store.restore_from_store(
                    catalog,
                    strict=True,
                )

                # 更新测试使用的技能目录。
                catalog.update(snapshot)

                return snapshot[name]

            # 验证第一次读取已经成功计数。
            assert (await refresh())["hit_count"] == 1
            # 模拟七天后执行离线整理。
            kept = await dreamer.dream(
                store,
                catalog,
                start + timedelta(days=7),
            )

            # 恰好七天，不应该归档。
            assert kept["kept"] == [name]
            # 模拟八天后执行离线整理。
            cold = await dreamer.dream(
                store,
                catalog,
                start + timedelta(days=8),
            )

            # 应该成功归档。
            assert cold["archived"] == [name]

            # 验证 Redis 中的归档状态。
            assert (
               await refresh()
            )["archived_from"] == "user"

            # 已归档技能不应该出现在默认列表。
            assert tools["list_skills"]()["count"] == 0

            # 已归档技能不应该被自动加载。
            assert skill_loader.load_agent_skills(
                [name],
                catalog,
            ) == {}

            # 模拟第九天。
            wake = start + timedelta(days=9)

            # 将技能使用时间调整到第九天。
            usage.now.return_value = wake

            # 主动读取已经归档的技能。
            second = await tools["load_skill"](name)

            # 正文仍然可以完整读取。
            assert second["success"]

            assert second["content"] == first["content"]
            # 验证离线恢复前的中间状态。
            pending = await refresh()

            # 第二次读取已经成功计数。
            assert pending["hit_count"] == 2

            # 此时仍然处于归档状态。
            assert pending["archived_from"] == "user"

            # 最近使用时间已经更新。
            assert pending["last_hit_at"] == wake.isoformat()
            
            # 第九天再次执行离线整理。
            hot = await dreamer.dream(
                store,
                catalog,
                wake,
            )
            # 最近三天内被使用，应当恢复。
            assert hot["restored"] == [name]
            # 归档标记应该被清除。
            assert (
                       await refresh()
                   )["archived_from"] == ""
            # 技能重新出现在默认列表。
            assert tools["list_skills"]()["count"] == 1


            # 创建一个全新的持久化对象。
            reader = SkillPersistence(
                db,
                username=user,
            )

            # 指向同一个 Redis 测试空间。
            reader.prefix = prefix

            # 验证三个不同日期的整理报告。
            for report, date in [
                 (kept, "20261208"),
                 (cold, "20261209"),
                 (hot, "20261210"),
            ]:
                 key = f"skill:dream:{date}"

                 # 验证生成的报告 Key。
                 assert report["memory_key"] == key

                 # 从真实 Redis 读取报告。
                 saved = await reader.get_memory(key)

                 assert saved is not None

                 # 与原始返回结果进行比较。
                 assert {
                            **saved,
                            "memory_key": key,
                        } == report

                 print(saved["summary"])

            print("PASS: SkillDreamer lifecycle")

    finally:

        try:
            # 只查找本次测试创建的独立 Redis Key。
            keys = [
                key
                async for key in db.scan_iter(
                    match=f"{prefix}:*"
                )
            ]

            # 清理本次测试数据。
            if keys:
                print(
                    "Cleaned:",
                    await db.delete(*keys),
                )

        finally:
            # 关闭 Redis 连接。
            await db.aclose()

if __name__ == "__main__":
    asyncio.run(test_lifecycle())

