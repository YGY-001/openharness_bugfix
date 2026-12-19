from datetime import datetime, timedelta, timezone
from typing import Any
from app.skill_persistence import SkillPersistence
import logging
logger = logging.getLogger(__name__)
def _parse_ts(
    value: object,
) -> datetime | None:
    """解析 Skill 的时间字段，统一转换为 UTC 时间。"""

    # 已经是 datetime 对象。
    if isinstance(value, datetime):
        dt = value

    # Redis 或 Markdown 中保存的时间字符串。
    elif isinstance(value, str):

        try:
            # 兼容以 Z 结尾的 UTC 时间。
            if value.endswith("Z"):
                value = value[:-1] + "+00:00"

            dt = datetime.fromisoformat(value)

        except ValueError:
            return None

    # 不支持的数据类型。
    else:
        return None

    # 没有时区信息时，按照 UTC 处理。
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)

    # 已有时区信息，统一转换成 UTC。
    return dt.astimezone(timezone.utc)

class SkillDreamer:
    """负责 Skill 的离线生命周期整理。"""

    def __init__(
        self,
        archive_after_days: int = 7,
        restore_recent_days: int = 3,
    ):
        # 超过多少天没有活动时归档。
        self.archive_after_days = archive_after_days

        # 归档技能最近多少天内被使用时恢复。
        self.restore_recent_days = restore_recent_days

    def _last_activity(
        self,
        skill: dict[str, Any],
    ) -> datetime | None:
        """按照优先级获取技能最近活动时间。"""

        return (
            _parse_ts(skill.get("last_hit_at"))
            or _parse_ts(skill.get("created_at"))
            or _parse_ts(skill.get("updated_at"))
        )
    def decide(
        self,
        skill: dict[str, Any],
        now: datetime,
    ) -> str | None:
        """判断当前技能应该归档、恢复还是保留。"""

        # 情况一：已经归档的技能。
        if skill.get("archived_from"):

            # 获取最近一次实际使用时间。
            last_hit = _parse_ts(
                skill.get("last_hit_at")
            )

            # 计算恢复截止时间。
            cutoff = now - timedelta(
                days=self.restore_recent_days
            )

            # 最近三天内使用过，恢复技能。
            if last_hit is not None and last_hit >= cutoff:
                return "restore"

            # 仍然保持归档状态。
            return None

        # 情况二：没有归档的常驻技能。
        activity = self._last_activity(skill)

        # 计算归档截止时间。
        cutoff = now - timedelta(
            days=self.archive_after_days
        )

        # 没有活动记录，或者活动时间超过七天。
        if activity is None or activity < cutoff:
            return "archive"

        # 保持常驻。
        return "keep"
    async def dream(
        self,
        store: SkillPersistence,
        catalog: dict[str, dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """执行一次 Skill 离线整理。"""

        # 1. 确定本次整理使用的统一时间。
        if now is None:
            now = datetime.now(timezone.utc)

        elif now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        else:
            now = now.astimezone(timezone.utc)

        # 2. 获取当前存储空间中的技能快照。
        # 包含正常技能以及已经归档的技能。
        snapshot = await store.restore_from_store(
            catalog,
            strict=True,
        )

        # 3. 初始化本次整理的结果。
        archived = []
        restored = []
        kept = []

        # 4. 依次处理所有技能。
        for name in sorted(snapshot):

            skill = snapshot[name]

            # 判断当前技能应该执行什么操作。
            action = self.decide(
                skill,
                now,
            )

            # 5. 归档长期没有使用的技能。
            if action == "archive":

                if await store.archive_skill(skill):
                    archived.append(name)

            # 6. 恢复最近重新使用的归档技能。
            elif action == "restore":

                if await store.restore_skill(skill):
                    restored.append(name)

            # 7. 保留仍然活跃的常驻技能。
            elif action == "keep":

                kept.append(name)

        # 8. 生成人类可读的整理摘要。
        summary = (
            f"dream @ {now.isoformat()}: "
            f"archived={len(archived)}, "
            f"restored={len(restored)}, "
            f"kept={len(kept)}"
        )

        # 9. 构建完整的整理报告。
        report = {
            "archived": archived,
            "restored": restored,
            "kept": kept,
            "summary": summary,
            "at": now.isoformat(),
        }

        # 10. 按照日期生成报告 Key。
        memory_key = (
            f"skill:dream:{now.strftime('%Y%m%d')}"
        )

        # 11. 保存整理报告。
        saved = await store.store_memory(
            memory_key,
            report.copy(),
        )

        # Redis 写入失败，当前报告暂存在内存中。
        if not saved:
            logger.warning(
                "Dream report only in memory: %s",
                memory_key,
            )

        # 12. 向调用方返回报告所在的 Key。
        report["memory_key"] = memory_key

        # 13. 记录整理日志。
        logger.info(
            "[SkillDreamer] %s",
            summary,
        )

        return report
