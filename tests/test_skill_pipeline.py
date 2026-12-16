import asyncio
import json

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
from app.trajectory_store import TrajectoryStore
from app import dynamic_pipeline as pipe
from app import skill_router, skill_store
from app.delegation.sub_agent import SubAgent
from app.task_persistence import TaskItem, TaskPlan

async def test_skill_pipeline():
    """验证技能创建、动态路由、更新和下游注入。"""

    name = "leap-year-check"

    problem = "leapyear feb29"

    body = "Check February 29."

    addition = "Check 1900 and 2000 separately."

    def action(kind, **args):
        return json.dumps({
            "action": kind,
            "action_input": args,
        })

    replies = [
        # Reviewer 第一轮：创建技能
        action(
            "create_skill",
            problem=problem,
            name=name,
            description="leapyear feb29",
            body=body,
            tags=[
                "patch generation",
                "regression test",
            ],
        ),

        # Reviewer 第二轮：结束任务
        action("finalize"),

        # Fixer 第一轮：阅读技能
        action(
            "load_skill",
            name=name,
        ),

        # Fixer 第二轮：更新技能
        action(
            "update_skill",
            problem=problem,
            name=name,
            addition=addition,
        ),

        # Fixer 第三轮：结束任务
        action("finalize"),

        # Validator 第一轮：结束任务
        action("finalize"),
    ]

    agents = [
        "code-reviewer",
        "code-fixer",
        "test-validator",
    ]

    plan = TaskPlan(
        plan_id="test-plan",
        session_id="test-session",
        title="Skill integration test",
        todos=[
            TaskItem(
                title=agent,
                agent=agent,
                max_retries=0,
            )
            for agent in agents
        ],
    )

    with (
        TemporaryDirectory() as tmp,

        patch.object(
            skill_store,
            "USER_SKILLS_DIR",
            Path(tmp),
        ),

        patch.object(
            skill_router,
            "USER_SKILLS_DIR",
            Path(tmp),
        ),

        patch.object(
            skill_router,
            "_route_cache",
            {},
        ),

        patch.object(
            skill_router,
            "call_llm",
        ) as router_llm,

        patch.object(
            skill_router,
            "route_skill",
            wraps=skill_router.route_skill,
        ) as match,

        patch.object(
            pipe,
            "route_skill_cached",
            wraps=pipe.route_skill_cached,
        ) as refresh,

        patch.object(
            pipe,
            "_approve_agent_step",
            return_value=(True, None,None),
        ),

        patch.object(
            SubAgent,
            "_call_llm",
            side_effect=replies,
        ) as llm,

        patch.object(
            SubAgent,
            "_synthesize",
            return_value=("ok", {}),
        ),
    ):

        registry = pipe.AgentRegistry()

        result = await pipe.execute_agent_plan(
            session_id="test-session",
            description="Check leap years",
            code="def valid(year): return True",
            language="python",

            agent_plan=[
                {
                    "agent": agent,
                    "task": agent,
                    "title": agent,
                }
                for agent in agents
            ],

            persisted_plan=plan,

            task_persistence=AsyncMock(),

            registry=registry,

            isolation=pipe.ContextIsolation(),

            username="skill-test",
        )

        # 验证所有 Agent 均执行成功。
        assert result["completed_steps"] == agents, result
        # 验证执行轨迹。
        trajectory = result["trajectory"]

        assert len(trajectory) == 3

        assert trajectory[0]["agent"] == "code-reviewer"

        assert trajectory[0]["actions"] == [
            "create_skill",
            "finalize",
        ]

        assert trajectory[1]["agent"] == "code-fixer"

        assert trajectory[1]["actions"] == [
            "load_skill",
            "update_skill",
            "finalize",
        ]

        assert trajectory[2]["agent"] == "test-validator"

        assert trajectory[2]["actions"] == [
            "finalize",
        ]
        # 验证轨迹持久化。
        store = TrajectoryStore(
            storage_dir=Path(tmp) / "trajectories"
        )

        path = store.save_task_trajectory(
            task_id="task_test_001",
            session_id="test-session",
            status="completed",
            trajectory=trajectory,
            username="alice",
        )

        # 验证文件创建成功。
        assert path.exists()

        # 从磁盘重新读取。
        saved_data = json.loads(
            path.read_text(encoding="utf-8")
        )

        stats = saved_data["stats"]

        # 验证 Agent 执行次数。
        assert stats["attempt_count"] == 3

        assert stats["agent_counts"] == {
            "code-reviewer": 1,
            "code-fixer": 1,
            "test-validator": 1,
        }

        # 验证实际工具调用次数。
        assert stats["tool_count"] == 3

        assert stats["tool_counts"] == {
            "create_skill": 1,
            "load_skill": 1,
            "update_skill": 1,
        }

        # 本次测试没有触发重试。
        assert stats["retry_count"] == 0

        # 验证持久化前后的轨迹一致。
        assert saved_data["trajectory"] == trajectory
        # 测试当前用户能够查询自己的轨迹。
        record = store.get_trajectory(
            "alice",
            "task_test_001",
        )

        assert record is not None
        assert record.task_id == "task_test_001"
        assert record.stats.tool_count == 3

        # 测试其他用户无法查询 Alice 的轨迹。
        other_record = store.get_trajectory(
            "bob",
            "task_test_001",
        )

        assert other_record is None

        # 测试没有历史任务时的统计结果。
        empty_stats = store.get_stats("bob")

        assert empty_stats["task_count"] == 0
        assert empty_stats["attempt_count"] == 0

        # 再保存一个任务，测试跨任务统计。
        store.save_task_trajectory(
            task_id="task_test_002",
            session_id="test-session-2",
            status="failed",
            trajectory=trajectory,
            username="alice",
        )

        summary = store.get_stats("alice")

        assert summary["task_count"] == 2

        assert summary["attempt_count"] == 6

        assert summary["tool_count"] == 6

        assert summary["status_counts"] == {
            "completed": 1,
            "failed": 1,
        }

        print(
            json.dumps(
                summary,
                ensure_ascii=False,
                indent=2,
            )
        )

        print("PASS: Trajectory query and statistics")

        print(
            json.dumps(
                stats,
                ensure_ascii=False,
                indent=2,
            )
        )

        print(
            json.dumps(
                trajectory,
                ensure_ascii=False,
                indent=2,
            )
        )

        # 提取每次调用大模型时的系统提示词。
        prompts = [
            call.args[0][0]["content"]
            for call in llm.await_args_list
        ]

        # Fixer 应该获得 Reviewer 创建的技能。
        assert body in prompts[2]

        # 此时 Fixer 尚未追加新知识。
        assert addition not in prompts[2]

        # Validator 应该获得更新后的完整技能。
        assert body in prompts[5]

        assert addition in prompts[5]

        # 新建和更新各触发一次路由刷新。
        assert refresh.await_count == 2

        # 实际路由匹配只执行一次，第二次复用缓存。
        assert match.await_count == 1

        # 关键词足够匹配，不应该调用路由大模型。
        router_llm.assert_not_awaited()

        # 重新从磁盘加载技能。
        routes, catalog = await skill_router.load_routed_skills(
            registry,
            "skill-test",
        )

        # 检查版本号。
        assert catalog[name]["version"] == "1.0.1"

        # 检查持久化之后的正文。
        assert (
            routes["test-validator"][name]
            == body + "\n\n" + addition
        )

        print("PASS: Skill pipeline integration test")

if __name__ == "__main__":
    asyncio.run(test_skill_pipeline())