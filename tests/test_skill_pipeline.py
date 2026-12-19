import asyncio
import json
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, MagicMock, patch
from app.skill_persistence import SkillPersistence
from app.trajectory_store import TrajectoryStore
from app import dynamic_pipeline as pipe
from app import skill_router, skill_store
from app.delegation.sub_agent import SubAgent
from app.task_persistence import TaskItem, TaskPlan
from app.skill_loader import build_skill_tools
def check_after_restart(tmp, name, expected):
    """在全新的 Python 进程中检查技能恢复。"""

    async def verify():

        # 创建全新的 Agent 注册中心。
        registry = pipe.AgentRegistry()

        with (
            # 使用父进程创建的临时技能目录。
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

            # 避免调用真实大模型。
            patch.object(
                skill_router,
                "call_llm",
            ) as llm,
        ):
            # 验证新进程没有继承原来的路由缓存。
            assert name not in skill_router._route_cache

            # 重新发现并分配技能。
            routes, catalog = (
                await skill_router.load_routed_skills(
                    registry,
                    "skill-test",
                )
            )

            # 关键词已经足够匹配。
            llm.assert_not_awaited()

            # 验证恢复后的版本。
            assert catalog[name]["version"] == "1.0.1"

            # 验证重新路由成功。
            assert name in routes["test-validator"]

            # 从磁盘加载技能正文。
            skills = pipe.load_agent_skills(
                routes["test-validator"],
                catalog,
            )

            # 验证正文没有丢失。
            assert skills[name] == expected

            # 创建全新的 Validator。
            agent = SubAgent(
                definition=registry.get("test-validator"),
                task_prompt="Check leap years",
                extra_skills=skills,
            )

            # 验证正文真正进入了系统提示词。
            assert expected in agent._build_system_message()

            # 验证其他用户无法发现该个人技能。
            other = await skill_router.discover_skills(
                registry,
                "other-user",
            )

            assert name not in other

    asyncio.run(verify())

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
                "boundary check",
                "coverage validation",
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
        patch(
            "app.skill_loader.search_skill_vectors",
            return_value=[],
        ),
        patch(
            "app.skill_persistence.sync_skill_vector",
            new_callable=AsyncMock,
        ) as index_skill,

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
        # 模拟 Redis 客户端。
        client = AsyncMock()
        # 模拟 Redis Lua 脚本返回的计数。
        client.eval.return_value = 1

        # 初始状态下没有个人技能。
        client.smembers.return_value = set()

        client.hmget.return_value = [
            None,
            None,
            None,
        ]

        # 模拟 Redis Pipeline。
        batch = MagicMock()

        batch.execute = AsyncMock()

        client.pipeline = MagicMock()

        client.pipeline.return_value.__aenter__.return_value = batch

        # 模拟任务持久化对象。
        tasks = AsyncMock()

        tasks.get_redis_client.return_value = client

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

            task_persistence=tasks,

            registry=registry,

            isolation=pipe.ContextIsolation(),

            username="skill-test",
        )

        # 验证所有 Agent 均执行成功。
        assert result["completed_steps"] == agents, result
        # 验证个人技能持久化。
        personal_store = SkillPersistence(
            client,
            username="skill-test",
        )

        key = f"{personal_store.prefix}:meta:{name}"

        # 提取写入这个技能的所有元数据。
        writes = [
            call.kwargs["mapping"]
            for call in batch.hset.call_args_list
            if call.args[0] == key
        ]

        # Reviewer 创建、Fixer 更新。
        assert [
            item["version"]
            for item in writes
        ] == [
            "1.0.0",
            "1.0.1",
        ]

        # 应当提交两次 Pipeline。
        assert batch.execute.await_count == 2
        # 提取当前个人技能的全部使用记录。
        hits = [
            call
            for call in client.eval.await_args_list
            if call.args[2] == key
        ]

        # Fixer 自动加载一次。
        # Fixer 主动调用 load_skill 一次。
        # Validator 自动加载一次。
        assert len(hits) == 3, len(hits)

        print("PASS: Redis skill usage recording")

        # 创建和更新应当分别触发一次向量同步。
        assert [
            call.args[1]["version"]
            for call in index_skill.await_args_list
        ] == [
            "1.0.0",
            "1.0.1",
        ]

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

        # 验证技能名称已经分配给 Validator。
        assert name in routes["test-validator"]

        # 目录中不应该保存正文。
        assert all(
            "content" not in skill
            for skill in catalog.values()
        )

        # 确认已经生成 Checksum。
        assert len(catalog[name]["checksum"]) == 16

        # 通过真实的工具按需读取正文。
        tools = build_skill_tools(
            catalog,
            username="skill-test",
        )

        loaded = await tools["load_skill"](name)

        assert loaded["success"]

        # 验证读取到了更新后的完整正文。
        assert loaded["content"] == body + "\n\n" + addition
        # 模拟 Redis 已经保存了最新技能。
        client.smembers.return_value = {name}

        # 模拟 Redis 中保存的最新元数据与使用统计。
        client.hgetall.return_value = {
            **writes[-1],
            "hit_count": "3",
            "last_hit_at": hits[-1].args[3],
        }

        # 从 Redis 恢复。
        restored = await personal_store.restore_from_store(
            catalog,
        )

        assert restored[name]["version"] == "1.0.1"

        assert restored[name]["editable"] is True
        # 验证 Redis 中的统计信息已经恢复。
        assert restored[name]["hit_count"] == 3

        assert (
            restored[name]["last_hit_at"]
            == hits[-1].args[3]
        )

        print("PASS: Redis skill usage restoration")
        # 获取刚刚从 Redis 恢复的技能。
        skill = restored[name]

        # 初始状态没有归档。
        assert skill["archived_from"] == ""

        # 归档当前技能。
        assert await personal_store.archive_skill(skill)

        # 检查归档来源。
        assert skill["archived_from"] == "user"

        # 检查实际传递给 Redis 的操作。
        assert client.eval.await_args.args[-1] == "archive"

        # 模拟 Redis 已经保存归档标记。
        client.hgetall.return_value["archived_from"] = "user"

        # 重新从 Redis 恢复元数据。
        again = await personal_store.restore_from_store(
            catalog,
        )

        # 用恢复后的目录重新构建工具。
        tools = build_skill_tools(
            again,
            username="skill-test",
        )

        # 归档技能不应该出现在默认列表。
        assert tools["list_skills"]()["count"] == 0

        # 恢复技能。
        assert await personal_store.restore_skill(
            again[name]
        )

        # 验证 Redis 恢复操作。
        assert client.eval.await_args.args[-1] == "restore"

        # 归档标记已清除。
        assert again[name]["archived_from"] == ""

        # 恢复后可以重新出现在技能列表。
        assert tools["list_skills"]()["count"] == 1

        # 归档和恢复不应该丢失之前的使用统计。
        assert again[name]["hit_count"] == 3

        print("PASS: Skill archive and restore")
        # 创建全新的 Python 子进程。
        # 模拟新任务开始时，Redis 中技能已经归档。
        client.hgetall.return_value["archived_from"] = "user"

        # 清除之前任务的调用记录。
        client.eval.reset_mock()

        llm.reset_mock()

        # 模拟新的 Agent 决策。
        llm.side_effect = [

            # Fixer 主动读取归档技能。
            action("load_skill", name=name),

            # Fixer 完成。
            action("finalize"),

            # Validator 完成。
            action("finalize"),
        ]
        roles = [
            "code-fixer",
            "test-validator",
        ]

        second_plan = TaskPlan(
            plan_id="archive-plan",
            session_id="archive-session",
            title="Archive test",

            todos=[
                TaskItem(
                    title=r,
                    agent=r,
                    max_retries=0,
                )
                for r in roles
            ],
        )
        second = await pipe.execute_agent_plan(
            session_id="archive-session",

            description="Check leap years",

            code="def valid(year): return True",

            language="python",

            agent_plan=[
                {
                    "agent": r,
                    "title": r,
                    "task": r,
                }
                for r in roles
            ],

            persisted_plan=second_plan,

            task_persistence=tasks,

            registry=registry,

            isolation=pipe.ContextIsolation(),

            username="skill-test",
        )

        assert second["completed_steps"] == roles
        # 获取每次大模型调用时的系统提示词。
        prompts = [
            c.args[0][0]["content"]
            for c in llm.await_args_list
        ]

        assert len(prompts) == 3

        # Fixer 第一轮不应该自动获得归档技能。
        assert addition not in prompts[0]

        # Fixer 主动读取后，Validator 应该获得恢复后的正文。
        assert addition in prompts[2]
        # 只提取当前技能对应的 Redis 操作。
        calls = [
            c.args
            for c in client.eval.await_args_list
            if c.args[2] == key
        ]

        # 预期顺序：
        # 1. Fixer 主动读取，记录使用次数。
        # 2. 恢复归档技能。
        # 3. Validator 自动读取，记录使用次数。
        assert [
            len(args)
            for args in calls
        ] == [4, 6, 4], calls

        # 第二次操作必须是恢复。
        assert calls[1][-1] == "restore"

        print(
            "PASS: Explicit load restores archived skill for next agent"
        )

        child = multiprocessing.get_context(
            "spawn"
        ).Process(
            target=check_after_restart,
            args=(
                tmp,
                name,
                body + "\n\n" + addition,
            ),
        )

        # 启动子进程。
        child.start()

        # 等待子进程完成，最多等待 30 秒。
        await asyncio.to_thread(
            child.join,
            30,
        )

        # 超时保护。
        if child.is_alive():
            child.terminate()
            child.join()

            raise TimeoutError(
                "Skill restart test timed out"
            )

        # 子进程正常结束，说明全部断言通过。
        assert child.exitcode == 0, child.exitcode

        print(
            "PASS: Skill restart, prompt injection and user isolation"
        )

        print("PASS: Skill pipeline integration test")
