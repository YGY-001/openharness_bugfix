from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from app.delegation.agent_definition import (
    AgentDefinition,
    load_all_definitions,
)


logger = logging.getLogger("delegation.registry")


class AgentRegistry:
    """保存并查询可用的子 Agent 定义。"""

    def __init__(self, config_dir: str | Path | None = None):
        self._definitions: dict[str, AgentDefinition] = {}
        self._config_dir = config_dir
        self._loaded = False
        # 服务启动时恢复的公共技能目录。
        self.public_skills: dict[str, dict[str, Any]] | None = None

    @property
    def agent_types(self) -> list[str]:
        """返回所有已注册的 Agent 名称。"""

        if not self._loaded:
            self.load()

        return list(self._definitions.keys())

    @property
    def count(self) -> int:
        """返回已注册的 Agent 数量。"""

        if not self._loaded:
            self.load()

        return len(self._definitions)

    def load(self, config_dir: str | Path | None = None) -> None:
        """从 YAML 配置加载 Agent 定义。"""

        directory = config_dir or self._config_dir
        definitions = load_all_definitions(directory)

        self._definitions.clear()

        for definition in definitions:
            self._definitions[definition.name] = definition

        self._loaded = True

        logger.info(
            "[Registry] Loaded %s agent types: %s",
            len(self._definitions),
            list(self._definitions.keys()),
        )

    def get(self, name: str) -> AgentDefinition | None:
        """按名称查找 Agent 定义。"""

        if not self._loaded:
            self.load()

        return self._definitions.get(name)


    def search(
            self,
            query: str | None = None,
            tags: list[str] | None = None,
            capability: str | None = None,
    ) -> list[AgentDefinition]:
        """按名称、描述、标签或能力筛选 Agent。"""

        if not self._loaded:
            self.load()

        results = list(self._definitions.values())

        if query:
            query_lower = query.lower()
            results = [
                definition
                for definition in results
                if (
                        query_lower in definition.name.lower()
                        or query_lower in definition.description.lower()
                )
            ]

        if tags:
            results = [
                definition
                for definition in results
                if all(tag in definition.tags for tag in tags)
            ]

        if capability:
            capability_lower = capability.lower()
            results = [
                definition
                for definition in results
                if any(
                    capability_lower in item.lower()
                    for item in definition.capabilities
                )
            ]

        return results


    def list_briefs(self) -> list[str]:
        """返回每个 Agent 的简短摘要。"""

        if not self._loaded:
            self.load()

        return [
            definition.brief
            for definition in self._definitions.values()
        ]


    def list_all(self) -> list[AgentDefinition]:
        """返回所有完整的 Agent 定义对象。"""

        if not self._loaded:
            self.load()

        return list(self._definitions.values())

    def register(self, definition: AgentDefinition) -> None:
        """动态注册或替换一个 Agent 定义。"""

        self._definitions[definition.name] = definition
        logger.info(
            "[Registry] Registered: %s",
            definition.display_name,
        )

    def unregister(self, name: str) -> bool:
        """按名称移除 Agent 定义。"""

        if name in self._definitions:
            del self._definitions[name]
            return True

        return False

_registry: AgentRegistry | None = None


def get_agent_registry(
    config_dir: str | Path | None = None,
) -> AgentRegistry:
    """获取进程级共享的 AgentRegistry。"""

    global _registry

    if _registry is None:
        _registry = AgentRegistry(config_dir=config_dir)

    return _registry