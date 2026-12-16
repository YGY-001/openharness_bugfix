import json
import re

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4
import hashlib
import logging
from pydantic import ValidationError
from app.schemas import TrajectoryResponse
logger = logging.getLogger(__name__)

class TrajectoryStore:
    """管理 Agent 执行轨迹的统计与持久化。"""

    def __init__(
        self,
        storage_dir: Path | None = None,
    ):
        self.storage_dir = storage_dir or (
            Path(__file__).resolve().parents[1]
            / "data"
            / "trajectories"
        )

    def _user_dir(self, username: str) -> Path:
        """获取当前用户的轨迹存储目录。"""

        if not username or not username.strip():
            raise ValueError("Missing username")

        user_id = hashlib.sha256(
            username.encode("utf-8")
        ).hexdigest()

        return self.storage_dir / user_id

    @staticmethod
    def build_stats(
        trajectory: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """统计 Agent 执行次数、工具使用情况和执行耗时。"""

        agents = Counter()
        tools = Counter()

        retries = 0
        seconds = 0.0

        for attempt in trajectory:

            # 统计每个 Agent 执行了多少次。
            agents[attempt["agent"]] += 1

            # 统计各种工具的调用次数。
            tools.update(
                attempt.get("tool_calls", [])
            )

            # 累加 Agent 执行耗时。
            seconds += attempt["duration"]

            # 统计普通失败重试次数。
            if attempt["phase"] == "retry":
                retries += 1

        return {
            "attempt_count": len(trajectory),

            "agent_counts": dict(agents),

            "retry_count": retries,

            "tool_count": sum(tools.values()),

            "tool_counts": dict(tools),

            "agent_seconds": round(seconds, 3),
        }

    def save_task_trajectory(
            self,
            task_id: str,
            session_id: str,
            status: str,
            trajectory: list[dict[str, Any]],
            username: str,
            success: bool | None = None,
            final_result: dict[str, str] | None = None,
    ) -> Path:
        """将一个任务的执行轨迹保存到 JSON 文件。"""

        if not re.fullmatch(
            r"task_[a-zA-Z0-9_-]+",
            task_id,
        ):
            raise ValueError("Invalid task ID")

        # 构建最终保存的数据。
        data = {
            "task_id": task_id,

            "session_id": session_id,

            "status": status,

            "success": success,

            "final_result": final_result or {},

            "saved_at": datetime.now(
                timezone.utc
            ).isoformat(),

            "stats": self.build_stats(trajectory),

            "trajectory": trajectory,
        }

        # 获取当前用户自己的存储目录。
        directory = self._user_dir(username)

        directory.mkdir(
            parents=True,
            exist_ok=True,
        )

        # 正式文件路径。
        path = directory / f"{task_id}.json"

        # 临时文件路径。
        temp = directory / f"{uuid4().hex}.tmp"

        try:
            temp.write_text(
                json.dumps(
                    data,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            # 完整写入之后替换正式文件。
            temp.replace(path)

        finally:
            temp.unlink(missing_ok=True)

        return path

    def get_trajectory(
        self,
        username: str,
        task_id: str,
    ) -> TrajectoryResponse | None:
        """查询当前用户指定任务的执行轨迹。"""

        # 校验任务 ID。
        if not re.fullmatch(
            r"task_[a-zA-Z0-9_-]+",
            task_id,
        ):
            return None

        # 定位当前用户目录下的轨迹文件。
        path = (
            self._user_dir(username)
            / f"{task_id}.json"
        )

        try:
            record = TrajectoryResponse.model_validate_json(
                path.read_bytes()
            )

        except FileNotFoundError:
            return None

        except (OSError, ValidationError):
            logger.warning(
                "Cannot read trajectory %s",
                task_id,
            )
            return None


        # 确认文件记录的任务 ID 一致。
        if record.task_id != task_id:
            return None

        return record

    def get_stats(
        self,
        username: str,
    ) -> dict[str, Any]:
        """统计当前用户的所有历史执行轨迹。"""

        agents = Counter()
        tools = Counter()
        statuses = Counter()

        retries = 0
        seconds = 0.0

        # 遍历当前用户的所有轨迹文件。
        for path in self._user_dir(username).glob(
            "task_*.json"
        ):

            record = self.get_trajectory(
                username,
                path.stem,
            )

            if record is None:
                continue

            stats = record.stats

            # 统计不同任务状态的数量。
            statuses[record.status] += 1

            # 累加 Agent 执行次数。
            agents.update(stats.agent_counts)

            # 累加工具调用次数。
            tools.update(stats.tool_counts)

            # 累加重试次数和耗时。
            retries += stats.retry_count
            seconds += stats.agent_seconds

        attempts = sum(agents.values())

        return {
            "task_count": sum(statuses.values()),

            "status_counts": dict(statuses),

            "attempt_count": attempts,

            "agent_counts": dict(agents),

            "retry_count": retries,

            "tool_count": sum(tools.values()),

            "tool_counts": dict(tools),

            "agent_seconds": round(seconds, 3),

            "avg_attempt_seconds": (
                round(seconds / attempts, 3)
                if attempts
                else 0.0
            ),
        }