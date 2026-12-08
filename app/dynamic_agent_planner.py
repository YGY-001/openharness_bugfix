import logging
from typing import Any
from app.task_persistence import TaskItem
import json
import re

from app.llm_client import call_llm, get_api_config
logger = logging.getLogger("app.dynamic_agent_planner")

AVAILABLE_AGENTS = {
    "code-reviewer": {
        "title": "审查代码中的 Bug 风险",
        "task": (
            "审查以下 {language} 代码，识别潜在 Bug、安全漏洞"
            "和代码质量问题。输出问题的严重级别、位置和修复建议。"
        ),
        "depends_on_agents": [],
        "triggers": [
            "审查",
            "review",
            "检查",
            "check",
            "检测",
            "detect",
            "漏洞",
            "vulnerability",
        ],
    },
    "bug-analyzer": {
        "title": "分析 Bug 根因和影响范围",
        "task": (
            "分析代码审查发现的问题，判断真假阳性、追溯根因、"
            "评估影响范围，并推荐修复方案。"
        ),
        "depends_on_agents": ["code-reviewer"],
        "triggers": [
            "分析",
            "analyze",
            "根因",
            "root cause",
            "影响",
            "impact",
            "复杂",
            "complex",
        ],
    },
    "code-fixer": {
        "title": "生成修复补丁",
        "task": (
            "读取上下文中的 bug-analyzer_output，依据其中确认的 Bug、根因和修复建议，"
            "生成精确、安全、最小化的代码修复补丁。保持代码风格一致，不引入新问题。"
        ),
        "depends_on_agents": ["bug-analyzer", "code-reviewer"],
        "triggers": [
            "修复",
            "fix",
            "补丁",
            "patch",
            "改",
            "修",
            "correct",
        ],
    },
    "test-validator": {
        "title": "验证修复正确性",
        "task": (
            "读取上下文中的 code-fixer_output，检查其中的 fixed_code 和 patch；"
            "结合上下文中的 bug-analyzer_output、原始代码和测试用例，"
            "验证修复的正确性、潜在副作用和回归风险。"
        ),
        "depends_on_agents": ["code-fixer"],
        "triggers": [
            "验证",
            "validate",
            "测试",
            "test",
            "确认",
            "verify",
        ],
    },
}
def _complete_agent_dependencies(
    triggered: set[str],
) -> set[str]:
    """补齐 Agent 执行所需的前置角色。"""

    selected = set(triggered)

    # Validator 需要 Fixer 先生成修复结果。
    if "test-validator" in selected:
        selected.add("code-fixer")

    # Fixer 需要 Analyzer 分析原因，并需要 Validator 验证结果。
    if "code-fixer" in selected:
        selected.update({
            "bug-analyzer",
            "test-validator",
        })

    # Analyzer 需要 Reviewer 的审查结果。
    if "bug-analyzer" in selected:
        selected.add("code-reviewer")

    return selected
async def _plan_agents(
    description: str,
    code: str,
    language: str,
    mode: str = "auto",
) -> list[dict[str, Any]]:
    """根据模式和任务描述选择 Agent，并生成执行计划。"""

    llm_steps: dict[str, dict[str, Any]] = {}

    if mode == "analyze":
        # 分析模式从 Analyzer 开始，依赖补全会加入 Reviewer。
        triggered = {"bug-analyzer"}

    elif mode == "fix":
        # 修复模式固定使用完整四个 Agent。
        triggered = set(AVAILABLE_AGENTS.keys())

    else:
        # auto 模式先用描述关键词选择 Agent。
        desc_lower = (description or "").lower()
        triggered = set()

        for agent_name, config in AVAILABLE_AGENTS.items():
            if any(
                keyword.lower() in desc_lower
                for keyword in config["triggers"]
            ):
                triggered.add(agent_name)

        all_triggers = [
            "全面",
            "完整",
            "全部",
            "所有",
            "all",
            "full",
            "complete",
        ]

        if any(keyword in desc_lower for keyword in all_triggers):
            triggered.update(AVAILABLE_AGENTS.keys())

        # 关键词没有命中时，再尝试 LLM 分类。
        if not triggered:
            llm_plan = await _llm_classify_task(
                description=description,
                code=code,
                language=language,
            )

            if llm_plan:
                llm_steps = {
                    step["agent"]: step
                    for step in llm_plan
                }
                triggered = set(llm_steps)

            else:
                # 模型不可用或未返回有效计划时，使用完整修复流程。
                triggered = set(AVAILABLE_AGENTS.keys())

    triggered = _complete_agent_dependencies(triggered)

    agent_order = [
        "code-reviewer",
        "bug-analyzer",
        "code-fixer",
        "test-validator",
    ]

    plan = []

    for agent_name in agent_order:
        if agent_name not in triggered:
            continue

        config = AVAILABLE_AGENTS[agent_name]
        llm_step = llm_steps.get(agent_name, {})

        plan.append(
            {
                "agent": agent_name,
                "title": (
                    llm_step.get("title")
                    or config["title"]
                ),
                "task": (
                    llm_step.get("task")
                    or config["task"].format(language=language)
                ),
                "depends_on_agents": llm_step.get(
                    "depends_on_agents",
                    config["depends_on_agents"],
                ),
            }
        )

    logger.info(
        "[PlanAgents] mode=%s selected=%s",
        mode,
        [step["agent"] for step in plan],
    )

    return plan
