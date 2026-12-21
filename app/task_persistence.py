import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
import asyncio
logger = logging.getLogger(__name__)
from dataclasses import dataclass, field
from enum import Enum

class TaskStatus(str, Enum):
    """单个待办任务的执行状态。"""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"


@dataclass
class TaskItem:
    """任务计划中的一项工作。"""

    title: str
    agent: str
    status: TaskStatus = TaskStatus.PENDING
    description: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    depends_on: list[int] = field(default_factory=list)
    retry_count: int = 0
    max_retries: int = 3

    def to_dict(self) -> dict[str, Any]:
        """把任务对象转换成适合 JSON 保存的字典。"""

        return {
            "title": self.title,
            "agent": self.agent,
            "status": self.status.value,
            "description": self.description,
            "context": self.context,
            "result": self.result,
            "error": self.error,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "depends_on": self.depends_on,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskItem":
        """从已保存的字典恢复任务对象。"""

        return cls(
            title=data.get("title", ""),
            agent=data.get("agent", ""),
            status=TaskStatus(data.get("status", "pending")),
            description=data.get("description", ""),
            context=data.get("context") or {},
            result=data.get("result"),
            error=data.get("error"),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            depends_on=data.get("depends_on") or [],
            retry_count=data.get("retry_count", 0),
            max_retries=data.get("max_retries", 3),
        )

@dataclass
class TaskPlan:
    """由多个 TaskItem 组成的一份完整任务计划。"""

    plan_id: str
    session_id: str
    title: str
    todos: list[TaskItem]
    status: TaskStatus = TaskStatus.PENDING
    current_step: int = 0
    total_steps: int = 0
    replan_count: int = 0
    max_replan: int = 3
    created_at: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )
    updated_at: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )
    completed_at: str | None = None
    parent_plan_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """把计划和其中的每个任务转换为可保存的字典。"""

        return {
            "plan_id": self.plan_id,
            "session_id": self.session_id,
            "title": self.title,
            "todos": [
                todo.to_dict()
                for todo in self.todos
            ],
            "status": self.status.value,
            "current_step": self.current_step,
            "total_steps": self.total_steps,
            "replan_count": self.replan_count,
            "max_replan": self.max_replan,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "parent_plan_id": self.parent_plan_id,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskPlan":
        """从字典和嵌套任务恢复一份计划。"""

        todos = [
            TaskItem.from_dict(todo_data)
            for todo_data in data.get("todos", [])
        ]

        return cls(
            plan_id=data.get("plan_id", ""),
            session_id=data.get("session_id", ""),
            title=data.get("title", ""),
            todos=todos,
            status=TaskStatus(data.get("status", "pending")),
            current_step=data.get("current_step", 0),
            total_steps=data.get("total_steps", len(todos)),
            replan_count=data.get("replan_count", 0),
            max_replan=data.get("max_replan", 3),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            completed_at=data.get("completed_at"),
            parent_plan_id=data.get("parent_plan_id"),
            metadata=data.get("metadata") or {},
        )

    @property
    def progress(self) -> float:
        """返回已完成任务占总任务数的比例，范围为 0.0 到 1.0。"""

        if self.total_steps == 0:
            return 0.0

        completed_count = sum(
            todo.status == TaskStatus.COMPLETED
            for todo in self.todos
        )

        return completed_count / self.total_steps

    @property
    def is_completed(self) -> bool:
        """判断计划是否已完成，或所有任务都已完成/跳过。"""

        return self.status == TaskStatus.COMPLETED or all(
            todo.status in {
                TaskStatus.COMPLETED,
                TaskStatus.SKIPPED,
            }
            for todo in self.todos
        )

    @property
    def blocked_tasks(self) -> list[TaskItem]:
        """返回当前被阻塞、等待处理的任务。"""

        return [
            todo
            for todo in self.todos
            if todo.status == TaskStatus.BLOCKED
        ]

class TaskPersistence:
    def __init__(
        self,
        storage_dir: str = "data/task_persistence",
        default_ttl: int = 7 * 24 * 60 * 60,
    ) -> None:
        self._storage_dir = Path(storage_dir)
        self._storage_dir.mkdir(parents=True, exist_ok=True)

        self._default_ttl = default_ttl
        self._redis = None
        self._redis_checked = False

    @staticmethod
    def _state_key(session_id: str) -> str:
        return f"bugfix:state:{session_id}"

    def _state_file(self, session_id: str) -> Path:
        safe_id = "".join(
            char for char in session_id
            if char.isalnum() or char in "-_."
        )
        return self._storage_dir / f"{safe_id}.json"

    @staticmethod
    def _plan_key(plan_id: str) -> str:
        return f"bugfix:plan:{plan_id}"

    def _plan_file(self, plan_id: str) -> Path:
        safe_id = "".join(
            char
            for char in plan_id
            if char.isalnum() or char in "-_."
        )
        return self._storage_dir / f"plan_{safe_id}.json"

    async def _get_redis(self):
        if self._redis_checked:
            return self._redis

        self._redis_checked = True

        try:
            import redis.asyncio as redis_async

            host = os.getenv("REDIS_HOST", "localhost")
            port = int(os.getenv("REDIS_PORT", "6379"))

            client = redis_async.Redis(
                host=host,
                port=port,
                db=0,
                decode_responses=True,
                socket_connect_timeout=3,
            )
            await client.ping()

            self._redis = client
            logger.info("TaskPersistence connected to Redis at %s:%s", host, port)
        except Exception as exc:
            logger.warning(
                "TaskPersistence is using file storage: %s",
                exc,
            )

        return self._redis
    async def get_redis_client(self):
        """为其他组件提供可复用的 Redis 客户端。"""

        return await self._get_redis()

    async def save_agent_state(
        self,
        session_id: str,
        state: dict[str, Any],
        checkpoint_id: str | None = None,
    ) -> str:
        snapshot = {
            "session_id": session_id,
            "checkpoint_id": checkpoint_id or uuid4().hex[:8],
            "saved_at": datetime.now().isoformat(),
            "state": state,
        }
        payload = json.dumps(snapshot, ensure_ascii=False)

        redis_client = await self._get_redis()
        if redis_client is not None:
            try:
                await redis_client.set(
                    self._state_key(session_id),
                    payload,
                    ex=self._default_ttl,
                )
                return self._state_key(session_id)
            except Exception as exc:
                logger.warning(
                    "Redis state save failed; using file storage: %s",
                    exc,
                )
                self._redis = None

        path = self._state_file(session_id)
        path.write_text(payload, encoding="utf-8")
        return str(path)

    async def load_agent_state(
        self,
        session_id: str,
    ) -> dict[str, Any] | None:
        redis_client = await self._get_redis()

        if redis_client is not None:
            try:
                payload = await redis_client.get(self._state_key(session_id))
                if payload is not None:
                    return json.loads(payload)
            except Exception as exc:
                logger.warning(
                    "Redis state load failed; checking file storage: %s",
                    exc,
                )
                self._redis = None

        path = self._state_file(session_id)
        if not path.exists():
            return None

        return json.loads(path.read_text(encoding="utf-8"))

    async def _save_plan(self, plan: TaskPlan) -> str:
        """保存计划到 Redis；Redis 不可用时保存为 JSON 文件。"""

        plan.updated_at = datetime.now().isoformat()
        payload = json.dumps(
            plan.to_dict(),
            ensure_ascii=False,
        )

        redis_client = await self._get_redis()

        if redis_client is not None:
            try:
                key = self._plan_key(plan.plan_id)
                await redis_client.set(
                    key,
                    payload,
                    ex=self._default_ttl,
                )
                return key
            except Exception as exc:
                logger.warning(
                    "Redis plan save failed; using file storage: %s",
                    exc,
                )
                self._redis = None

        path = self._plan_file(plan.plan_id)
        path.write_text(payload, encoding="utf-8")
        return str(path)

    async def write_todos(
        self,
        session_id: str,
        todos: list[TaskItem],
        title: str = "",
        plan_id: str | None = None,
        parent_plan_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TaskPlan:
        """创建任务计划并持久化。"""

        plan_id = plan_id or f"plan-{uuid4().hex[:12]}"

        plan = TaskPlan(
            plan_id=plan_id,
            session_id=session_id,
            title=title or f"BugFix Plan ({len(todos)} steps)",
            todos=todos,
            total_steps=len(todos),
            parent_plan_id=parent_plan_id,
            metadata=metadata or {},
        )

        storage_location = await self._save_plan(plan)

        logger.info(
            "Plan written: %s (%s todos) at %s",
            plan.plan_id,
            len(plan.todos),
            storage_location,
        )

        return plan

    async def get_plan(
        self,
        plan_id: str,
    ) -> TaskPlan | None:
        """根据计划 ID 读取计划。"""

        redis_client = await self._get_redis()

        if redis_client is not None:
            try:
                payload = await redis_client.get(
                    self._plan_key(plan_id)
                )

                if payload:
                    return TaskPlan.from_dict(
                        json.loads(payload)
                    )
            except Exception as exc:
                logger.warning(
                    "Redis plan load failed; checking file storage: %s",
                    exc,
                )
                self._redis = None

        path = self._plan_file(plan_id)

        if not path.exists():
            return None

        payload = path.read_text(encoding="utf-8")
        return TaskPlan.from_dict(json.loads(payload))

    async def update_todo(
        self,
        plan_id: str,
        todo_index: int,
        status: str | TaskStatus | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        retry_count: int | None = None,
    ) -> TaskPlan | None:
        """更新计划中某个任务的状态和执行结果。"""

        plan = await self.get_plan(plan_id)

        if plan is None:
            logger.warning("Plan not found: %s", plan_id)
            return None

        if todo_index < 0 or todo_index >= len(plan.todos):
            logger.warning(
                "Invalid todo index %s for plan %s",
                todo_index,
                plan_id,
            )
            return None

        todo = plan.todos[todo_index]

        status_value = (
            status.value
            if isinstance(status, TaskStatus)
            else status
        )

        if status_value is not None:
            todo.status = TaskStatus(status_value)

        if status_value == TaskStatus.IN_PROGRESS.value:
            todo.completed_at = None

        if result is not None:
            todo.result = result

        if error is not None:
            todo.error = error
        if retry_count is not None:
            todo.retry_count = retry_count
        now = datetime.now().isoformat()

        if (
            status_value == TaskStatus.IN_PROGRESS.value
            and todo.started_at is None
        ):
            todo.started_at = now

        if (
            status_value
            in {
                TaskStatus.COMPLETED.value,
                TaskStatus.FAILED.value,
                TaskStatus.SKIPPED.value,
            }
            and todo.completed_at is None
        ):
            todo.completed_at = now

        plan.current_step = todo_index + 1

        # 只有所有任务都完成或跳过，计划才标记为完成。
        finished_statuses = {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.SKIPPED,
        }

        all_finished = all(
            item.status in finished_statuses
            for item in plan.todos
        )

        if all_finished:
            has_failed_todo = any(
                item.status == TaskStatus.FAILED
                for item in plan.todos
            )

            plan.status = (
                TaskStatus.FAILED
                if has_failed_todo
                else TaskStatus.COMPLETED
            )

            if plan.completed_at is None:
                plan.completed_at = now
        else:
            # 还有步骤未处理，整份计划仍在执行中。
            plan.status = TaskStatus.IN_PROGRESS
            plan.completed_at = None

        await self._save_plan(plan)

        logger.info(
            "Updated todo %s in plan %s: %s",
            todo_index,
            plan_id,
            status_value or "no status change",
        )

        return plan
    def _file_plan_flags(self) -> dict[str, bool]:
        flags = {}

        for path in self._storage_dir.glob("plan_*.json"):
            data = json.loads(
                path.read_text(encoding="utf-8")
            )

            plan = TaskPlan.from_dict(data)

            flags[plan.plan_id] = plan.is_completed

        return flags
    async def get_stats(self) -> dict[str, Any]:
        client = await self._get_redis()

        if client is None:
            backend = "file"

            flags = await asyncio.to_thread(
                self._file_plan_flags
            )

        else:
            backend = "redis"

            flags = {}

            async for key in client.scan_iter(
                match=self._plan_key("*")
            ):
                raw = await client.get(key)

                if raw is None:
                    continue

                plan = TaskPlan.from_dict(
                    json.loads(raw)
                )

                flags[plan.plan_id] = plan.is_completed

        total = len(flags)

        completed = sum(flags.values())

        return {
            "total_plans": total,
            "pending_plans": total - completed,
            "completed_plans": completed,
            "storage_backend": backend,
        }