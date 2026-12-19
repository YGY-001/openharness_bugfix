from datetime import datetime, timedelta, timezone

from app.offline_memory import SkillDreamer
import asyncio

from unittest.mock import AsyncMock, call

from app.skill_persistence import SkillPersistence

def test_dream_rules():
    """验证 SkillDreamer 的时间判断与归档恢复规则。"""

    # 固定当前时间。
    now = datetime(
        2026, 12, 17, 12,
        tzinfo=timezone.utc,
    )

    dreamer = SkillDreamer()

    # 生成指定天数之前的时间字符串。
    def ago(days, seconds=0):
        return (
            now - timedelta(
                days=days,
                seconds=seconds,
            )
        ).isoformat()

    # 已归档技能的基础元数据。
    archived = {
        "archived_from": "user",
    }

    cases = [

        # 1. 恰好七天，保留。
        (
            {"last_hit_at": ago(7)},
            "keep",
        ),

        # 2. 超过七天一秒，归档。
        (
            {"last_hit_at": ago(7, 1)},
            "archive",
        ),

        # 3. 没有任何时间记录，归档。
        (
            {},
            "archive",
        ),

        # 4. 历史使用次数很多，但是已经十天没用。
        (
            {
                "hit_count": 100,
                "last_hit_at": ago(10),
            },
            "archive",
        ),

        # 5. 最近使用时间损坏，回退到创建时间。
        (
            {
                "last_hit_at": "bad",
                "created_at": ago(1),
            },
            "keep",
        ),

        # 6. 创建时间优先于更新时间。
        (
            {
                "created_at": ago(10),
                "updated_at": ago(1),
            },
            "archive",
        ),

        # 7. 只有更新时间。
        (
            {"updated_at": ago(2)},
            "keep",
        ),

        # 8. 已归档，恰好三天前使用过。
        (
            {
                **archived,
                "last_hit_at": ago(3),
            },
            "restore",
        ),

        # 9. 已归档，超过三天一秒。
        (
            {
                **archived,
                "last_hit_at": ago(3, 1),
            },
            None,
        ),

        # 10. 已归档，没有使用记录。
        (
            {
                **archived,
                "created_at": ago(1),
            },
            None,
        ),

        # 11. 验证不同时区的时间转换。
        (
            {
                "last_hit_at": "2026-12-10T20:00:00+08:00",
            },
            "keep",
        ),

        # 12. 验证没有时区的时间。
        (
            {
                "last_hit_at": "2026-12-10T12:00:00",
            },
            "keep",
        ),
    ]

    for skill, expected in cases:

        actual = dreamer.decide(
            skill,
            now,
        )

        assert actual == expected, (
            skill,
            expected,
            actual,
        )

    print(
        f"PASS: {len(cases)} SkillDreamer cases"
    )
async def test_dream_batch():
    """验证批量离线整理以及实际执行结果。"""

    # 固定整理时间。
    now = datetime(
        2026, 12, 17, 12,
        tzinfo=timezone.utc,
    )

    # 十天前和一天前。
    old = (
        now - timedelta(days=10)
    ).isoformat()

    recent = (
        now - timedelta(days=1)
    ).isoformat()

    # 模拟从 Redis 恢复的技能快照。
    snapshot = {

        # 长期没有使用，应归档。
        "cold": {
            "last_hit_at": old,
        },

        # 最近使用过，应保留。
        "active": {
            "last_hit_at": recent,
        },

        # 已归档，但最近重新使用，应恢复。
        "wake": {
            "archived_from": "user",
            "last_hit_at": recent,
        },

        # 已归档，仍然没有使用，继续归档。
        "sleep": {
            "archived_from": "user",
            "last_hit_at": old,
        },

        # 没有任何活动时间，应尝试归档。
        "missing": {},
    }

    # 本地目录额外包含一个没有持久化的技能。
    catalog = {
        **snapshot,
        "local-only": {},
    }

    # 模拟持久化对象。
    store = AsyncMock(
        spec=SkillPersistence,
    )

    # 模拟从 Redis 读取数据。
    store.restore_from_store.return_value = snapshot

    # 第一次归档成功，第二次归档失败。
    store.archive_skill.side_effect = [
        True,
        False,
    ]

    # 模拟恢复成功。
    store.restore_skill.return_value = True

    # 执行真实的离线整理逻辑。
    report = await SkillDreamer().dream(
        store,
        catalog,
        now,
    )

    # 验证只获取一次快照。
    store.restore_from_store.assert_awaited_once_with(
        catalog,
        strict=True,
    )

    # 验证实际发起了两次归档操作。
    assert store.archive_skill.await_args_list == [
        call(snapshot["cold"]),
        call(snapshot["missing"]),
    ]

    # 验证只恢复了 wake。
    store.restore_skill.assert_awaited_once_with(
        snapshot["wake"]
    )

    # 只有成功归档的技能才加入报告。
    assert report["archived"] == ["cold"]

    # 成功恢复的技能。
    assert report["restored"] == ["wake"]

    # 继续保持常驻的技能。
    assert report["kept"] == ["active"]

    # 验证本次整理时间。
    assert report["at"] == now.isoformat()

    # 验证整理摘要。
    assert report["summary"] == (
        "dream @ 2026-12-17T12:00:00+00:00: "
        "archived=1, restored=1, kept=1"
    )

    # 验证按照日期生成的 Key。
    key = "skill:dream:20261217"

    assert report["memory_key"] == key

    # 构造预期写入 Redis 的报告。
    expected = report.copy()

    expected.pop("memory_key")

    # 验证只调用一次报告保存方法，
    # 并且参数与预期完全一致。
    store.store_memory.assert_awaited_once_with(
        key,
        expected,
    )

    # 创建一个没有 Redis 客户端的持久化对象。
    local = SkillPersistence(None)

    # Redis 未写入成功，返回 False。
    assert not await local.store_memory(
        key,
        expected,
    )

    # 仍然能够从内存中读取报告。
    assert await local.get_memory(key) == expected

    print("PASS: SkillDreamer report")
    print("PASS: SkillDreamer batch")

if __name__ == "__main__":
    test_dream_rules()
    asyncio.run(test_dream_batch())