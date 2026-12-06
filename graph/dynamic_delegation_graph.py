from __future__ import annotations
import operator

from langgraph.graph import END, StateGraph
from langgraph.types import Overwrite
from typing import Annotated, Any, TypedDict
import logging

logger = logging.getLogger("graph.dynamic_delegation")
import json
import re

import httpx

from app.llm_client import get_api_config

class DelegationState(TypedDict, total=False):
    """动态委派流程在各个 LangGraph 节点之间传递的状态。"""

    # 输入
    code: str
    language: str
    test_case: str

    # 计划与子 Agent 的执行进度
    plan: list[dict[str, Any]]
    current_step: int
    sub_results: Annotated[list[dict[str, Any]], operator.add]

    # 汇总结果
    fixed_code: str
    patch: str
    report: str
    test_passed: bool

    # 循环控制与错误信息
    done: bool
    error: str
    replan_count: int
    iteration_count: int

    # 模型配置
    llm_config: dict[str, Any]


def create_initial_state(
    code: str,
    language: str = "java",
    test_case: str = "",
    llm_config: dict[str, Any] | None = None,
) -> DelegationState:
    """创建动态委派图的初始状态。"""

    return {
        "code": code,
        "language": language,
        "test_case": test_case,
        "plan": [],
        "current_step": 0,
        "sub_results": [],
        "fixed_code": "",
        "patch": "",
        "report": "",
        "test_passed": False,
        "done": False,
        "error": "",
        "replan_count": 0,
        "iteration_count": 0,
        "llm_config": llm_config or {},
    }
async def orchestrator_node(
    state: DelegationState,
) -> dict[str, Any]:
    """生成或重生成子 Agent 执行计划。"""

    code = state.get("code", "")
    language = state.get("language", "java")
    replan_count = state.get("replan_count", 0)

    if replan_count > 0 and state.get("error"):
        plan = await _replan(state)
    else:
        plan = await _generate_plan(
            code,
            language,
            state.get("llm_config", {}),
        )

    logger.info(
        "[Orchestrator] Generated plan with %s tasks",
        len(plan),
    )

    for index, step in enumerate(plan):
        logger.info(
            "Step %s: %s — %s",
            index + 1,
            step.get("agent_type"),
            step.get("task", "")[:60],
        )

    return {
        "plan": plan,
        "current_step": 0,
        "sub_results": Overwrite(value=[]),
        "done": False,
        "error": "",
        "iteration_count": state.get("iteration_count", 0) + 1,
    }


async def _generate_plan(
    code: str,
    language: str,
    llm_config: dict[str, Any],
) -> list[dict[str, Any]]:
    """优先尝试 LLM 规划，失败时使用默认计划。"""

    default_plan = [
        {
            "agent_type": "code-reviewer",
            "task": (
                f"审查以下{language}代码，识别潜在 Bug、安全漏洞"
                "和代码质量问题；输出问题位置、严重级别和修复建议。"
            ),
            "context": {"code": code, "language": language},
            "depends_on": -1,
        },
        {
            "agent_type": "bug-analyzer",
            "task": (
                "分析代码审查发现的问题，判断真假阳性、追溯根因、"
                "评估影响范围并推荐修复方案。"
            ),
            "context": {"code": code, "language": language},
            "depends_on": 0,
        },
        {
            "agent_type": "code-fixer",
            "task": (
                "根据根因分析生成精确补丁，遵循最小化修改原则，"
                "保持原代码风格。"
            ),
            "context": {"code": code, "language": language},
            "depends_on": 1,
        },
        {
            "agent_type": "test-validator",
            "task": (
                "验证修复代码，检查测试、回归问题、副作用，"
                "确认已发现的问题是否修复。"
            ),
            "context": {"code": code, "language": language},
            "depends_on": 2,
        },
    ]
    default_config = get_api_config()

    if (
            llm_config.get("api_key")
            or llm_config.get("openai_api_key")
            or default_config["api_key"]
    ):
        try:
            llm_plan = await _llm_plan(code, language, llm_config)

            if llm_plan:
                return llm_plan

        except Exception as exc:
            logger.warning(
                "[Orchestrator] LLM planning failed, using heuristic: %s",
                exc,
            )

    return default_plan