def _build_todo_items(
    agent_plan: list[dict[str, Any]],
) -> list[TaskItem]:
    """把 Agent 计划转换成 TaskPersistence 使用的待办列表。"""

    todos = []

    for index, step in enumerate(agent_plan):
        required_agents = step.get("depends_on_agents", [])

        dependencies = [
            previous_index
            for previous_index in range(index)
            if agent_plan[previous_index]["agent"] in required_agents
        ]

        # 没找到明确的前置步骤时，后续任务默认依赖紧邻的上一步。
        if not dependencies and index > 0:
            dependencies = [index - 1]

        todos.append(
            TaskItem(
                title=step["title"],
                agent=step["agent"],
                depends_on=dependencies,
            )
        )

    return todos

async def _llm_classify_task(
    description: str,
    code: str,
    language: str,
) -> list[dict[str, Any]] | None:
    """让 LLM 判断这个任务需要哪些 Agent。"""

    if not get_api_config()["api_key"]:
        return None

    prompt = f"""你是一个代码修复任务分类器。请判断这个任务需要哪些 Agent 参与。

    可用 Agent:
    - code-reviewer: 审查代码，发现 Bug 和安全问题
    - bug-analyzer: 分析 Bug 根因；简单问题可以跳过
    - code-fixer: 生成代码修复补丁
    - test-validator: 验证修复结果
    
    编程语言: {language}
    用户描述: {description or "无描述"}
    代码片段:
    ```{language}
    {code[:500]}
    ```
    请输出 JSON 数组，列出需要的 Agent，并按执行顺序排列。
    每一项包含:
    - agent: Agent 名称，必须来自上面的列表
    - task: 分配给该 Agent 的具体任务
    简单任务选择 2 到 3 个 Agent 即可。
    只输出 JSON 数组，不要附加说明。
    示例:
    [
    {{"agent": "code-reviewer", "task": "检查空指针风险"}},
    {{"agent": "code-fixer", "task": "修复发现的问题"}},
    {{"agent": "test-validator", "task": "验证修复结果"}}
    ]"""
    try:
        content = await call_llm(
            prompt=prompt,
            max_tokens=300,
            temperature=0.3,
        )

        # 从回答里提取 JSON 数组。
        match = re.search(r"\[[\s\S]*\]", content)

        if not match:
            return None

        raw_plan = json.loads(match.group(0))

        if not isinstance(raw_plan, list) or not raw_plan:
            return None

        plan = []

        for step in raw_plan:
            if not isinstance(step, dict):
                return None

            agent_name = step.get("agent", "")
            config = AVAILABLE_AGENTS.get(agent_name)

            # 不认识的 Agent 不能交给后续执行器。
            if config is None:
                logger.warning(
                    "[PlanAgents] LLM returned unknown agent: %s",
                    agent_name,
                )
                return None

            plan.append(
                {
                    "agent": agent_name,
                    "title": step.get("title") or config["title"],
                    "task": (
                        step.get("task")
                        or config["task"].format(language=language)
                    ),
                    "depends_on_agents": step.get(
                        "depends_on_agents",
                        config["depends_on_agents"],
                    ),
                }
            )

        return plan

    except Exception as exc:
        logger.warning(
            "[PlanAgents] LLM classification failed: %s",
            exc,
        )
        return None