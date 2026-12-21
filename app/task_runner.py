import logging
from app.task_store import TaskStore
from graph.plan_execute import run_planner_graph, run_bugfix_graph
from datetime import datetime
from app.task_persistence import TaskPersistence
from typing import Any
from app.human_in_the_loop import HITLEvent
from app.context_isolation import create_context_isolation
from app.delegation.agent_registry import get_agent_registry
from app.dynamic_pipeline import run_dynamic_pipeline
from app.skill_router import discover_skills
from app.skill_persistence import SkillPersistence
from app.skill_dream_trigger import maybe_run_dream

import json
import asyncio

from app.trajectory_store import TrajectoryStore

logger = logging.getLogger(__name__)
task_persistence = TaskPersistence()
trajectory_store = TrajectoryStore()
# 当前活跃的task 避免同一会话重复排入后台
_active_task_ids: set[str] = set()

def _summarize_steps(
    step_results: list[dict[str, Any]],
    plan_attempt: int,
) -> tuple[list[str], list[str]]:
    current_results = [
        result
        for result in step_results
        if result.get("plan_attempt", 0) == plan_attempt
    ]

    completed_steps = []
    failed_steps = []

    for result in current_results:
        plan_step = result.get("plan_step", "")
        step_type = result.get("step_type")
        status = result.get("status")

        if status == "success" and not (
            step_type == "validate"
            and result.get("test_passed") is False
        ):
            completed_steps.append(plan_step)

        if status in {"error", "not_implemented"} or (
            step_type == "validate"
            and result.get("test_passed") is False
        ):
            failed_steps.append(plan_step)

    return (
        list(dict.fromkeys(completed_steps)),
        list(dict.fromkeys(failed_steps)),
    )
def _build_discussion_payload(
    discussion: Any,
) -> dict[str, Any] | None:
    if not isinstance(discussion, dict):
        return None

    consensus = discussion.get("consensus", {})

    if not isinstance(consensus, str):
        consensus = json.dumps(
            consensus,
            ensure_ascii=False,
        )

    return {
        "agreed": bool(discussion.get("agreed", False)),
        "consensus": consensus[:300],
        "rounds": discussion.get("rounds", 0),
    }

def reserve_task(task_id: str) -> bool:
    if task_id in _active_task_ids:
        return False

    _active_task_ids.add(task_id)
    return True


def release_task(task_id: str) -> None:
    _active_task_ids.discard(task_id)
async def _dream_after_task(
    username: str | None,
) -> None:
    """任务结束后，尝试整理公共和个人技能。"""

    # 1. 获取 Redis 客户端。
    client = await task_persistence.get_redis_client()

    if client is None:
        logger.warning(
            "Skip SkillDreamer: Redis unavailable"
        )
        return

    # 2. 获取当前 Agent 注册中心。
    registry = get_agent_registry()

    # 3. 整理指定存储空间的技能。
    async def run_scope(
        owner: str | None,
    ) -> None:

        # 创建对应存储空间的持久化对象。
        store = SkillPersistence(
            client,
            username=owner,
        )

        # 延迟加载技能目录。
        async def load_catalog():

            return await discover_skills(
                registry,
                username=owner,
                public_catalog=registry.public_skills,
            )

        # 执行每日触发判断。
        await maybe_run_dream(
            store,
            load_catalog,
        )

    # 4. 确定本次需要检查的存储空间。
    owners = (
        [None, username]
        if username
        else [None]
    )

    # 5. 分别尝试整理公共与个人技能。
    for owner in owners:

        try:
            await run_scope(owner)

        except Exception:
            logger.exception(
                "SkillDreamer failed for %s skills",
                "personal" if owner else "public",
            )
async def run_bugfix_task(
    task_store: TaskStore,
    task_id: str,
    resume_state: dict[str, Any] | None = None,
    task_reserved: bool = False,
) -> None:
    if not task_reserved and not reserve_task(task_id):
        logger.warning("Task %s is already running; duplicate run ignored", task_id)
        return

    try:
        await _run_bugfix_task_body(
            task_store,
            task_id,
            resume_state,
        )
    finally:
        release_task(task_id)


