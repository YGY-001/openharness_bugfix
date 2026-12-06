from __future__ import annotations

import logging
from typing import Any

from app.delegation.agent_registry import AgentRegistry
from app.delegation.sub_agent import SubAgent, SubAgentResult
import asyncio

logger = logging.getLogger("delegation.task_tool")


class TaskTool:
    """根据任务请求创建并运行子 Agent。"""

    def __init__(
        self,
        registry: AgentRegistry,
        llm_config: dict[str, Any] | None = None,
        max_iterations: int = 3,
    ):
        self.registry = registry
        self.llm_config = llm_config or {}
        self.max_iterations = max_iterations

        # 保存已经实际运行过的子 Agent 结果。
        self._history: list[SubAgentResult] = []

    @property
    def history(self) -> list[SubAgentResult]:
        """返回委派执行历史的列表副本。"""

        return list(self._history)

    @property
    def total_delegations(self) -> int:
        """返回已经运行的委派任务数。"""

        return len(self._history)

    async def execute(
        self,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """检查委派参数，创建并运行对应的子 Agent。"""

        agent_type = params.get("agent_type", "")
        task = params.get("task", "")
        context = params.get("context", {})

        if not agent_type or not task:
            return {
                "success": False,
                "error": "Missing required parameters: agent_type and task",
            }

        definition = self.registry.get(agent_type)

        if definition is None:
            available = self.registry.list_briefs()
            return {
                "success": False,
                "error": (
                    f"Unknown agent type: {agent_type}. "
                    f"Available: {available}"
                ),
            }

        sub_agent = SubAgent(
            definition=definition,
            task_prompt=task,
            context=context,
            llm_config=self.llm_config,
            max_iterations=self.max_iterations,
        )

        result = await sub_agent.run()
        self._history.append(result)

        return {
            "success": result.success,
            "report": result.report,
            "structured_output": result.structured_output,
            "agent_type": result.agent_type,
            "task_id": result.task_id,
            "duration": result.duration,
            "step_count": result.step_count,
        }

    async def execute_parallel(
        self,
        tasks: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """并行运行多个委派任务，并按输入顺序返回结果。"""

        coroutines = [
            self.execute(task)
            for task in tasks
        ]

        results = await asyncio.gather(
            *coroutines,
            return_exceptions=True,
        )

        output: list[dict[str, Any]] = []

        for index, result in enumerate(results):
            if isinstance(result, Exception):
                output.append({
                    "success": False,
                    "error": str(result),
                    "agent_type": tasks[index].get(
                        "agent_type",
                        "unknown",
                    ),
                })
            else:
                output.append(result)

        return output

    async def execute_pipeline(
        self,
        pipeline: list[dict[str, Any]],
        merge_context: bool = True,
    ) -> list[dict[str, Any]]:
        """按顺序运行委派任务，并可传递前一步的结果。"""

        results: list[dict[str, Any]] = []
        accumulated_context: dict[str, Any] = {}

        for step in pipeline:
            # 如果开启上下文传递，把上一步结果交给当前步骤。
            if merge_context and results:
                last_result = results[-1]

                if last_result.get("success"):
                    accumulated_context["previous_report"] = (
                        last_result.get("report", "")
                    )
                    accumulated_context["previous_output"] = (
                        last_result.get("structured_output", {})
                    )

            step_context = {
                **step.get("context", {}),
                **accumulated_context,
            }

            result = await self.execute({
                "agent_type": step["agent_type"],
                "task": step["task"],
                "context": step_context,
            })

            results.append(result)

            # 当前步骤失败时停止，不继续执行后面的步骤。
            if not result.get("success"):
                break

        return results


def create_task_tool(
    registry: AgentRegistry,
    llm_config: dict[str, Any] | None = None,
) -> tuple[TaskTool, dict[str, Any]]:
    """创建 TaskTool 实例和对应的工具参数定义。"""

    tool = TaskTool(
        registry=registry,
        llm_config=llm_config,
    )

    tool_definition = {
        "name": "task",
        "description": (
            "动态委派任务给专业子 Agent。"
            "可用的 Agent 类型通过 list_agent_types 工具查询。"
            "子 Agent 有独立上下文，执行完成后返回报告。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agent_type": {
                    "type": "string",
                    "description": (
                        "子 Agent 类型名称，如 code-reviewer、"
                        "bug-analyzer、code-fixer、test-validator"
                    ),
                },
                "task": {
                    "type": "string",
                    "description": "分配给子 Agent 的具体任务描述",
                },
                "context": {
                    "type": "object",
                    "description": "任务上下文数据，例如代码和前序分析结果",
                    "default": {},
                },
            },
            "required": ["agent_type", "task"],
        },
    }

    return tool, tool_definition


def create_list_agents_tool(
    registry: AgentRegistry,
) -> dict[str, Any]:
    """创建列出 Agent 类型的工具定义。"""

    return {
        "name": "list_agent_types",
        "description": (
            "列出可用的子 Agent 类型及能力描述，"
            "帮助主 Agent 选择委派对象。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "可选关键词，在名称和描述中搜索",
                },
            },
        },
    }