async def test_semantic_decision():
    """验证语义相似度决策以及个人技能权限。"""

    catalog = {
        "division-check": {
            "name": "division-check",
            "description": "检查除零异常",
            "tags": ["python", "异常处理"],
            "scope": "user",
            "editable": True,
        }
    }

    tools = build_skill_tools(
        catalog,
        username="skill-test",
    )

    recommend = tools["recommend_skill_action"]

    with patch(
        "app.skill_loader.search_skill_vectors",
        new_callable=AsyncMock,
    ) as search:

        # 测试不同相似度区间及边界值。
        cases = [
            (0.20, "create"),
            (0.29, "create"),
            (0.30, "ambiguous"),
            (0.50, "ambiguous"),
            (0.6999, "ambiguous"),
            (0.70, "update"),
            (0.95, "update"),
        ]

        for similarity, expected in cases:

            search.return_value = [
                {
                    "name": "division-check",
                    "similarity": similarity,
                }
            ]

            result = await recommend(
                problem="python 分母为零",
            )

            assert result["mode"] == "semantic"

            assert result["action"] == expected, result

            if expected == "update":
                assert result["target_skill"] == "division-check"

            else:
                assert result["target_skill"] is None

            print(
                f"PASS: similarity={similarity}, "
                f"action={result['action']}"
            )

        # 高度匹配，但技能不可编辑。
        catalog["division-check"]["editable"] = False

        search.return_value = [
            {
                "name": "division-check",
                "similarity": 0.98,
            }
        ]

        result = await recommend(
            problem="处理分母为零的问题",
        )

        assert result["action"] == "ambiguous"

        assert result["target_skill"] is None

        print("PASS: Read-only skill protection")

        # 验证向量查询不可用时的关键词兜底。
        search.return_value = []

        result = await recommend(
            problem="python 异常处理",
        )

        assert result["mode"] == "keyword"

        print("PASS: Keyword fallback")