async def _llm_plan(
    code: str,
    language: str,
    llm_config: dict[str, Any],
) -> list[dict[str, Any]] | None:
    """调用模型生成动态委派计划。"""

    default_config = get_api_config()

    api_key = (
        llm_config.get("api_key")
        or llm_config.get("openai_api_key")
        or default_config["api_key"]
    )
    base_url = (
        llm_config.get("base_url")
        or llm_config.get("openai_base_url")
        or default_config["base_url"]
    ).rstrip("/")
    model = llm_config.get("model") or default_config["model"]

    if not api_key:
        return None

    prompt = f"""你是一个代码 Bug 修复任务规划器。请为以下代码制定修复计划。

    可用的 Agent 类型:
    1. code-reviewer — 代码审查，识别潜在 Bug
    2. bug-analyzer — 分析 Bug 根因
    3. code-fixer — 生成修复补丁
    4. test-validator — 验证修复
    
    语言: {language}
    代码:
    ```{language}
    {code[:2000]}
    ```
    请输出 JSON 数组，每个任务包含:
    - agent_type: 上面列出的 Agent 类型
    - task: 分配给该 Agent 的具体任务
    - depends_on: 依赖的计划步骤索引；-1 表示没有前置依赖
    例如:
    [
    {{"agent_type": "code-reviewer", "task": "审查代码中的空指针风险", "depends_on": -1}},
    {{"agent_type": "bug-analyzer", "task": "分析空指针的根因", "depends_on": 0}}
    ]
    
    只输出 JSON 数组，不要附加其他内容。"""

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": prompt,
            }
        ],
        "max_tokens": 1000,
        "temperature": 0.3,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json=payload,
        )

    if response.status_code != 200:
        logger.warning(
            "[Orchestrator] Planning API returned HTTP %s",
            response.status_code,
        )
        return None

    data = response.json()
    choices = data.get("choices") or []

    if not choices:
        logger.warning("[Orchestrator] Planning API returned no choices")
        return None

    choice = choices[0]
    message = choice.get("message") or {}
    content = message.get("content")

    if not isinstance(content, str) or not content.strip():
        logger.warning(
            "[Orchestrator] Planning API returned empty content; "
            "finish_reason=%s",
            choice.get("finish_reason"),
        )
        return None

    # 模型可能在 JSON 前后附带说明文字，因此先从回答中找出 JSON 数组。
    match = re.search(r"\[[\s\S]*\]", content)

    if not match:
        logger.warning("[Orchestrator] No JSON array found in the model response")
        return None

    try:
        plan = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        logger.warning("[Orchestrator] Invalid JSON planning response: %s", exc)
        return None

    if not isinstance(plan, list):
        return None

    if not all(isinstance(step, dict) for step in plan):
        logger.warning("[Orchestrator] Plan contains a non-object step")
        return None

    return plan

async def _replan(
    state: DelegationState,
) -> list[dict[str, Any]]:
    """失败重规划：根据错误调整委派策略。"""

    error = state.get("error", "")

    # 验证或测试失败时，只重新执行修复和验证。
    if "test_failed" in error or "validation" in error.lower():
        return [
            {
                "agent_type": "code-fixer",
                "task": f"修复测试失败: {error}",
                "context": {
                    "code": state.get("code", ""),
                },
                "depends_on": -1,
            },
            {
                "agent_type": "test-validator",
                "task": "重新验证修复",
                "context": {
                    "code": state.get("code", ""),
                },
                "depends_on": 0,
            },
        ]

    # 其他错误则重新生成一套完整计划。
    return await _generate_plan(
        state.get("code", ""),
        state.get("language", "java"),
        state.get("llm_config", {}),
    )

