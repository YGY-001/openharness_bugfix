import logging
from typing import Any
from app.context_isolation import ContextIsolation
from app.delegation.agent_registry import AgentRegistry
from app.dynamic_agent_planner import (
    _build_todo_items,
    _plan_agents,
)
import asyncio
from app.task_persistence import TaskPersistence, TaskPlan
from collections.abc import Awaitable, Callable
from app.human_in_the_loop import HITLEventCallback, hitl_manager
from app.communication import AgentCommunicationBus, DiscussionProtocol
from app.llm_client import call_llm
from app.skill_loader import build_skill_tools, load_agent_skills
from app.skill_router import (
    load_routed_skills,
    route_skill_cached,
)
from app.delegation.agent_definition import AgentDefinition
from app.delegation.sub_agent import (
    SubAgent,
    SubAgentResult,
)
from app.context_compressor import ContextCompressor
from app.hierarchical_memory import HierarchicalMemory
from pathlib import Path

from app.backends.local import LocalFSBackend
from app.backends.composite import CompositeBackend
from datetime import datetime, timezone
from app.skill_persistence import SkillPersistence

logger = logging.getLogger("app.dynamic_pipeline")
ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]
workspace = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "workspace"
)

vfs = CompositeBackend(
    default=LocalFSBackend(root=workspace),
)

def _serialize_subagent_result(result: Any) -> dict[str, Any]:
    return {
        "agent_type": result.agent_type,
        "task_id": result.task_id,
        "success": result.success,
        "report": result.report,
        "structured_output": result.structured_output,
        "error": result.error,
        "duration": result.duration,
        "step_count": result.step_count,
    }

async def _run_discussion(
    session_id: str,
    results: dict[str, dict[str, Any]],
    pipeline_context: dict[str, Any],
    comm_bus: AgentCommunicationBus,
) -> dict[str, Any] | None:
    reviewer_result = results.get("code-reviewer") or {}

    if not reviewer_result.get("success"):
        return None

    try:
        protocol = DiscussionProtocol(
            comm_bus=comm_bus,
            llm_caller=lambda prompt: call_llm(prompt, max_tokens=4000),
        )

        discussion_result = await protocol.discuss(
            agent1="code-reviewer",
            agent2="bug-analyzer",
            topic="Bug 是否成立",
            initial_data={
                "agent1_view": reviewer_result.get("report", ""),
            },
            case_context={
                "code": pipeline_context.get("code", ""),
                "language": pipeline_context.get("language", ""),
                "description": pipeline_context.get("description", ""),
                "test_case": pipeline_context.get("test_case", ""),
            },
        )

        pipeline_context["discussion_consensus"] = (
            discussion_result.get("consensus", {})
        )

        logger.info(
            "Discussion finished for %s: agreed=%s, rounds=%s",
            session_id,
            discussion_result.get("agreed"),
            discussion_result.get("rounds"),
        )

        return discussion_result

    except Exception:
        logger.exception(
            "Reviewer-Analyzer discussion failed for %s",
            session_id,
        )
        return None

async def prepare_agent_plan(
    session_id: str,
    description: str,
    code: str,
    language: str,
    task_persistence: TaskPersistence,
    mode: str = "auto",
) -> tuple[list[dict[str, Any]], TaskPlan]:
    """生成 Agent 执行计划，并保存对应的待办计划。"""

    # agent_plan 保存具体任务指令，后续执行 Agent 时会使用它。
    agent_plan = await _plan_agents(
        description=description,
        code=code,
        language=language,
        mode=mode,
    )

    # TaskPlan 使用 TaskItem 记录步骤状态和依赖关系。
    todos = _build_todo_items(agent_plan)

    persisted_plan = await task_persistence.write_todos(
        session_id=session_id,
        todos=todos,
        title=f"修复 {description or '代码问题'}",
    )

    logger.info(
        "Prepared plan %s with %s agents: %s",
        persisted_plan.plan_id,
        len(agent_plan),
        [step["agent"] for step in agent_plan],
    )

    return agent_plan, persisted_plan

async def _request_missing_info(
    session_id: str,
    agent_name: str,
    step_index: int,
    on_hitl_event: HITLEventCallback | None,
) -> tuple[str | None, str | None]:
    """向用户请求 Bug 描述，并等待回答。"""

    if on_hitl_event is None:
        return None, "HITL data request requires an event callback."

    answer = None

    async for event in hitl_manager.data_interrupt(
        tool_name="request_missing_info",
        question="请补充这个 Bug 的期望行为、具体表现或复现条件。",
        expected_format="free_text",
        context={
            "session_id": session_id,
            "agent_type": agent_name,
            "step_index": step_index,
        },
    ):
        await on_hitl_event(event)

        if (
            event.event_type == "resume"
            and event.data_response is not None
        ):
            answer = event.data_response.answer.strip()

    if not answer:
        return None, "No user information was received for analysis."

    return answer, None