async def _run_bugfix_task_body(task_store: TaskStore, task_id: str, resume_state:dict[str,Any] | None = None) -> None:
    task = task_store.get(task_id)
    if task is None:
        logger.error("Task %s was not found before background execution", task_id)
        return
    try:
        resume_progress = 0.0
        if resume_state is not None:
            if resume_state.get("workflow") == "dynamic_delegation":
                total_steps = len(resume_state.get("agent_plan", []))
            else:
                total_steps = len(resume_state.get("plan", []))

            if total_steps:
                resume_progress = min(
                    resume_state.get("current_step", 0) / total_steps,
                    1.0,
                )

        task_store.update(
            task_id,
            {
                "status": "running",
                "progress": resume_progress,
            },
        )
        # 进度回调
        async def report_progress(state: dict[str, Any]) -> None:
            plan = state.get("plan", [])
            total_steps = len(plan)
            current_step = state.get("current_step", 0)
            progress = (
                min(current_step / total_steps, 1.0)
                if total_steps
                else 0.0
            )

            completed_steps, failed_steps = _summarize_steps(
                state.get("step_results", []),
                state.get("replan_count", 0),
            )

            try:
                task_store.update(
                    task_id,
                    {
                        "status": "running",
                        "progress": progress,
                        "plan_title": "Bugfix Plan-Execute Workflow",
                        "plan": plan,
                        "current_step": current_step,
                        "total_steps": total_steps,
                        "completed_steps": completed_steps,
                        "failed_steps": failed_steps,
                        "review_result": state.get("review_result"),
                        "analysis_result": state.get("analysis_result"),
                        "fix_result": state.get("fix_result"),
                        "validation_result": state.get("validation_result"),
                        "patch": state.get("patch"),
                        "fixed_code": state.get("fixed_code"),
                        "error": state.get("error"),
                    },
                )
            except Exception:
                logger.exception("Could not update progress for task %s", task_id)

        # 动态委派的进度回调
        async def report_dynamic_progress(
            state: dict[str, Any],
        ) -> None:
            plan = state.get("plan", [])
            total_steps = state.get("total_steps", 0)
            current_step = state.get("current_step", 0)

            agent_results = state.get("agent_results", {})

            review_result = agent_results.get("code-reviewer")
            analysis_result = agent_results.get("bug-analyzer")
            fix_result = agent_results.get("code-fixer")
            validation_result = agent_results.get("test-validator")
            discussion_result = _build_discussion_payload(
                agent_results.get("discussion")
            )
            fix_output = (
                fix_result.get("structured_output", {})
                if fix_result
                else {}
            )

            progress = (
                min(current_step / total_steps, 1.0)
                if total_steps
                else 0.0
            )

            failed_steps = state.get("failed_steps", [])
            error = (
                "; ".join(failed_steps)
                if failed_steps
                else None
            )

            try:
                task_store.update(
                    task_id,
                    {
                        "status": "running",
                        "progress": progress,
                        "plan_title": "Dynamic Agent Delegation",
                        "description": state["description"],
                        "plan": plan,
                        "current_step": current_step,
                        "total_steps": total_steps,
                        "completed_steps": state.get(
                            "completed_steps",
                            [],
                        ),
                        "failed_steps": failed_steps,
                        "review_result": review_result,
                        "analysis_result": analysis_result,
                        "fix_result": fix_result,
                        "validation_result": validation_result,
                        "discussion": discussion_result,
                        "patch": fix_output.get("patch", ""),
                        "fixed_code": fix_output.get(
                            "fixed_code",
                            "",
                        ),
                        "retry_count": state.get("retry_count", 0),
                        "max_retries": state.get("max_retries", 0),
                        "retrying": state.get("retrying", False),
                        "error": error,
                    },
                )
            except Exception:
                logger.exception(
                    "Could not update dynamic progress for task %s",
                    task_id,
                )

        async def publish_hitl_event(event: HITLEvent) -> None:
            updates: dict[str, Any] = {}

            # Agent 暂停并提出一个请求。
            if event.event_type == "interrupt":
                if event.data_request is not None:
                    request = event.data_request
                    updates = {
                        "approval_required": False,
                        "approval_id": None,
                        "data_request_id": request.request_id,
                        "data_question": request.question,
                    }

                elif event.request is not None:
                    request = event.request
                    updates = {
                        "approval_required": True,
                        "approval_id": request.request_id,
                        "data_request_id": None,
                        "data_question": None,
                    }

            # 用户已回答，或数据请求超时。
            elif (
                event.data_request is not None
                and event.event_type in {"resume", "timeout"}
            ):
                updates = {
                    "data_request_id": None,
                    "data_question": None,
                }
                if (
                        event.event_type == "resume"
                        and event.data_response is not None
                ):
                    updates["description"] = event.data_response.answer

            # 用户已审批、拒绝，或审批超时。
            elif (
                event.request is not None
                and event.event_type
                in {"approved", "rejected", "modified", "timeout"}
            ):
                updates = {
                    "approval_required": False,
                    "approval_id": None,
                }

            if updates:
                task_store.update(task_id, updates)

        if (
                resume_state is None
                or resume_state.get("workflow") == "dynamic_delegation"
        ):
            dynamic_result = await run_dynamic_pipeline(
                session_id=task["session_id"],
                description=task.get("description") or "",
                code=task["code"],
                language=task["language"],
                file_path=task.get("file_path") or "",
                task_persistence=task_persistence,
                registry=get_agent_registry(),
                isolation=create_context_isolation(),
                test_case=task.get("test_case") or "",
                mode=task.get("mode", "auto"),
                username=task.get("username"),
                resume_state=resume_state,
                on_progress=report_dynamic_progress,
                on_hitl_event=publish_hitl_event,
            )

            persisted_plan = dynamic_result.get("plan") or {}
            todos = persisted_plan.get("todos", [])

            # API 响应模型里的 plan 是字符串列表。
            plan = [
                f"{todo.get('agent', 'unknown')}: "
                f"{todo.get('title', '')}"
                for todo in todos
            ]

            agent_results = dynamic_result.get("agent_results", {})
            review_result = agent_results.get("code-reviewer")
            analysis_result = agent_results.get("bug-analyzer")
            fix_result = agent_results.get("code-fixer")
            validation_result = agent_results.get("test-validator")
            discussion_result = _build_discussion_payload(
                agent_results.get("discussion")
            )
            analysis_output = (
                analysis_result.get("structured_output", {})
                if analysis_result
                else {}
            )

            validation_planned = any(
                todo.get("agent") == "test-validator"
                for todo in todos
            )

            failed_steps = dynamic_result.get("failed_steps", [])
            test_passed = dynamic_result.get("test_passed")

            no_confirmed_bugs = (
                    analysis_result is not None
                    and analysis_result.get("success") is True
                    and isinstance(analysis_output, dict)
                    and analysis_output.get("confirmed_bugs") == []
            )

            has_step_failure = bool(failed_steps) or (
                validation_planned and test_passed is not True
            )

            if no_confirmed_bugs and not has_step_failure:
                final_status = "no_bugs_found"
            elif has_step_failure:
                final_status = "failed"
            else:
                final_status = "completed"

            error = dynamic_result.get("error")

            if final_status == "failed" and not error:
                error = (
                    "The dynamic workflow finished without "
                    "a successful validation result."
                )

            task_store.update(
                task_id,
                {
                    "status": final_status,
                    "progress": 1.0,
                    "plan_title": persisted_plan.get(
                        "title",
                        "Dynamic Agent Delegation",
                    ),
                    "plan": plan,
                    "current_step": len(todos),
                    "total_steps": len(todos),
                    "completed_steps": dynamic_result.get(
                        "completed_steps",
                        [],
                    ),
                    "failed_steps": failed_steps,
                    "review_result": review_result,
                    "analysis_result": analysis_result,
                    "fix_result": fix_result,
                    "validation_result": validation_result,
                    "discussion": discussion_result,
                    "patch": dynamic_result.get("patch"),
                    "fixed_code": dynamic_result.get("fixed_code"),
                    "test_passed": test_passed,
                    "error": error,
                    "completed_at": datetime.now().isoformat(),
                },
            )
            # 保存完整执行轨迹。
            try:
                path = await asyncio.to_thread(
                    trajectory_store.save_task_trajectory,

                    task_id=task_id,

                    session_id=task["session_id"],

                    status=final_status,

                    trajectory=dynamic_result["trajectory"],

                    username=task["username"],

                    success=dynamic_result["success"],

                    final_result=dynamic_result["final_result"],
                )

                logger.info(
                    "Saved trajectory to %s",
                    path,
                )

            except Exception:
                logger.exception(
                    "Failed to save trajectory for %s",
                    task_id,
                )
            return
        final_state = await run_bugfix_graph(
            code=task["code"],
            language=task["language"],
            test_case=task.get("test_case"),
            description=task.get("description"),
            session_id=task["session_id"],
            task_persistence=task_persistence,
            resume_state=resume_state,
            on_state=report_progress,
            username=task.get("username"),
            mode=task.get("mode", "auto"),
            on_hitl_event=publish_hitl_event,
        )
        analysis_result = final_state.get("analysis_result") or {}
        step_results = final_state.get("step_results", [])
        plan_attempt = final_state.get("replan_count", 0)

        current_attempt_results = [
            result
            for result in step_results
            if result.get("plan_attempt", 0) == plan_attempt
        ]

        plan = final_state.get("plan", [])

        validation_planned = any(
            result.get("step_type") == "validate"
            for result in current_attempt_results
        )

        has_step_failure = any(
            result.get("status") in {"error", "not_implemented"}
            or (
                    result.get("step_type") == "validate"
                    and result.get("test_passed") is False
            )
            for result in current_attempt_results
        )

        no_confirmed_bugs = (
                analysis_result.get("status") == "skipped"
                or (
                        analysis_result.get("status") == "success"
                        and not analysis_result.get("confirmed_bugs", [])
                )
        )

        if (
                no_confirmed_bugs
                and not final_state.get("error")
                and not has_step_failure
        ):
            final_status = "no_bugs_found"
        elif final_state.get("error") or has_step_failure:
            final_status = "failed"
        elif validation_planned and final_state.get("test_passed") is not True:
            final_status = "failed"
        else:
            final_status = "completed"

        completed_steps, failed_steps = _summarize_steps(
            step_results,
            plan_attempt,
        )
        error = final_state.get("error")
        if final_status == "failed" and not error:
            error = "The workflow finished without a successful validation result."

        task_store.update(
            task_id,
            {
                "status": final_status,
                "progress": 1.0,
                "plan_title": "Bugfix Plan-Execute Workflow",
                "plan": plan,
                "current_step": final_state.get("current_step", 0),
                "total_steps": len(plan),
                "completed_steps": list(dict.fromkeys(completed_steps)),
                "failed_steps": list(dict.fromkeys(failed_steps)),
                "review_result": final_state.get("review_result"),
                "analysis_result": final_state.get("analysis_result"),
                "fix_result": final_state.get("fix_result"),
                "validation_result": final_state.get("validation_result"),
                "patch": final_state.get("patch"),
                "fixed_code": final_state.get("fixed_code"),
                "error": error,
                "completed_at": datetime.now().isoformat(),
            },
        )
    except Exception as exc:
        logger.exception("Planner failed for task %s", task_id)

        task_store.update(
            task_id,
            {
                "status": "failed",
                "progress": 1.0,
                "error": str(exc),
                "failed_steps": ["bugfix_workflow"],
                "completed_at": datetime.now().isoformat(),
            },
        )
    finally:

        # 无论任务成功还是失败，
        # 都尝试执行每日技能整理。
        try:

            await _dream_after_task(
                task.get("username")
            )

        except Exception:

            # 技能整理异常不能影响原任务结果。
            logger.exception(
                "SkillDreamer setup failed for task %s",
                task_id,
            )