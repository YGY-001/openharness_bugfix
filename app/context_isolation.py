from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
import logging
import uuid
import json
logger = logging.getLogger("context.isolation")

@dataclass
class ContextBoundary:
    """一个 Agent 可以读取和修改的上下文范围。"""

    boundary_id: str
    parent_id: str | None

    messages: list[dict[str, str]] = field(default_factory=list)
    facts: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    # 子 Agent 对继承来的事实有哪些权限。
    read_only_keys: list[str] = field(default_factory=list)
    writable_keys: list[str] = field(default_factory=list)
    hidden_keys: list[str] = field(default_factory=list)

    created_at: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )

    @property
    def is_root(self) -> bool:
        """没有父边界的，就是根 Agent 的边界。"""

        return self.parent_id is None

    @property
    def depth(self) -> int:
        """返回边界深度：根为 0，子边界为 1。"""

        return 0 if self.is_root else 1


@dataclass
class IsolationResult:
    """记录子 Agent 执行结果及准备合并的内容。"""

    child_boundary: ContextBoundary
    snapshot: dict[str, Any]
    child_messages: list[dict[str, str]]
    structured_output: dict[str, Any]
    merge_messages: list[dict[str, str]]
    merge_facts: dict[str, str]

class ContextIsolation:
    """管理根 Agent 与子 Agent 的上下文边界。"""

    def __init__(
        self,
        memory_manager: Any = None,
        llm_config: dict[str, Any] | None = None,
    ):
        # 预留给后续的记忆系统和模型配置。
        self.memory = memory_manager
        self.llm_config = llm_config or {}

        # boundary_id -> ContextBoundary
        self._boundaries: dict[str, ContextBoundary] = {}

        # parent_boundary_id -> 子边界 ID 列表
        self._children: dict[str, list[str]] = {}

    def create_root_boundary(
        self,
        user_id: str = "default",
        system_prompt: str = "",
    ) -> ContextBoundary:
        """创建主 Agent 的根上下文边界。"""

        boundary = ContextBoundary(
            boundary_id=f"root-{uuid.uuid4().hex[:8]}",
            parent_id=None,
            messages=(
                [{"role": "system", "content": system_prompt}]
                if system_prompt
                else []
            ),
            metadata={
                "user_id": user_id,
                "type": "root",
            },
        )

        # 把根边界注册到管理器，初始时它还没有子边界。
        self._boundaries[boundary.boundary_id] = boundary
        self._children[boundary.boundary_id] = []

        logger.info(
            "[Isolation] Created root boundary: %s",
            boundary.boundary_id,
        )

        return boundary

    def fork(
        self,
        parent: ContextBoundary,
        agent_type: str,
        task_prompt: str,
        context: dict[str, Any] | None = None,
        inherit_rules: dict[str, str] | None = None,
    ) -> ContextBoundary:
        """从父边界创建一个隔离的子 Agent 边界。"""

        inherit = inherit_rules or {}

        child_facts: dict[str, str] = {}
        read_only: list[str] = []
        writable: list[str] = []
        hidden: list[str] = []

        # 按继承规则决定子 Agent 能看到哪些父边界事实。
        for key, value in parent.facts.items():
            rule = inherit.get(key, "hidden")

            if rule == "hidden":
                hidden.append(key)
            elif rule == "read_only":
                child_facts[key] = value
                read_only.append(key)
            elif rule == "writable":
                child_facts[key] = value
                writable.append(key)

        child = ContextBoundary(
            boundary_id=f"child-{agent_type}-{uuid.uuid4().hex[:8]}",
            parent_id=parent.boundary_id,
            messages=[
                {
                    "role": "system",
                    "content": (
                        f"你是一个{agent_type}子Agent。"
                        f"你的任务是: {task_prompt}"
                    ),
                }
            ],
            facts=child_facts,
            metadata={
                "agent_type": agent_type,
                "task": task_prompt,
                "context": context or {},
                "type": "child",
                "parent_boundary": parent.boundary_id,
            },
            read_only_keys=read_only,
            writable_keys=writable,
            hidden_keys=hidden,
        )

        # 在管理器中登记子边界，并记录父子关系。
        self._boundaries[child.boundary_id] = child

        if parent.boundary_id not in self._children:
            self._children[parent.boundary_id] = []

        self._children[parent.boundary_id].append(child.boundary_id)

        logger.info(
            "[Isolation] Forked %s from %s "
            "(%s read-only, %s writable, %s hidden facts)",
            child.boundary_id,
            parent.boundary_id,
            len(read_only),
            len(writable),
            len(hidden),
        )

        return child

    def merge(
        self,
        parent: ContextBoundary,
        child: ContextBoundary,
        child_result: dict[str, Any],
        merge_strategy: str = "structured_only",
    ) -> dict[str, Any]:
        """按指定策略把子 Agent 的结果合并回父边界。"""

        report = child_result.get("report", "")
        structured = child_result.get("structured_output", {})

        agent_type = child.metadata.get("agent_type", "unknown")

        update_info = {
            "merged_from": child.boundary_id,
            "agent_type": agent_type,
            "strategy": merge_strategy,
            "facts_added": 0,
            "messages_added": 0,
        }

        if merge_strategy == "structured_only":
            # 只把结构化结果加入父边界的 facts。
            for key, value in structured.items():
                if key not in parent.facts:
                    fact_key = f"sub_{agent_type}_{key}"

                    parent.facts[fact_key] = (
                        json.dumps(value, ensure_ascii=False)
                        if not isinstance(value, str)
                        else value
                    )
                    update_info["facts_added"] += 1

            # 给父 Agent 留下一条简短的完成摘要。
            parent.messages.append({
                "role": "system",
                "content": f"[子Agent {agent_type} 完成] {report[:200]}",
            })
            update_info["messages_added"] = 1

        elif merge_strategy == "summary":
            # 合并完整报告和结构化结果。
            parent.facts[f"sub_{agent_type}_report"] = report
            update_info["facts_added"] += 1

            for key, value in structured.items():
                fact_key = f"sub_{agent_type}_{key}"

                parent.facts[fact_key] = (
                    json.dumps(value, ensure_ascii=False)
                    if not isinstance(value, str)
                    else value
                )
                update_info["facts_added"] += 1

            parent.messages.append({
                "role": "system",
                "content": (
                    f"[子Agent {agent_type} 报告]\n"
                    f"{report[:500]}"
                ),
            })
            update_info["messages_added"] = 1

        elif merge_strategy == "full":
            # 把子边界的事实和消息都复制到父边界。
            for key, value in child.facts.items():
                parent.facts[f"child_{key}"] = value
                update_info["facts_added"] += 1

            parent.messages.extend(child.messages)
            update_info["messages_added"] = len(child.messages)

        logger.info(
            "[Isolation] Merged %s -> %s (%s: %s facts, %s messages)",
            child.boundary_id,
            parent.boundary_id,
            merge_strategy,
            update_info["facts_added"],
            update_info["messages_added"],
        )

        return update_info

    def cleanup(self, boundary: ContextBoundary) -> None:
        """清理子 Agent 的上下文边界及其后代边界。"""

        # 从父边界的子列表中移除当前边界。
        if boundary.parent_id and boundary.parent_id in self._children:
            siblings = self._children[boundary.parent_id]

            if boundary.boundary_id in siblings:
                siblings.remove(boundary.boundary_id)

        # 递归清理当前边界下面的子边界。
        child_ids = list(self._children.get(boundary.boundary_id, []))

        for child_id in child_ids:
            child_boundary = self._boundaries.get(child_id)

            if child_boundary is not None:
                self.cleanup(child_boundary)

        # 删除当前边界的子列表和边界登记记录。
        self._children.pop(boundary.boundary_id, None)
        self._boundaries.pop(boundary.boundary_id, None)

        logger.info(
            "[Isolation] Cleaned up boundary: %s",
            boundary.boundary_id,
        )

    def get_boundary(
        self,
        boundary_id: str,
    ) -> ContextBoundary | None:
        """按 ID 获取边界；找不到时返回 None。"""

        return self._boundaries.get(boundary_id)

    def get_children(
        self,
        parent_id: str,
    ) -> list[ContextBoundary]:
        """获取指定父边界的直接子边界。"""

        child_ids = self._children.get(parent_id, [])

        return [
            self._boundaries[child_id]
            for child_id in child_ids
            if child_id in self._boundaries
        ]
    def add_message(
        self,
        boundary: ContextBoundary,
        role: str,
        content: str,
    ) -> None:
        """向指定边界追加一条消息。"""

        boundary.messages.append({
            "role": role,
            "content": content,
        })

    def add_fact(
        self,
        boundary: ContextBoundary,
        key: str,
        value: str,
    ) -> None:
        """在权限允许时，向指定边界添加或更新事实。"""

        if key in boundary.hidden_keys:
            logger.warning(
                "[Isolation] Cannot add hidden fact: %s",
                key,
            )
            return

        if key in boundary.read_only_keys:
            logger.warning(
                "[Isolation] Cannot modify read-only fact: %s",
                key,
            )
            return

        boundary.facts[key] = value

    def get_stats(self) -> dict[str, Any]:
        """返回当前已登记边界的数量统计。"""

        roots = [
            boundary
            for boundary in self._boundaries.values()
            if boundary.is_root
        ]
        children = [
            boundary
            for boundary in self._boundaries.values()
            if not boundary.is_root
        ]

        return {
            "total_boundaries": len(self._boundaries),
            "root_boundaries": len(roots),
            "child_boundaries": len(children),
            "active_children": sum(
                len(child_ids)
                for child_ids in self._children.values()
            ),
        }

    def snapshot(
            self,
            boundary: ContextBoundary,
    ) -> dict[str, Any]:
        """保存边界当前内容的快照。"""

        return {
            "boundary_id": boundary.boundary_id,
            "parent_id": boundary.parent_id,
            "messages": list(boundary.messages),
            "facts": dict(boundary.facts),
            "metadata": dict(boundary.metadata),
            "read_only_keys": list(boundary.read_only_keys),
            "writable_keys": list(boundary.writable_keys),
            "hidden_keys": list(boundary.hidden_keys),
            "created_at": boundary.created_at,
            "snapshot_time": datetime.now().isoformat(),
        }

    def restore(
            self,
            boundary: ContextBoundary,
            snapshot: dict[str, Any],
    ) -> None:
        """用快照中的内容恢复边界。"""

        boundary.messages = list(snapshot.get("messages", []))
        boundary.facts = dict(snapshot.get("facts", {}))
        boundary.metadata = dict(snapshot.get("metadata", {}))
        boundary.read_only_keys = list(
            snapshot.get("read_only_keys", [])
        )
        boundary.writable_keys = list(
            snapshot.get("writable_keys", [])
        )
        boundary.hidden_keys = list(
            snapshot.get("hidden_keys", [])
        )

        logger.info(
            "[Isolation] Restored boundary from snapshot: %s",
            boundary.boundary_id,
        )

def create_context_isolation(
    memory_manager: Any = None,
    llm_config: dict[str, Any] | None = None,
) -> ContextIsolation:
    """创建上下文隔离管理器。"""

    return ContextIsolation(
        memory_manager=memory_manager,
        llm_config=llm_config,
    )