async def _approve_agent_step(
    session_id: str,
    agent_name: str,
    task_prompt: str,
    step_index: int,
    on_hitl_event: HITLEventCallback | None,
) -> tuple[bool, str | None, str | None]:
    """等待审批决定，并返回用户修改后的问题描述。"""

    agent_to_step_type = {
        "code-reviewer": "review",
        "bug-analyzer": "analyze",
        "code-fixer": "fix",
        "test-validator": "validate",
    }

    step_type = agent_to_step_type.get(
        agent_name,
        agent_name,
    )

    # 当前 Agent 不需要审批。
    if not hitl_manager.should_interrupt_node(step_type):
        return True, None, None

    if on_hitl_event is None:
        return (
            False,
            "HITL approval is required, but no event callback was provided.",
            None,
        )

    decision = None

    new_description = None

    async for event in hitl_manager.approval_interrupt(
        action=step_type,

        detail={
            "agent": agent_name,
            "task": task_prompt,
            "step_index": step_index,
        },

        severity="HIGH",

        current_state={
            "session_id": session_id,
            "step_index": step_index,
        },
    ):

        # 通知 TaskRunner 更新审批状态。
        await on_hitl_event(event)

        # 记录审批决定。
        if event.event_type in {
            "approved",
            "rejected",
            "modified",
            "timeout",
        }:
            decision = event.event_type

        # 提取用户修改的问题描述。
        if (
            event.event_type == "modified"
            and event.response is not None
        ):
            new_description = (
                event.response.modifications.get(
                    "description"
                )
            )

    # 普通批准。
    if decision == "approved":
        return True, None, None

    # 修改后批准。
    if (
        decision == "modified"
        and agent_name == "code-fixer"
        and isinstance(new_description, str)
        and 1 <= len(new_description.strip()) <= 10000
    ):
        return True, None, new_description.strip()

    # 拒绝、超时或者无效的修改。
    return (
        False,
        f"approval_{decision or 'missing'}: {agent_name}",
        None,
    )
