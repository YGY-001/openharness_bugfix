import logging
from collections.abc import Awaitable, Callable
from typing import Any
from app.agent_state import BugFixState
from app.agents.reviewer import reviewer_handler
from app.agents.analyzer import analyzer_handler
from app.agents.fixer import fixer_handler
from app.agents.validator import validator_handler
from app.agents.preprocessor import preprocess_handler
from app.human_in_the_loop import HITLEventCallback, hitl_manager
logger = logging.getLogger(__name__)

StepHandler = Callable[[BugFixState], Awaitable[dict[str, Any]]]

STEP_HANDLERS: dict[str, StepHandler] = {
    "preprocess": preprocess_handler,
    "review": reviewer_handler,
    "analyze": analyzer_handler,
    "fix":fixer_handler,
    "validate":validator_handler
}


def parse_step_type(plan_step: str) -> str:
    text = plan_step.lower()

    if "preprocess" in text:
        return "preprocess"
    if "review" in text:
        return "review"
    if "analyze" in text or "analysis" in text:
        return "analyze"
    if "fix" in text or "patch" in text:
        return "fix"
    if "validate" in text or "test" in text:
        return "validate"

    return "unknown"


async def executor_node(state: BugFixState,
                        on_hitl_event: HITLEventCallback | None = None,
                        ) -> dict[str, Any]:
    plan = state.get("plan", [])
    current_step = state.get("current_step", 0)

    if current_step >= len(plan):
        return {"done": True}

    current_plan = plan[current_step]
    step_type = parse_step_type(current_plan)

    logger.info(
        "Executor step %s/%s: %s",
        current_step + 1,
        len(plan),
        current_plan,
    )

    if hitl_manager.should_interrupt_node(step_type):
        logger.info(
            "HITL configured before node: %s",
            step_type,
        )

    handler = STEP_HANDLERS.get(step_type)
    additional_description: str | None = None
    if handler is None:
        result = {
            "status": "not_implemented",
            "error": f"No handler registered for step type: {step_type}",
        }
    else:
        try:
            handler_state = state

            if step_type == "analyze" and not state.get("description"):
                if on_hitl_event is None:
                    raise RuntimeError(
                        "A HITL event callback is required for data requests."
                    )

                async for event in hitl_manager.data_interrupt(
                        tool_name="request_missing_info",
                        question="请补充这个 Bug 的期望行为或复现条件。",
                        expected_format="free_text",
                        context={
                            "step_type": step_type,
                            "current_step": current_step,
                        },
                ):
                    await on_hitl_event(event)

                    if (
                            event.event_type == "resume"
                            and event.data_response is not None
                    ):
                        additional_description = (
                            event.data_response.answer.strip()
                        )

                if not additional_description:
                    raise RuntimeError(
                        "No user information was received for analysis."
                    )

                handler_state = {
                    **state,
                    "description": additional_description,
                }
            should_gate = hitl_manager.should_interrupt_node(step_type)

            logger.warning(
                "HITL_GATE_CHECK step=%s enabled=%s callback=%s configured=%s",
                step_type,
                should_gate,
                on_hitl_event is not None,
                hitl_manager.get_interrupt_before_nodes(),
            )
            approval_decision = "approved"

            if should_gate:
                if on_hitl_event is None:
                    raise RuntimeError(
                        "HITL is enabled for this node, "
                        "but no event callback was provided."
                    )

                approval_decision = None

                async for event in hitl_manager.approval_interrupt(
                        action=step_type,
                        detail={
                            "plan_step": current_plan,
                            "step_type": step_type,
                            "current_step": current_step,
                        },
                        severity="HIGH",
                        current_state={
                            "username": state.get("username"),
                            "current_step": current_step,
                        },
                ):
                    await on_hitl_event(event)

                    if event.event_type in {
                        "approved",
                        "rejected",
                        "modified",
                        "timeout",
                    }:
                        approval_decision = event.event_type

            if approval_decision == "approved":
                result = await handler(handler_state)
            else:
                result = {
                    "status": "error",
                    "error": (
                        f"approval_{approval_decision or 'missing'}: "
                        f"Fix step was not approved: {current_plan}"
                    ),
                }

        except Exception as exc:
            logger.exception("Executor step failed: %s", current_plan)
            result = {
                "status": "error",
                "error": str(exc),
            }

    updates: dict[str, Any] = {
        "current_step": current_step + 1,
        "step_results": [
            {
                "plan_step": current_plan,
                "step_type": step_type,
                "plan_attempt": state.get("replan_count", 0),
                **result,
            }
        ],
    }
    if additional_description is not None:
        updates["description"] = additional_description
    if result.get("status") in {"error", "not_implemented"}:
        updates["error"] = result.get("error", "executor_step_failed")

    if step_type == "review":
        updates["review_result"] = result
    elif step_type == "analyze":
        updates["analysis_result"] = result
        updates["bug_location"] = result.get("bug_location")
        updates["bug_type"] = result.get("bug_type")
    elif step_type == "fix":
        updates["fix_result"] = result
        updates["patch"] = result.get("patch")
        updates["fixed_code"] = result.get("fixed_code")
    elif step_type == "validate":
        updates["validation_result"] = result
        updates["test_passed"] = result.get("test_passed")

    return updates