async def test_resolution():
    """测试语义搜索后的关键词二次判定。"""

    catalog = {}

    tools = build_skill_tools(
        catalog,
        username="skill-test",
    )

    recommend = tools["recommend_skill_action"]

    with patch(
        "app.skill_loader.search_skill_vectors",
    ) as search:

        cases = [
            # 标签强匹配。
            (
                "guide",
                ["deadlock", "concurrency"],
                "",
                True,
                "update",
                "keyword_overlap_strong",
            ),

            # 名称直接匹配。
            (
                "deadlock-guide",
                [],
                "",
                True,
                "update",
                "keyword_overlap_strong",
            ),

            # 标签和描述共同匹配。
            (
                "guide",
                ["deadlock"],
                "concurrency",
                True,
                "update",
                "keyword_overlap_moderate",
            ),

            # 只有一个标签匹配。
            (
                "guide",
                ["deadlock"],
                "",
                True,
                "ambiguous",
                None,
            ),

            # 完全没有匹配。
            (
                "guide",
                ["python"],
                "",
                True,
                "create",
                "keyword_no_overlap",
            ),

            # 名称匹配，但属于只读技能。
            (
                "deadlock-guide",
                [],
                "",
                False,
                "ambiguous",
                "keyword_overlap_strong",
            ),
        ]

        for (
            name,
            tags,
            desc,
            editable,
            expected,
            method,
        ) in cases:
            catalog[name] = {
                "name": name,
                "tags": tags,
                "description": desc,
                "editable": editable,
                "scope": "user",
            }

            search.return_value = [
                {
                    "name": name,
                    "similarity": 0.58,
                }
            ]

            result = await recommend(
                "死锁 并发"
            )

            assert result["action"] == expected, result

            assert result["resolve_method"] == method

            assert result["target_skill"] == (
                name if expected == "update" else None
            )

            print(
                f"PASS: {name}, "
                f"action={expected}, "
                f"method={method}"
            )

        # 测试候选技能重新排序。
        catalog["deadlock-guide"]["editable"] = True

        search.return_value = [
            {
                "name": "guide",
                "similarity": 0.60,
            },
            {
                "name": "deadlock-guide",
                "similarity": 0.50,
            },
        ]

        result = await recommend("死锁 并发")

        assert result["target_skill"] == "deadlock-guide"

        print("PASS: Candidate reranking")