async def execute_agent_plan(
    session_id: str,
    description: str,
    code: str,
    language: str,
    agent_plan: list[dict[str, Any]],
    persisted_plan: TaskPlan,
    task_persistence: TaskPersistence,
    registry: AgentRegistry,
    isolation: ContextIsolation,
    llm_config: dict[str, Any] | None = None,
    test_case: str = "",
    mode:str = "auto",
    username: str | None = None,
    resume_state: dict[str, Any] | None = None,
    on_progress: ProgressCallback | None = None,
    on_hitl_event: HITLEventCallback | None = None,
    code_path: str = "",
) -> dict[str, Any]:
    """依次运行计划中的 SubAgent，并更新持久化待办状态。"""

    root_boundary = isolation.create_root_boundary(
        user_id=session_id,
    )
    isolation.add_fact(root_boundary, "description", description)
    isolation.add_fact(root_boundary, "language", language)
    isolation.add_fact(root_boundary, "code_path", code_path)

    # 下游 Agent 会通过这个字典接收代码和前序 Agent 的报告。
    pipeline_context: dict[str, Any] = {
        "code": code,
        "language": language,
        "description": description,
        "file_path": code_path,
    }
    comm_bus = AgentCommunicationBus()

    for agent_name in registry.agent_types:
        comm_bus.register_agent(agent_name)

    # 获取 Redis 客户端。
    client = await task_persistence.get_redis_client()

    # 公共技能持久化对象。
    public_store = SkillPersistence(client)

    # 当前用户的个人技能持久化对象。
    personal_store = None

    if username:
        personal_store = SkillPersistence(
            client,
            username=username,
        )

    # 发现、恢复并分配技能。
    routed_skills, skill_catalog = await load_routed_skills(
        registry,
        username=username,
        personal_store=personal_store,
        public_store=public_store,
    )

    # 保存所有 Agent 的名称和角色描述。
    agent_roles = {
        definition.name: definition.description
        for definition in registry.list_all()
    }

    # 记录已经完成动态路由的有效技能版本。
    routed_versions = {
        name: skill.get("version")
        for name, skill in skill_catalog.items()
        if skill["scope"] != "main"
           and not skill.get("archived_from")
    }

    async def persist_usage(
            skill: dict[str, Any],
    ) -> None:
        """记录技能使用次数，并在命中归档技能时恢复。"""

        # 根据技能归属选择存储空间。
        store = (
            personal_store
            if skill["editable"]
            else public_store
        )

        if store is not None:

            # 记录本次使用。
            await store.record_usage(skill)

            # 已归档技能被成功读取后，恢复正常状态。
            if skill.get("archived_from"):
                await store.restore_skill(skill)

    async def refresh_skill_routes() -> None:
        """检测当前任务中新建或更新的技能，并刷新路由结果。"""

        for name, skill in skill_catalog.items():

            # 固定技能由 Agent 配置管理。
            if skill["scope"] == "main":
                continue

            # 归档技能不参与动态路由。
            if skill.get("archived_from"):
                # 清除之前记录的路由版本。
                routed_versions.pop(name, None)

                continue

            current_version = skill.get("version")

            # 已经处理过相同版本，无需重复路由。
            if (
                name in routed_versions
                and routed_versions[name] == current_version
            ):
                continue

            # 根据技能元数据进行匹配。
            matched_agents = await route_skill_cached(
                name=name,
                description=skill["description"],
                tags=skill["tags"],
                agent_roles=agent_roles,
            )

            # 清除该技能原来的分配结果。
            for assigned_skills in routed_skills.values():

                if name in assigned_skills:
                    assigned_skills.remove(name)

            # 重新分配技能名称。
            for agent_name in matched_agents:
                routed_skills.setdefault(
                    agent_name,
                    [],
                ).append(name)

            # 记录已经完成路由的新版本。
            routed_versions[name] = current_version

            logger.info(
                "[SkillRouter:%s] Refreshed %s version=%s -> %s",
                session_id,
                name,
                current_version,
                matched_agents,
            )

    async def prepare_agent_skills(
            definition: AgentDefinition,
    ) -> dict[str, str]:
        """为即将执行的 Agent 按需加载技能。"""

        # 检查前面的 Agent 是否创建或更新了技能。
        await refresh_skill_routes()

        # 获取动态分配的技能名称。
        names = routed_skills.get(
            definition.name,
            [],
        )

        # 合并动态技能和固定技能，按需读取正文。
        skills = await asyncio.to_thread(
            load_agent_skills,
            [*names, *definition.skills],
            skill_catalog,
        )
        # 成功加载的技能逐个持久化使用记录。
        for name in skills:
            await persist_usage(
                skill_catalog[name]
            )
        logger.info(
            "[SkillRouter:%s] Agent=%s skills=%s",
            session_id,
            definition.name,
            list(skills),
        )

        return skills

    if test_case:
        pipeline_context["test_case"] = test_case

    total_steps = len(agent_plan)

    is_resuming = resume_state is not None
    resume_state = resume_state or {}
    # 记录审批阶段是否修改过问题描述。
    description_changed = resume_state.get(
        "description_changed",
        False,
    )
    # 同一任务内共享摘要缓存。
    # 恢复任务时加载检查点中的缓存。
    summary_cache: dict[str, str] = dict(
        resume_state.get("summary_cache") or {}
    )
    # 初始化当前任务的分层记忆管理器。
    memory = None

    if username:
        if client is not None:
            memory = HierarchicalMemory(
                client=client,
                username=username,
                session_id=session_id,
                plan_id=persisted_plan.plan_id,
                language=language,
                code=code,
                test_case=test_case,
            )

    # 恢复短期摘要记忆。
    if is_resuming and memory is not None:
        summary_cache = await memory.restore_summaries(
            summary_cache
        )

    # 为每一个子 Agent 创建独立的压缩器。
    def make_compressor() -> ContextCompressor:

        return ContextCompressor(
            summary_cache=summary_cache,
            on_summary_saved=(
                memory.short.save
                if memory is not None
                else None
            ),
        )

    # 恢复已有执行轨迹，新任务则创建空列表。
    trajectory: list[dict[str, Any]] = list(
        resume_state.get("trajectory") or []
    )

    def record_attempt(
            result: SubAgentResult,
            phase: str,
            agent: SubAgent,
            plan_step: int,
    ) -> None:
        """记录一次子 Agent 的实际执行情况。"""

        trajectory.append({
            # Agent 基础信息
            "agent": result.agent_type,

            "run_id": result.task_id,

            "phase": phase,

            "plan_step": plan_step,

            # 当前 Agent 接收到的任务
            "task": agent.task_prompt,

            # 执行结果
            "success": result.success,

            "report": (result.report or "")[:500],

            "step_count": result.step_count,

            "test_passed": (
                    result.structured_output or {}
            ).get("test_passed"),

            # 执行耗时
            "duration": round(result.duration, 3),

            # 记录时间
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            # 上下文压缩统计
            "compression": dict(
                agent.compressor.stats
            ),

            # 实际调用过的工具
            "tool_calls": [
                step["action"]
                for step in result.steps
                if step.get("tool_called")
            ],

            # Agent 执行过的全部动作
            "actions": [
                step.get("action", "unknown")
                for step in result.steps
            ],
        })
    feedback_iteration = int(
        resume_state.get("feedback_iteration", 0)
    )
    max_feedback_iterations = int(
        resume_state.get("max_feedback_iterations", 2)
    )
    # current_step 表示已经处理完的步骤数。
    # 例如 current_step=2，意味着前两个步骤已经处理完。
    start_index = min(
        max(int(resume_state.get("current_step", 0)), 0),
        total_steps,
    )

    # 恢复已经保存的结果和步骤状态。
    results: dict[str, dict[str, Any]] = dict(
        resume_state.get("results") or {}
    )
    completed_steps: list[str] = list(
        resume_state.get("completed_steps") or []
    )
    failed_steps: list[str] = list(
        resume_state.get("failed_steps") or []
    )

    # 重建下游 Agent 需要读取的前序报告。
    for previous_agent, previous_result in results.items():
        pipeline_context[f"{previous_agent}_report"] = (
            previous_result.get("report") or ""
       )[:500]
        pipeline_context[f"{previous_agent}_output"] = (
                previous_result.get("structured_output") or {}
        )

    async def notify_progress(
        current_step: int,
        current_agent: str | None = None,
        mode: str = "auto",
        retry_count: int = 0,
        max_retries: int = 0,
        retrying: bool = False,
    ) -> None:
        if on_progress is None:
            return

        progress = (
            current_step / total_steps
            if total_steps
            else 0.0
        )

        progress_state = {
            "description": description,
            "plan_id": persisted_plan.plan_id,
            "plan": [
                f"{step['agent']}: {step['title']}"
                for step in agent_plan
            ],
            "current_step": current_step,
            "total_steps": total_steps,
            "progress": progress,
            "current_agent": current_agent,
            "completed_steps": list(completed_steps),
            "failed_steps": list(failed_steps),
            "agent_results": dict(results),
            "retry_count": retry_count,
            "max_retries": max_retries,
            "retrying": retrying,
            "trajectory": list(trajectory),
        }

        try:
            await on_progress(progress_state)
        except Exception:
            logger.exception("Progress callback failed")

    async def save_dynamic_checkpoint(current_step: int) -> None:
        await task_persistence.save_agent_state(
            session_id=session_id,
            state={
                "workflow": "dynamic_delegation",
                "done": False,
                "session_id": session_id,
                "username": username,
                "current_step": current_step,
                "plan_id": persisted_plan.plan_id,
                "agent_plan": agent_plan,
                "code": code,
                "code_path": code_path,
                "language": language,
                "description": description,
                "description_changed": description_changed,
                "test_case": test_case,
                "mode": mode,
                "feedback_iteration": feedback_iteration,
                "max_feedback_iterations": max_feedback_iterations,
                "completed_steps": list(completed_steps),
                "failed_steps": list(failed_steps),
                "trajectory": list(trajectory),
                "results": dict(results),
                "summary_cache": dict(summary_cache),
            },
        )

    await notify_progress(current_step=start_index)
    await save_dynamic_checkpoint(current_step=start_index)
    for index, step in enumerate(agent_plan):
        if index < start_index:
            continue
        agent_name = step["agent"]
        task_prompt = step["task"]

        logger.info(
            "Executing step %s/%s: %s",
            index + 1,
            len(agent_plan),
            agent_name,
        )

        await task_persistence.update_todo(
            plan_id=persisted_plan.plan_id,
            todo_index=index,
            status="in_progress",
        )
        await notify_progress(
            current_step=index,
            current_agent=agent_name,
        )
        definition = registry.get(agent_name)

        if definition is None:
            error_message = f"Unknown agent type: {agent_name}"
            failed_steps.append(agent_name)

            await task_persistence.update_todo(
                plan_id=persisted_plan.plan_id,
                todo_index=index,
                status="failed",
                error=error_message,
            )

            results[agent_name] = {
                "success": False,
                "report": "",
                "error": error_message,
            }
            await notify_progress(
                current_step=index + 1,
            )
            await save_dynamic_checkpoint(current_step=index + 1)
            continue
        if agent_name == "bug-analyzer" and not description.strip():
            additional_description, request_error = (
                await _request_missing_info(
                    session_id=session_id,
                    agent_name=agent_name,
                    step_index=index,
                    on_hitl_event=on_hitl_event,
                )
            )

            if request_error is not None:
                failed_steps.append(agent_name)

                failure_result = {
                    "agent_type": agent_name,
                    "success": False,
                    "report": "",
                    "error": request_error,
                }
                results[agent_name] = failure_result

                await task_persistence.update_todo(
                    plan_id=persisted_plan.plan_id,
                    todo_index=index,
                    status="failed",
                    result=failure_result,
                    error=request_error,
                )

                await notify_progress(current_step=index + 1)
                await save_dynamic_checkpoint(current_step=index + 1)
                continue

            description = additional_description
            pipeline_context["description"] = description
            isolation.add_fact(
                root_boundary,
                "description",
                description,
            )
        if agent_name == "bug-analyzer":
            discussion_result = results.get("discussion")

            if discussion_result is None:
                discussion_result = await _run_discussion(
                    session_id=session_id,
                    results=results,
                    pipeline_context=pipeline_context,
                    comm_bus=comm_bus,
                )

                if discussion_result is not None:
                    results["discussion"] = discussion_result
        approved, approval_error, new_description = (
            await _approve_agent_step(
                session_id=session_id,
                agent_name=agent_name,
                task_prompt=task_prompt,
                step_index=index,
                on_hitl_event=on_hitl_event,
            )
        )

        if not approved:
            failed_steps.append(agent_name)

            failure_result = {
                "agent_type": agent_name,
                "success": False,
                "report": "",
                "error": approval_error,
            }
            results[agent_name] = failure_result

            await task_persistence.update_todo(
                plan_id=persisted_plan.plan_id,
                todo_index=index,
                status="failed",
                result=failure_result,
                error=approval_error,
            )

            await notify_progress(current_step=index + 1)
            await save_dynamic_checkpoint(current_step=index + 1)
            continue
        # 用户修改了问题描述并批准执行。
        if new_description is not None:

            # 更新流水线当前使用的问题描述。
            description = new_description

            # 标记本次任务发生了描述修改。
            description_changed = True

            # 更新后续 Agent 的共享上下文。
            pipeline_context["description"] = description

            # 更新上下文隔离系统中的事实。
            isolation.add_fact(
                root_boundary,
                "description",
                description,
            )

            # 保存最新检查点。
            await save_dynamic_checkpoint(
                current_step=index
            )

            # 将修改后的描述同步给 TaskRunner。
            await notify_progress(
                current_step=index,
                current_agent=agent_name,
            )

        # 提醒后续 Agent，之前的分析结果基于旧描述。
        if description_changed:

            pipeline_context["approval_note"] = (
                "用户在修复前修改了问题描述。"
                "请以最新 description 为准，"
                "前面的报告与讨论基于旧描述，"
                "冲突时按新描述重新判断。"
            )
        context = {
            **pipeline_context,
            "step_index": index,
            "total_steps": len(agent_plan),
        }
        # 为 Fixer 查询历史修复经验。
        if agent_name == "code-fixer" and memory is not None:

            hint = await memory.build_fixer_hint(
                description
            )

            if hint:
                context["historical_hint"] = hint

                logger.info(
                    "Fixer memory hit: %s, count=%d",
                    hint["source"],
                    len(hint["strategies"]),
                )
        todo = persisted_plan.todos[index]
        retry_count = todo.retry_count
        max_retries = todo.max_retries

        result_data = None
        phase = "retry" if retry_count else "initial"
        last = trajectory[-1] if trajectory else {}

        if (
                is_resuming
                and index == start_index
                and agent_name == "test-validator"
                and "test-validator" in results
        ):
            previous = results["test-validator"]
            if last.get("phase") == "feedback_validate":
                result_data = previous
            elif last.get("phase") == "feedback_fix":
                if last.get("success"):
                    phase = "feedback_validate"
                    context["previous_validation_output"] = (
                            previous.get("structured_output") or {}
                    )
                    context["feedback_iteration"] = feedback_iteration
                else:
                    result_data = previous

        while result_data is None:
            if retry_count > 0:
                await notify_progress(
                    current_step=index,
                    current_agent=agent_name,
                    retry_count=retry_count,
                    max_retries=max_retries,
                    retrying=False,
                )
            # 每次执行之前获取最新的技能。
            agent_skills = await prepare_agent_skills(
                definition,
            )
            # 每次重试都新建 SubAgent，避免复用上一次的内部执行记录。
            sub_agent = SubAgent(
                definition=definition,
                task_prompt=task_prompt,
                context=context,
                llm_config=llm_config or {},
                max_iterations=4,
                compressor=make_compressor(),
                isolation=isolation,
                parent_boundary=root_boundary,
                extra_skills=agent_skills,
                tools=build_skill_tools(
                    skill_catalog,
                    username=username,
                    personal_store=personal_store,
                    on_skill_loaded=persist_usage,
                ),
            )

            result = await sub_agent.run()

            record_attempt(
                result,
                phase=phase,
                agent=sub_agent,
                plan_step=index + 1,
            )

            # Agent 成功，或重试次数已用完，就结束本步骤。
            if (
                    result.success
                    or not result.retryable
                    or retry_count >= max_retries
            ):
                result_data = _serialize_subagent_result(result)
                break

            # 这次失败，但还有重试机会。
            retry_count += 1
            phase = "retry"
            error_message = result.error or "SubAgent execution failed"

            logger.warning(
                "Agent %s failed; retry %s/%s: %s",
                agent_name,
                retry_count,
                max_retries,
                error_message,
            )

            await task_persistence.update_todo(
                plan_id=persisted_plan.plan_id,
                todo_index=index,
                status="in_progress",
                error=error_message,
                retry_count=retry_count,
            )
            retry_delay = min(2 ** (retry_count - 1), 30)
            logger.info(
                "Waiting %s seconds before retrying agent %s",
                retry_delay,
                agent_name,
            )
            await notify_progress(
                current_step=index,
                current_agent=agent_name,
                retry_count=retry_count,
                max_retries=max_retries,
                retrying=True,
            )
            await asyncio.sleep(retry_delay)

        results[agent_name] = result_data
        if agent_name == "test-validator" and result_data["success"]:
            validation_output = result_data.get("structured_output") or {}

            # 反馈循环会更新当前 Validator 结果，所以先把首次结果存好。
            pipeline_context["test-validator_report"] = (
                result_data.get("report") or ""
            )[:500]
            pipeline_context["test-validator_output"] = validation_output

            fixer_index = next(
                (
                    step_index
                    for step_index, plan_step in enumerate(agent_plan)
                    if plan_step["agent"] == "code-fixer"
                ),
                None,
            )

            fixer_step = (
                agent_plan[fixer_index]
                if fixer_index is not None
                else None
            )
            fixer_definition = (
                registry.get("code-fixer")
                if fixer_step is not None
                else None
            )

            # 让 Validator 待办在反馈循环期间保持进行中。
            await task_persistence.update_todo(
                plan_id=persisted_plan.plan_id,
                todo_index=index,
                status="in_progress",
                result=result_data,
            )

            while (
                    result_data["success"]
                    and validation_output.get("test_passed") is False
                    and feedback_iteration < max_feedback_iterations
                    and fixer_index is not None
                    and fixer_step is not None
                    and fixer_definition is not None
                    and results.get("code-fixer", {}).get("success") is True
            ):
                next_feedback_iteration = feedback_iteration + 1

                previous_fix_output = (
                        results.get("code-fixer", {}).get("structured_output") or {}
                )

                fixer_context = {
                    **pipeline_context,
                    "previous_fixed_code": previous_fix_output.get(
                        "fixed_code",
                        "",
                    ),
                    "previous_patch": previous_fix_output.get("patch", ""),
                    "test-validator_output": validation_output,
                    "previous_validation_output": validation_output,
                    "feedback_iteration": next_feedback_iteration,
                }

                feedback_task_prompt = (
                        fixer_step["task"]
                        + "\n\n上一版修复未通过 Validator。请根据上下文中的 "
                          "test-validator_output 修改 previous_fixed_code，"
                          "逐项处理验证指出的问题，并保留已经正确的修改。"
                )
                fixer_skills = await prepare_agent_skills(
                    fixer_definition,
                )
                feedback_fixer = SubAgent(
                    definition=fixer_definition,
                    task_prompt=feedback_task_prompt,
                    context=fixer_context,
                    llm_config=llm_config or {},
                    max_iterations=4,
                    compressor=make_compressor(),
                    isolation=isolation,
                    parent_boundary=root_boundary,
                    extra_skills=fixer_skills,
                    tools=build_skill_tools(
                        skill_catalog,
                        username=username,
                        personal_store=personal_store,
                        on_skill_loaded=persist_usage,
                    ),
                )

                revised_result = await feedback_fixer.run()

                record_attempt(
                    revised_result,
                    phase="feedback_fix",
                    agent=feedback_fixer,
                    plan_step=fixer_index + 1,
                )

                revised_result_data = _serialize_subagent_result(revised_result)

                if not revised_result.success:
                    results["code-fixer"] = revised_result_data

                    if "code-fixer" in completed_steps:
                        completed_steps.remove("code-fixer")
                    if "code-fixer" not in failed_steps:
                        failed_steps.append("code-fixer")

                    await task_persistence.update_todo(
                        plan_id=persisted_plan.plan_id,
                        todo_index=fixer_index,
                        status="failed",
                        result=revised_result_data,
                        error=revised_result.error or "Feedback Fixer failed",
                    )
                    await save_dynamic_checkpoint(current_step=index)
                    break

                feedback_iteration = next_feedback_iteration
                results["code-fixer"] = revised_result_data

                pipeline_context["code-fixer_report"] = (
                                                                revised_result.report or ""
                                                        )[:500]
                pipeline_context["code-fixer_output"] = (
                        revised_result.structured_output or {}
                )

                await task_persistence.update_todo(
                    plan_id=persisted_plan.plan_id,
                    todo_index=fixer_index,
                    result=revised_result_data,
                )
                await task_persistence.update_todo(
                    plan_id=persisted_plan.plan_id,
                    todo_index=index,
                    status="in_progress",
                    result=result_data,
                )

                # current_step=index 让恢复时从 Validator 这一步继续。
                await save_dynamic_checkpoint(current_step=index)

                validator_context = {
                    **pipeline_context,
                    "previous_validation_output": validation_output,
                    "feedback_iteration": feedback_iteration,
                }

                validator_skills = await prepare_agent_skills(
                    definition,
                )

                feedback_validator = SubAgent(
                    definition=definition,
                    task_prompt=task_prompt,
                    context=validator_context,
                    llm_config=llm_config or {},
                    max_iterations=4,
                    compressor=make_compressor(),
                    isolation=isolation,
                    parent_boundary=root_boundary,
                    extra_skills=validator_skills,
                    tools=build_skill_tools(
                        skill_catalog,
                        username=username,
                        personal_store=personal_store,
                        on_skill_loaded=persist_usage,
                    ),
                )

                result = await feedback_validator.run()
                record_attempt(
                    result,
                    phase="feedback_validate",
                    agent=feedback_validator,
                    plan_step=index + 1,
                )

                result_data = _serialize_subagent_result(result)
                results["test-validator"] = result_data

                validation_output = result.structured_output or {}
                pipeline_context["test-validator_report"] = (
                                                                    result.report or ""
                                                            )[:500]
                pipeline_context["test-validator_output"] = validation_output

                await task_persistence.update_todo(
                    plan_id=persisted_plan.plan_id,
                    todo_index=index,
                    status="in_progress",
                    result=result_data,
                )
                await save_dynamic_checkpoint(current_step=index)

        if result_data["success"]:
            completed_steps.append(agent_name)

            await task_persistence.update_todo(
                plan_id=persisted_plan.plan_id,
                todo_index=index,
                status="completed",
                result=result_data,
                retry_count=retry_count,
                error="",
            )
        else:
            failed_steps.append(agent_name)

            await task_persistence.update_todo(
                plan_id=persisted_plan.plan_id,
                todo_index=index,
                status="failed",
                result=result_data,
                error=result_data.get("error") or "SubAgent execution failed",
                retry_count=retry_count,
            )
        await notify_progress(
            current_step=index + 1,
        )
        # 让下一个 Agent 能读到当前 Agent 的报告。
        pipeline_context[f"{agent_name}_report"] = (
                                                           result_data.get("report") or ""
                                                   )[:500]
        pipeline_context[f"{agent_name}_output"] = (
                result_data.get("structured_output") or {}
        )
        await save_dynamic_checkpoint(current_step=index + 1)
    # 保存当前任务的长期事实记忆。
    if memory is not None:

        await memory.remember_fact(
            "code_path",
            code_path,
        )

        await memory.remember_fact(
            "language",
            language,
        )

        await memory.remember_fact(
            "success",
            str(not failed_steps),
        )
    # 任务执行完成后保存历史修复策略。
    if (
        memory is not None
        and not failed_steps
            and not description_changed
        and feedback_iteration == 0
    ):

        analyzer = results.get("bug-analyzer", {})
        fixer = results.get("code-fixer", {})
        validator = results.get("test-validator", {})

        analysis = analyzer.get("structured_output") or {}
        fix = fixer.get("structured_output") or {}
        validation = validator.get("structured_output") or {}

        strategy = analysis.get("fix_strategy")

        fixed_code = fix.get("fixed_code")

        if (
            analyzer.get("success") is True
            and fixer.get("success") is True
            and validator.get("success") is True

            and validation.get("test_passed") is True

            and analysis.get("confirmed_bugs")

            and isinstance(fixed_code, str)
            and fixed_code.strip()
            and fixed_code != code

            and isinstance(strategy, str)
            and strategy.strip()
        ):
            # 将长期记忆提交给后台写入队列。
            await memory.remember_strategy(
                description,
                strategy,
            )

    return {
        "plan_id": persisted_plan.plan_id,
        "agent_plan": agent_plan,
        "trajectory": trajectory,
        "results": results,
        "completed_steps": completed_steps,
        "failed_steps": failed_steps,
        "description": description,
        "feedback_iteration": feedback_iteration,
        "max_feedback_iterations": max_feedback_iterations,
    }

