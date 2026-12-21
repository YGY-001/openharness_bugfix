import asyncio
import subprocess
import tempfile
from pathlib import Path

from app.sandbox.sandbox import SecuritySandbox


async def container_exists(name: str) -> bool:
    """检查 Docker 中是否仍然存在指定容器。"""

    result = await asyncio.to_thread(
        subprocess.run,
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            f"name=^/{name}$",
            "--format",
            "{{.Names}}",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    return name in result.stdout.splitlines()


async def assert_removed(name: str):
    """等待 Docker 完成容器删除。"""

    for _ in range(20):
        if not await container_exists(name):
            return

        await asyncio.sleep(0.25)

    raise AssertionError(
        f"容器没有被正常删除: {name}"
    )


async def test_sandbox_start():

    with tempfile.TemporaryDirectory() as temp_dir:

        sandbox = SecuritySandbox(
            project_root=Path(temp_dir),
            cpu_limit=1.0,
            memory_limit="512m",
        )

        print("\n===== 测试一：正常启动与停止 =====")

        assert sandbox.is_running is False

        try:
            await sandbox.start()

            print("容器名称：", sandbox.container_name)
            print("启动后状态：", sandbox.is_running)

            assert sandbox.is_running is True

            result = await asyncio.to_thread(
                subprocess.run,
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{.State.Running}}",
                    sandbox.container_name,
                ],
                capture_output=True,
                text=True,
                check=True,
            )

            assert result.stdout.strip() == "true"

        finally:
            await sandbox.stop()

        assert sandbox.is_running is False

        await assert_removed(sandbox.container_name)

        print("正常启动与停止测试通过")

        print("\n===== 测试二：重复停止 =====")

        await sandbox.stop()
        await sandbox.stop()

        assert sandbox.is_running is False

        await assert_removed(sandbox.container_name)

        print("重复停止测试通过")

        print("\n===== 测试三：异常退出清理 =====")

        try:
            try:
                await sandbox.start()

                assert sandbox.is_running is True

                print("重新启动容器成功")

                raise ValueError("模拟 Agent 执行异常")

            finally:
                await sandbox.stop()

        except ValueError as exc:
            assert str(exc) == "模拟 Agent 执行异常"
            print("成功捕获模拟异常：", exc)

        assert sandbox.is_running is False

        await assert_removed(sandbox.container_name)

        print("异常退出清理测试通过")

        print("\n所有测试通过")


if __name__ == "__main__":
    asyncio.run(test_sandbox_start())