async def test_router_scores():
    """验证分级关键词评分、置信度及路由降级。"""

    roles = dict.fromkeys(
        skill_router.AGENT_KEYWORD_TIERS,
        "",
    )

    score = skill_router._scored_match

    # 1. 只有三级关键词时不计分。
    result = score(
        "test",
        "",
        [],
        roles,
    )

    assert result.confidence == 0.0
    assert result.agents == []

    # 2. 一级关键词匹配，得分3。
    result = score(
        "boundary-check",
        "",
        [],
        roles,
    )

    assert result.confidence == 0.65
    assert "code-fixer" in result.agents

    # 3. 一级关键词和辅助词共同命中。
    result = score(
        "regression_test",
        "",
        [],
        roles,
    )

    assert result.confidence == 0.80
    assert "test-validator" in result.agents

    # 4. 多个关键词命中，高置信度。
    result = score(
        "unit-test",
        "regression test",
        [],
        roles,
    )

    assert result.confidence == 0.95

    # 5. 二级关键词加三级关键词。
    result = score(
        "patch-generation",
        "",
        [],
        roles,
    )

    assert result.method == "keyword:tier2+tier3"

    # 6. 验证排除词冲突。
    tags = [
        "patch generation",
        "regression test",
    ]

    result = score(
        "guide",
        "",
        tags,
        roles,
    )

    assert result.agents == []

    # 7. 关键词匹配失败后调用 LLM。
    with patch.object(
        skill_router,
        "_match_with_llm",
        return_value=["code-fixer"],
    ) as llm:

        result = await skill_router.route_skill(
            "guide",
            "",
            tags,
            roles,
        )

        assert result == ["code-fixer"]

        llm.assert_awaited_once()

        # 8. LLM 也没有获得有效结果。
        llm.return_value = []

        result = await skill_router.route_skill(
            "guide",
            "",
            [],
            roles,
        )

        assert result == ["bug-analyzer"]

    print("PASS: SkillRouter scoring and confidence")