async def dispatcher_node(
    state: DelegationState,
) -> dict[str, Any]:
    """执行计划中的当前步骤，并收集子 Agent 的结果。"""

    from app.delegation.agent_registry import get_agent_registry
    from app.delegation.sub_agent import SubAgent

    current_step = state.get("current_step", 0)
    plan = state.get("plan", [])

    # 防止当前步骤索引已经超出计划范围。
    if current_step >= len(plan):
        return {
            "done": True,
            "error": "No more steps",
        }

    step = plan[current_step]
    agent_type = step.get("agent_type", "")
    task = step.get("task", "")

    # 复制一份 context，避免后续补充字段时直接修改 plan 里的字典。
    context = dict(step.get("context") or {})

    # 如果当前计划步骤依赖前面的步骤，就把前序结果交给它。
    depends_on = step.get("depends_on", -1)
    sub_results = state.get("sub_results", [])

    if depends_on >= 0 and depends_on < len(sub_results):
        previous_result = sub_results[depends_on]
        context["previous_report"] = previous_result.get("report", "")
        context["previous_output"] = previous_result.get(
            "structured_output",
            {},
        )

    # 每个 Agent 都应该能看到待处理代码和语言。
    context.setdefault("code", state.get("code", ""))
    context.setdefault("language", state.get("language", "java"))

    logger.info(
        "[Dispatcher] Step %s/%s: delegating to %s",
        current_step + 1,
        len(plan),
        agent_type,
    )

    # 根据 agent_type 从注册表中查找 AgentDefinition。
    registry = get_agent_registry()
    definition = registry.get(agent_type)

    if definition is None:
        return {
            "error": f"Unknown agent type: {agent_type}",
            "done": True,
        }

    # 用 Agent 定义、任务描述和上下文创建这次执行所需的子 Agent。
    sub_agent = SubAgent(
        definition=definition,
        task_prompt=task,
        context=context,
        llm_config=state.get("llm_config", {}),
        max_iterations=3,
    )

    # run() 返回 SubAgentResult 对象。
    result = await sub_agent.run()

    # 把结果对象转成字典，便于放入 LangGraph 状态。
    result_dict = {
        "agent_type": result.agent_type,
        "task_id": result.task_id,
        "success": result.success,
        "report": result.report,
        "structured_output": result.structured_output,
        "duration": result.duration,
        "step_count": result.step_count,
        "error": result.error,
    }

    logger.info(
        "[Dispatcher] Step %s result: success=%s, duration=%.1fs",
        current_step + 1,
        result.success,
        result.duration,
    )

    return {
        "current_step": current_step + 1,
        "sub_results": [result_dict],
        "done": False,
    }

