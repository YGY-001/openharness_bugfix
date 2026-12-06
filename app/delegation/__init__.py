"""动态子 Agent 委派系统。"""

from .agent_definition import (
    AgentDefinition,
    load_agent_definition,
    load_all_definitions,
)
from .agent_registry import (
    AgentRegistry,
    get_agent_registry,
)
from .sub_agent import (
    SubAgent,
    SubAgentResult,
)
from .task_tool import (
    TaskTool,
    create_task_tool,
)

__all__ = [
    "AgentDefinition",
    "AgentRegistry",
    "SubAgent",
    "SubAgentResult",
    "TaskTool",
    "load_agent_definition",
    "load_all_definitions",
    "get_agent_registry",
    "create_task_tool",
]