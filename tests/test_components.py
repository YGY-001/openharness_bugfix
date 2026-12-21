import asyncio
from unittest.mock import patch

import httpx

from app import main
from app.auth_dependencies import get_current_user
from app.human_in_the_loop import create_hitl_manager


async def test_components():
    # 创建独立的审批管理器
    manager = create_hitl_manager()

    overrides = main.app.dependency_overrides
    plans = {
        "total_plans": 3,
        "pending_plans": 1,
        "completed_plans": 2,
        "storage_backend": "redis",
    }
    with (
        patch.object(
            main.task_persistence,
            "get_stats",
            return_value=plans,
        ) as read_plans,

        patch.dict(
            overrides,
            {get_current_user: lambda: "alice"},
        ),
        patch.object(
            main,
            "hitl_manager",
            manager,
        ),
        patch.object(
            main.task_store,
            "_redis",
            None,
        ),
        patch.object(
            main.task_store,
            "_tasks",
            {},
        ),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
        ) as api:

            async def read_stats():
                res = await api.get("/api/stats")

                assert res.status_code == 200, res.text

                return res.json()

            # 1. 验证初始状态
            before = await read_stats()
            assert before["persistence"] == plans

            assert before["tasks"]["total"] == 0

            assert before["agents"]["registered"] == 4

            assert before["agents"]["types"] == [
                "bug-analyzer",
                "code-fixer",
                "code-reviewer",
                "test-validator",
            ]

            assert before["hitl"]["pending_approvals"] == 0

            # 2. 创建真实的审批请求
            async for event in manager.approval_interrupt(
                action="fix",
                detail={},
                severity="HIGH",
                timeout=5,
            ):
                if event.event_type == "interrupt":

                    # 3. 审批过程中查询统计
                    waiting = await read_stats()

                    assert waiting["hitl"]["pending_approvals"] == 1

                    # 4. 提交审批决定
                    accepted = manager.submit_approval(
                        event.request.request_id,
                        "approved",
                    )

                    assert accepted

            # 5. 审批完成后再次查询
            after = await read_stats()

            assert after["hitl"]["pending_approvals"] == 0

            assert after["hitl"]["approval_log_count"] == 1
            # 模拟计划统计组件读取失败
            read_plans.side_effect = OSError("simulated")

            with patch.object(
                main.logging,
                "exception",
            ) as log:
                degraded = await read_stats()

                log.assert_called_once()

            assert degraded["persistence"] is None

            assert degraded["agents"] == before["agents"]

            assert degraded["tasks"] == before["tasks"]

            assert degraded["hitl"] == after["hitl"]

            print("PASS: plans + degraded")
            print("PASS: 4 agents, pending 0 -> 1 -> 0, logged 1")


if __name__ == "__main__":
    asyncio.run(test_components())