async def synthesizer_node(
    state: DelegationState,
) -> dict[str, Any]:
    """汇总所有子 Agent 的结果，生成最终输出。"""

    sub_results = state.get("sub_results", [])
    plan = state.get("plan", [])

    # 这里检查的是子 Agent 是否成功完成了自己的任务。
    all_success = all(
        result.get("success", False)
        for result in sub_results
    )
    failed_steps = [
        result
        for result in sub_results
        if not result.get("success", False)
    ]

    test_passed = False
    patch = ""
    fixed_code = ""
    report_sections = []

    # 按计划步骤，把每个 Agent 的报告整理成总报告。
    for index, (step, result) in enumerate(zip(plan, sub_results)):
        agent_type = step.get("agent_type", "unknown")
        report = result.get("report", "No report")

        report_sections.append(
            f"## Step {index + 1}: {agent_type}\n\n{report}"
        )

        structured_output = result.get("structured_output", {})

        if agent_type == "test-validator":
            test_passed = structured_output.get("test_passed", False)

        elif agent_type == "code-fixer":
            patch = structured_output.get("patch", "")
            fixed_code = structured_output.get("fixed_code", "")

    report = "\n\n".join(report_sections)

    # Agent 自己执行失败：有重试机会时返回错误，让图重新规划。
    if not all_success:
        error_messages = [
            f"{result.get('agent_type', 'unknown')}: "
            f"{result.get('error', 'Unknown error')}"
            for result in failed_steps
        ]
        error = "; ".join(error_messages)
        replan_count = state.get("replan_count", 0)

        if replan_count < 3:
            return {
                "report": report,
                "error": error,
                "done": False,
                "replan_count": replan_count + 1,
            }

        # 重规划次数达到上限，结束任务并记录失败结果。
        return {
            "report": report,
            "fixed_code": fixed_code,
            "patch": patch,
            "test_passed": False,
            "error": f"Max replan reached: {error}",
            "done": True,
        }

    # 所有子 Agent 都成功完成时，汇总并结束。
    return {
        "report": report,
        "fixed_code": fixed_code,
        "patch": patch,
        "test_passed": test_passed,
        "error": "",
        "done": True,
    }

def should_continue_executing(
    state: DelegationState,
) -> str:
    """判断 Dispatcher 下一步继续执行，还是进入汇总。"""

    current_step = state.get("current_step", 0)
    plan = state.get("plan", [])

    if state.get("done", False):
        return "done"

    if state.get("error") and not state.get("done"):
        return "done"

    if current_step < len(plan):
        return "continue"

    return "done"


def should_replan(
    state: DelegationState,
) -> str:
    """判断 Synthesizer 下一步结束，还是重新规划。"""

    if state.get("done", False) and not state.get("error"):
        return "end"

    if state.get("replan_count", 0) >= 3:
        return "end"

    return "replan"

def build_dynamic_delegation_graph() -> StateGraph:
    """创建并连接动态委派工作流中的节点。"""

    graph = StateGraph(DelegationState)

    # 注册节点名称和对应的处理函数。
    graph.add_node("orchestrator", orchestrator_node)
    graph.add_node("dispatcher", dispatcher_node)
    graph.add_node("synthesizer", synthesizer_node)

    # 指定第一次运行的节点。
    graph.set_entry_point("orchestrator")

    # Orchestrator 生成计划后，交给 Dispatcher 执行。
    graph.add_edge("orchestrator", "dispatcher")

    # Dispatcher 执行一步后，根据路由函数的返回值选择下一步。
    graph.add_conditional_edges(
        "dispatcher",
        should_continue_executing,
        {
            "continue": "dispatcher",
            "done": "synthesizer",
        },
    )

    # Synthesizer 汇总后，选择结束或回到 Orchestrator 重规划。
    graph.add_conditional_edges(
        "synthesizer",
        should_replan,
        {
            "end": END,
            "replan": "orchestrator",
        },
    )

    return graph
async def run_dynamic_delegation(
    code: str,
    language: str = "java",
    test_case: str = "",
    llm_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """运行一次动态委派修复流程。"""

    # 1. 创建图结构。
    graph = build_dynamic_delegation_graph()

    # 2. 编译图，得到可执行对象。
    compiled_graph = graph.compile()

    # 3. 组装开始运行前的状态。
    initial_state = create_initial_state(
        code=code,
        language=language,
        test_case=test_case,
        llm_config=llm_config,
    )

    # 4. 异步运行，直到图走到 END。
    result = await compiled_graph.ainvoke(initial_state)

    # 5. 从完整状态中取出调用方关心的字段。
    return {
        "success": result.get("test_passed", False),
        "report": result.get("report", ""),
        "fixed_code": result.get("fixed_code", ""),
        "patch": result.get("patch", ""),
        "test_passed": result.get("test_passed", False),
        "error": result.get("error", ""),
        "sub_results": result.get("sub_results", []),
        "plan": result.get("plan", []),
    }