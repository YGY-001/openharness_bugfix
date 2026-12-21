import asyncio
from unittest.mock import patch

import httpx

from app import main, task_runner as runner
from app.auth_dependencies import get_current_user


async def test_bug_contract():
    bug = {
        "code": "def add(a, b):\n    return a - b",
        "language": "python",
        "description": "add should return the sum",
        "mode": "fix",
    }

    fixed = "def add(a, b):\n    return a + b"

    users = main.app.dependency_overrides

    with (
        patch.dict(users, {get_current_user: lambda: "alice"}),
        patch.object(main.task_store, "_redis", None),
        patch.object(main.task_store, "_tasks", {}),
        patch.object(runner, "_dream_after_task"),
        patch.object(
            runner.trajectory_store,
            "save_task_trajectory",
        ) as save_trace,
        patch.object(
            runner,
            "run_dynamic_pipeline",
        ) as pipeline,
    ):
        # 模拟动态流水线返回结果
        pipeline.return_value = {
            "success": True,
            "plan": {
                "todos": [
                    {
                        "agent": "test-validator",
                        "title": "verify",
                    }
                ]
            },
            "agent_results": {
                "test-validator": {
                    "structured_output": {
                        "test_passed": True
                    }
                }
            },
            "test_passed": True,
            "fixed_code": fixed,
            "trajectory": [],
            "final_result": {},
        }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
        ) as api:

            # 1. 测试提交任务
            res = await api.post(
                "/api/bug/submit",
                json=bug,
            )

            assert res.status_code == 200, res.text

            receipt = res.json()

            assert receipt["status"] == "submitted"

            assert set(receipt) == {
                "status",
                "task_id",
                "session_id",
                "message",
            }

            # 2. 测试后台执行器
            pipeline.assert_awaited_once()
            save_trace.assert_called_once()

            args = pipeline.await_args.kwargs

            assert args["username"] == "alice"
            assert args["code"] == bug["code"]
            assert args["mode"] == "fix"

            # 3. 测试提交后的任务详情
            task_id = receipt["task_id"]

            path = f"/api/bug/task/{task_id}"

            res = await api.get(path)

            assert res.status_code == 200, res.text

            detail = res.json()

            assert detail["session_id"] == receipt["session_id"]
            assert detail["status"] == "completed"
            assert detail["code"] == bug["code"]
            assert detail["fixed_code"] == fixed

            # 4. 测试前端依赖的验证结果
            output = detail["validation_result"]["structured_output"]

            assert output["test_passed"] is True

            # 5. 测试历史任务查询
            history = "/api/bug/tasks"

            res = await api.get(
                history,
                params={"status": "completed"},
            )

            assert res.status_code == 200, res.text

            data = res.json()

            assert data["total"] == 1
            assert data["tasks"][0]["task_id"] == task_id

            # 列表接口不返回原始代码字段
            assert "code" not in data["tasks"][0]

            # 6. 测试用户隔离
            users[get_current_user] = lambda: "bob"

            assert (await api.get(path)).status_code == 404

            res = await api.get(history)

            assert res.status_code == 200, res.text

            assert res.json() == {
                "tasks": [],
                "total": 0,
            }

            print("PASS: submit, detail, validation, history, ownership")


if __name__ == "__main__":
    asyncio.run(test_bug_contract())