async def run_dynamic_pipeline(
    session_id: str,
    description: str,
    code: str,
    language: str,
    task_persistence: TaskPersistence,
    registry: AgentRegistry,
    isolation: ContextIsolation,
    llm_config: dict[str, Any] | None = None,
    test_case: str = "",
    on_progress: ProgressCallback | None = None,
    on_hitl_event: HITLEventCallback | None = None,
    mode: str = "auto",
    resume_state: dict[str, Any] | None = None,
    username: str | None = None,
    file_path: str = "",
) -> dict[str, Any]:
    """生成并执行动态 Agent 计划，然后保存和汇总结果。"""

    if resume_state is None:
        # 保存用户提交的原始代码
        code_path = (
                file_path
                or f"bugfix_input_{session_id}.{language or 'txt'}"
        )

        await vfs.write(code_path, code)

        logger.info(
            "Source code saved: %s",
            code_path,
        )

        # 新任务：生成新计划并保存。
        agent_plan, persisted_plan = await prepare_agent_plan(
            session_id=session_id,
            description=description,
            code=code,
            language=language,
            task_persistence=task_persistence,
            mode=mode,
        )
    else:
        # 恢复任务：沿用检查点里的原计划，不能重新规划。
        if resume_state.get("workflow") != "dynamic_delegation":
            raise ValueError("Unsupported workflow checkpoint")

        saved_agent_plan = resume_state.get("agent_plan")
        saved_plan_id = resume_state.get("plan_id")

        if not isinstance(saved_agent_plan, list) or not saved_plan_id:
            raise ValueError("Dynamic checkpoint is missing its saved plan")

        persisted_plan = await task_persistence.get_plan(saved_plan_id)

        if persisted_plan is None:
            raise ValueError(
                f"Saved plan not found: {saved_plan_id}"
            )

        agent_plan = saved_agent_plan

        # 检查点可能包含用户后来补充的描述，需要恢复它。
        description = resume_state.get("description", description)
        code = resume_state.get("code", code)
        language = resume_state.get("language", language)
        test_case = resume_state.get("test_case", test_case) or ""
        mode = resume_state.get("mode", mode)
        code_path = resume_state.get("code_path") or ""

    execution = await execute_agent_plan(
        session_id=session_id,
        description=description,
        code=code,
        language=language,
        code_path=code_path,
        agent_plan=agent_plan,
        persisted_plan=persisted_plan,
        task_persistence=task_persistence,
        registry=registry,
        isolation=isolation,
        llm_config=llm_config,
        test_case=test_case,
        mode=mode,
        resume_state=resume_state,
        on_progress=on_progress,
        on_hitl_event=on_hitl_event,
        username=username,
    )
    feedback_iteration = execution.get("feedback_iteration", 0)
    max_feedback_iterations = execution.get(
        "max_feedback_iterations",
        2,
    )
    results = execution["results"]

    # 从各 Agent 的结构化输出里提取最终修复和验证信息。
    fixer_result = results.get("code-fixer", {})
    fixer_output = fixer_result.get("structured_output") or {}

    validator_result = results.get("test-validator", {})
    validator_output = validator_result.get("structured_output") or {}

    analyzer_result = results.get("bug-analyzer") or {}

    # 构建任务最终结果摘要。
    final_result = {
        "bug_type": "multi-agent-fix",

        "bug_location": code_path,

        "root_cause": (
            analyzer_result.get("report") or ""
        )[:200],

        "fix_suggestion": (
            fixer_result.get("report") or ""
        )[:200],
    }

    report_sections = []

    for step in agent_plan:
        agent_name = step["agent"]
        result = results.get(agent_name, {})

        report_sections.append(
            f"## {step['title']}\n\n"
            f"{result.get('report', 'No report')}"
        )

    report = "\n\n".join(report_sections)
    failed_steps = execution["failed_steps"]
    completed_steps = execution["completed_steps"]
    description = execution.get("description", description)
    # 重新读取计划，拿到 update_todo() 更新后的最新状态。
    final_plan = await task_persistence.get_plan(
        persisted_plan.plan_id
    )

    # 保存一份轻量的会话状态快照，供后续恢复或查看。
    state_snapshot = {
        "session_id": session_id,
        "trajectory": execution["trajectory"],
        "description": description,
        "code": code[:1000],
        "code_path": code_path,
        "language": language,
        "plan_id": persisted_plan.plan_id,
        "agent_plan": agent_plan,
        "completed_steps": completed_steps,
        "failed_steps": failed_steps,
        "workflow": "dynamic_delegation",
        "done": True,
        "current_step": len(agent_plan),
        "test_case": test_case,
        "mode": mode,
        "username": username,
        "results": {
            agent_name: {
                "success": result.get("success", False),
                "report": (result.get("report") or "")[:300],
                "error": result.get("error"),
            }
            for agent_name, result in results.items()
        },
    }

    await task_persistence.save_agent_state(
        session_id=session_id,
        state=state_snapshot,
    )

    return {
        "session_id": session_id,
        "plan_id": persisted_plan.plan_id,
        "status": "completed" if not failed_steps else "partial",
        "success": not failed_steps,
        "final_result": final_result,
        "test_passed": validator_output.get("test_passed", False),
        "report": report,
        "patch": fixer_output.get("patch", ""),
        "fixed_code": fixer_output.get("fixed_code", ""),
        "completed_steps": completed_steps,
        "failed_steps": failed_steps,
        "agent_results": results,
        "plan": final_plan.to_dict() if final_plan else None,
        "error": "; ".join(failed_steps) if failed_steps else None,
        "workflow": "dynamic_delegation",
        "done": True,
        "current_step": len(agent_plan),
        "agent_plan": agent_plan,
        "trajectory": execution["trajectory"],
        "test_case": test_case,
        "mode": mode,
        "max_feedback_iterations":max_feedback_iterations,
        "feedback_iteration":feedback_iteration,
        "results": results,
    }