async def test_llm_and_fallback():
    """验证大模型返回值解析和多信号离线兜底。"""

    roles = dict.fromkeys(
        skill_router.AGENT_KEYWORD_TIERS,
        "",
    )

    route = skill_router.route_skill

    fallback = skill_router._fallback_match

    with patch.object(
        skill_router,
        "call_llm",
    ) as llm:

        # 1. 关键词能够命中时，不应该调用大模型。
        result = await route(
            "boundary-check",
            "",
            [],
            roles,
        )

        assert result == ["code-fixer"]

        llm.assert_not_awaited()

        print("PASS: Keyword routing without LLM")

        # 2. 验证多种大模型返回格式。
        valid_replies = [

            # 标准 JSON。
            '["code-fixer"]',

            # 包含额外解释文字。
            '推荐结果 ["code-fixer"] 请参考',

            # Markdown 代码块。
            '```json\n["code-fixer"]\n```',

            # 包含未知角色。
            '["code-fixer", "unknown"]',

            # 包含重复角色。
            '["code-fixer", "code-fixer"]',
        ]

        for reply in valid_replies:

            llm.return_value = reply

            result = await route(
                "guide",
                "",
                [],
                roles,
            )

            assert result == ["code-fixer"], result

        print("PASS: LLM response parsing")

        # 3. 验证无法获得有效角色时的兜底。
        invalid_replies = [
            '[]',
            '["unknown"]',
            'invalid',
            '["code-fixer"',
        ]

        for reply in invalid_replies:

            llm.return_value = reply

            result = await route(
                "guide",
                "scan",
                [],
                roles,
            )

            assert result == ["code-reviewer"], result

        print("PASS: Invalid response fallback")

        # 4. 模拟大模型请求超时。
        llm.side_effect = asyncio.TimeoutError()

        result = await route(
            "guide",
            "scan",
            ["coverage"],
            roles,
        )

        # Reviewer 得2分，Validator 得3分。
        assert result == ["test-validator"]

        print("PASS: LLM timeout fallback")

    # 5. 标签中的动作词不参与动词评分。
    assert fallback(
        "guide",
        "",
        ["scan"],
        roles,
    ) == ["bug-analyzer"]

    # 6. 没有任何信号，且 Analyzer 不可用。
    assert fallback(
        "guide",
        "",
        [],
        {"code-fixer": ""},
    ) == []

    # 7. 只允许选择已注册的 Agent。
    assert fallback(
        "guide",
        "scan",
        ["coverage"],
        {"code-reviewer": ""},
    ) == ["code-reviewer"]

    print("PASS: Offline routing and available agents")
