from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentDefinition:
    """子 Agent 的角色和能力定义。"""

    name: str
    description: str
    system_prompt: str

    version: str = "1.0.0"
    tags: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    output_schema: dict[str, Any] = field(default_factory=dict)

    @property
    def display_name(self) -> str:
        return f"[{self.name}] v{self.version}"

    @property
    def brief(self) -> str:
        """生成用于快速展示的一行摘要。"""

        tags_str = ", ".join(self.tags[:3])
        return (
            f"{self.name} v{self.version} — "
            f"{self.description} (tags: {tags_str})"
        )

    def to_dict(self) -> dict[str, Any]:
        """把定义转换成字典。"""

        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "tags": self.tags,
            "capabilities": self.capabilities,
            "tools": self.tools,
            "skills": self.skills,
            "output_schema": self.output_schema,
        }

    def to_prompt_fragment(self) -> str:
        """生成可以插入主 Agent 提示词的一段文字。"""

        tools_str = ", ".join(self.tools) if self.tools else "无"
        skills_str = ", ".join(self.skills) if self.skills else "无"

        return (
            f"### {self.name}\n"
            f"- 描述: {self.description}\n"
            f"- 能力: {', '.join(self.capabilities)}\n"
            f"- 工具: {tools_str}\n"
            f"- 技能: {skills_str}\n"
        )