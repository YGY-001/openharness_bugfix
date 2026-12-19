import asyncio

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from app import task_runner as runner
from app import skill_dream_trigger as trigger
from app.skill_persistence import SkillPersistence

async def test_daily_trigger():
    """验证每日触发、强制执行和跨重启日期恢复。"""

    # 固定测试时间。
    now = datetime(
        2026, 12, 17, 12,
        tzinfo=timezone.utc,
    )

    # 模拟 Redis 客户端。
    db = AsyncMock()

    # 模拟 Redis 中保存的 Hash。
    dates = {}

    async def read(key, field):
        return dates.get(key, {}).get(field)

    async def write(key, mapping):
        dates[key] = mapping.copy()

    # 模拟 Redis 的 HGET 和 HSET。
    db.hget.side_effect = read

    db.hset.side_effect = write

    # 创建公共和个人存储空间。
    public = SkillPersistence(db)

    personal = SkillPersistence(
        db,
        username="tester",
    )

    run = trigger.maybe_run_dream

    with (
        # 使用独立的测试日期缓存。
        patch.object(
            trigger,
            "_last_dream_date",
            {},
        ) as cache,

        # 使用独立的测试锁。
        patch.object(
            trigger,
            "_locks",
            {},
        ),

        # 模拟 Dreamer 整理方法。
        patch.object(
            trigger.SkillDreamer,
            "dream",
        ) as dream,
    ):
        dream.return_value = {
            "summary": "ok",
        }

        # 第一次调用应该执行。
        assert await run(
            public,
            {},
            now=now,
        ) == {"summary": "ok"}

        # 验证执行日期和摘要。
        key = f"{public.prefix}:dream:meta"

        assert dates[key] == {
            "last_date": "2026-12-17",
            "last_summary": "ok",
        }
        # 同一天再次执行，应该直接跳过。
        assert await run(
            public,
            {},
            now=now,
        ) is None

        # 命中内存缓存，没有再次查询 Redis。
        assert db.hget.await_count == 1
        # 模拟服务重启，清除进程内存。
        cache.clear()

        # Redis 中仍然保留今天的日期。
        assert await run(
            public,
            {},
            now=now,
        ) is None

        # 内存清空后重新查询了 Redis。
        assert db.hget.await_count == 2

        # 实际整理仍然只执行过一次。
        assert dream.await_count == 1
        # 公共技能已经整理，
        # 个人技能仍然应该独立执行。
        assert await run(
            personal,
            {},
            now=now,
        ) is not None

        # 强制执行，跳过当天日期检查。
        assert await run(
            public,
            {},
            now=now,
            force=True,
        ) is not None

        # 公共首次、个人首次、公共强制执行。
        assert dream.await_count == 3

        # 模拟第二天。
        tomorrow = now + timedelta(days=1)

        # 模拟 Dreamer 执行异常。
        dream.side_effect = RuntimeError(
            "simulated failure"
        )

        try:
            await run(
                public,
                {},
                now=tomorrow,
            )

        except RuntimeError as exc:
            assert str(exc) == "simulated failure"

        else:
            raise AssertionError(
                "Expected dream failure"
            )

        # 整理失败，不能提前记录第二天的日期。
        assert dates[key]["last_date"] == "2026-12-17"

        # 恢复正常执行。
        dream.side_effect = None

        # 第二天仍然可以重新尝试整理。
        assert await run(
            public,
            {},
            now=tomorrow,
        ) is not None

        # 成功后才更新日期。
        assert dates[key]["last_date"] == "2026-12-18"

        print("PASS: daily trigger")

async def test_task_finished():
    """验证任务结束触发整理以及整理异常隔离。"""

    # 模拟用户提交的任务。
    task = {
        "session_id": "session-test",
        "username": "alice",
        "code": "pass",
        "language": "python",
    }

    # 模拟 TaskStore。
    tasks = MagicMock()

    tasks.get.return_value = task

    # 实际更新上面定义的任务字典。
    tasks.update.side_effect = (
        lambda task_id, changes: task.update(changes)
    )

    # 模拟 Redis 客户端。
    db = AsyncMock()

    db.hget.return_value = None

    with (

        # 清空日期缓存。
        patch.object(
            trigger,
            "_last_dream_date",
            {},
        ),

        # 使用独立测试锁。
        patch.object(
            trigger,
            "_locks",
            {},
        ),

        # 模拟 Redis 客户端。
        patch.object(
            runner.task_persistence,
            "get_redis_client",
            return_value=db,
        ),

        # 模拟技能发现。
        patch.object(
            runner,
            "discover_skills",
            return_value={},
        ) as discover,

        # 模拟动态流水线。
        patch.object(
            runner,
            "run_dynamic_pipeline",
        ) as pipeline,

        # 不写入真实执行轨迹文件。
        patch.object(
            runner.trajectory_store,
            "save_task_trajectory",
        ),

        # 模拟 Dreamer。
        patch.object(
            trigger.SkillDreamer,
            "dream",
        ) as dream,

        # 捕获异常日志。
        patch.object(
            runner.logger,
            "exception",
        ) as log,

    ):

        # 模拟 Bug 修复成功。
        pipeline.return_value = {
            "success": True,
            "trajectory": [],
            "final_result": {},
        }

        dream.return_value = {
            "summary": "ok",
        }

        # 1. Alice 第一次完成任务。
        await runner.run_bugfix_task(
            tasks,
            "task-1",
        )

        assert task["status"] == "completed"

        # 公共技能和 Alice 的个人技能分别整理一次。
        assert [
            c.args[0].prefix
            for c in dream.await_args_list
        ] == [
            SkillPersistence(db).prefix,

            SkillPersistence(
                db,
                username="alice",
            ).prefix,
        ]

        print("PASS: Public and personal dream")
        # 2. Alice 同一天再次完成任务。
        await runner.run_bugfix_task(
            tasks,
            "task-2",
        )

        # 不会重复执行整理。
        assert dream.await_count == 2

        # 不会重复扫描技能目录。
        assert discover.await_count == 2

        print("PASS: Skip repeated discovery")

        # 3. 换成一个新的用户。
        task["username"] = "bob"

        # 模拟 Dreamer 整理失败。
        dream.side_effect = RuntimeError(
            "dream failed"
        )

        await runner.run_bugfix_task(
            tasks,
            "task-3",
        )

        # 公共技能今天已经整理过，
        # 只有 Bob 的个人技能会尝试执行。
        assert dream.await_count == 3

        # Dreamer 失败不能改变原任务结果。
        assert task["status"] == "completed"

        assert task["error"] is None

        # 验证任务占用标记已经释放。
        assert "task-3" not in runner._active_task_ids

        # 验证整理失败已经记录日志。
        assert log.called

        print("PASS: Dream failure isolation")
        # 4. 模拟动态流水线本身执行失败。
        pipeline.side_effect = RuntimeError(
            "pipeline failed"
        )

        await runner.run_bugfix_task(
            tasks,
            "task-4",
        )

        # 上一次 Bob 的整理失败，没有记录成功日期，
        # 所以本次仍然会尝试执行。
        assert dream.await_count == 4

        # 原任务应保持失败状态。
        assert task["status"] == "failed"

        # 错误信息必须保留原来的业务异常。
        assert task["error"] == "pipeline failed"

        # 即使执行失败，也需要释放任务占用标记。
        assert "task-4" not in runner._active_task_ids

        print("PASS: Task failure still triggers dream")

        print("PASS: Task completion and dream isolation")

if __name__ == "__main__":
    asyncio.run(test_daily_trigger())
    asyncio.run(test_task_finished())