async def test_six_skill_tools():
    """验证六个 Skill 工具通过真实的 SubAgent 执行。"""

    # 四个 Agent 共享同一份技能目录。
    catalog = {}

    registry = pipe.AgentRegistry()

    name = "leap-year-check"

    problem = "leapyear feb29"

    addition = "Check 1900 and 2000 separately."

    async def run_agent(role, actions):
        """模拟大模型决策，实际执行 Agent 和工具。"""

        agent = SubAgent(
            definition=registry.get(role),
            task_prompt=problem,
            max_iterations=4,
            tools=build_skill_tools(
                catalog,
                username="tester",
            ),
        )

        # 构建模拟的大模型回复。
        replies = [
            json.dumps({
                "action": action,
                "action_input": args,
            })
            for action, args in actions + [
                ("finalize", {})
            ]
        ]

        with (
            patch.object(
                agent,
                "_call_llm",
                side_effect=replies,
            ),
            patch.object(
                agent,
                "_synthesize",
                return_value=("ok", {}),
            ),
        ):
            result = await agent.run()

        assert result.success

        steps = result.steps

        # 验证实际执行顺序。
        assert [s["action"] for s in steps] == [
            action for action, _ in actions
        ] + ["finalize"]

        # 除了 finalize，每一步都必须实际调用工具。
        assert all(
            s.get("tool_called")
            for s in steps[:-1]
        )

        # 返回各个工具的执行结果。
        return [
            s["result"]
            for s in steps[:-1]
        ]
    with (
        TemporaryDirectory() as tmp,

        # 将个人技能保存到临时目录。
        patch.object(
            skill_store,
            "USER_SKILLS_DIR",
            Path(tmp),
        ),

        # 模拟向量搜索无结果，使用关键词兜底。
        patch(
            "app.skill_loader.search_skill_vectors",
            return_value=[],
        ),
    ):
        # 第一阶段：Reviewer 查看目录、决策、创建。
        listed, decision, created = await run_agent(
            "code-reviewer",
            [
                ("list_skills", {}),

                ("recommend_skill_action", {
                    "problem": problem,
                }),

                ("create_skill", {
                    "problem": problem,
                    "name": name,
                    "description": problem,
                    "body": "Check February 29.",
                }),
            ],
        )

        assert listed["count"] == 0

        assert decision["action"] == "create"

        assert created["success"], created
        # 创建技能不会增加使用次数。
        assert catalog[name]["hit_count"] == 0

        print("PASS: Reviewer creates skill")
        # 第二阶段：Analyzer 搜索并阅读技能。
        found, original = await run_agent(
            "bug-analyzer",
            [
                ("search_skills", {
                    "query": problem,
                }),

                ("load_skill", {
                    "name": name,
                }),
            ],
        )

        assert found["results"][0]["name"] == name

        assert original["editable"]
        # Analyzer 搜索不计数，读取正文计数一次。
        assert catalog[name]["hit_count"] == 1
        print("PASS: Analyzer searches and loads skill")
        # 第三阶段：Fixer 更新技能。
        change = {
            "problem": problem,
            "name": name,
            "addition": addition,
        }

        denied, loaded, updated = await run_agent(
            "code-fixer",
            [
                # 故意直接更新，应该失败。
                ("update_skill", change),

                # 阅读原有技能。
                ("load_skill", {
                    "name": name,
                }),

                # 再次尝试更新。
                ("update_skill", change),
            ],
        )

        assert denied["error"] == (
            "Call load_skill before updating."
        )

        assert loaded["content"] == "Check February 29."

        assert updated["success"], updated

        assert updated["version"] != loaded["version"]
        # Fixer 读取一次，更新技能后保留原来的统计。
        assert catalog[name]["hit_count"] == 2

        print("PASS: Independent reading records")

        print("PASS: Fixer updates skill")
        # 第四阶段：Validator 阅读最新技能。
        (latest,) = await run_agent(
            "test-validator",
            [
                ("load_skill", {
                    "name": name,
                }),
            ],
        )

        assert latest["version"] == updated["version"]

        assert addition in latest["content"]

        # Validator 再读取一次。
        assert catalog[name]["hit_count"] == 3

        # 最近使用时间已经生成。
        assert catalog[name]["last_hit_at"]
        # 模拟动态流水线自动加载技能。
        skills = pipe.load_agent_skills(
            [name, name],
            catalog,
        )

        # 确认加载了最新正文。
        assert addition in skills[name]

        # 重复名称会被去重，因此只增加一次。
        assert catalog[name]["hit_count"] == 4

        # 构造一个校验值错误的技能。
        broken = {
            **catalog[name],
            "checksum": "invalid",
        }

        # 校验失败，无法加载正文。
        assert pipe.load_agent_skills(
            [name],
            {name: broken},
        ) == {}

        # 加载失败不增加使用次数。
        assert broken["hit_count"] == 4

        print("PASS: Skill usage tracking")

        print("PASS: Validator reads latest skill")

        print("PASS: Six Skill tools through SubAgent.run")

if __name__ == "__main__":
    asyncio.run(test_skill_pipeline())
    asyncio.run(test_semantic_decision())
    asyncio.run(test_resolution())
    asyncio.run(test_router_scores())
    asyncio.run(test_llm_and_fallback())
    asyncio.run(test_six_skill_tools())