import asyncio
import tempfile

from pathlib import Path

from app.sandbox.sandbox import SecuritySandbox


async def test_sandbox_isolation():

    with tempfile.TemporaryDirectory() as temp_dir:

        sandbox = SecuritySandbox(
            project_root=Path(temp_dir),
            cpu_limit=1.0,
            memory_limit="512m",
            network_enabled=False,
        )

        try:
            await sandbox.start()

            print("沙箱启动成功：", sandbox.container_name)

            print("\n===== 测试一：验证运行用户 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["whoami"],
                timeout=10,
            )

            print("当前运行用户：", stdout.strip())

            assert ret == 0
            assert stdout.strip() == "sandbox"

            ret, stdout, stderr = await sandbox.exec(
                ["id", "-u"],
                timeout=10,
            )

            uid = int(stdout.strip())

            print("当前用户 UID：", uid)

            assert ret == 0
            assert uid != 0

            print("普通用户运行验证通过")
            print("\n===== 测试二：验证工作目录 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["pwd"],
                timeout=10,
            )

            workdir = stdout.strip()

            print("当前工作目录：", workdir)

            assert ret == 0
            assert workdir == "/workspace"

            print("工作目录验证通过")

            print("\n===== 测试三：验证网络隔离 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["ls", "-1", "/sys/class/net"],
                timeout=10,
            )

            assert ret == 0, stderr

            interfaces = stdout.splitlines()

            print("当前网络接口：", interfaces)

            assert set(interfaces) == {"lo"}

            print("网络接口隔离验证通过")

            print("\n===== 测试四：验证 CPU 限制 =====")

            ret, stdout, stderr = await sandbox.exec(
                [
                    "cat",
                    "/sys/fs/cgroup/cpu/cpu.cfs_quota_us",
                ],
                timeout=10,
            )

            assert ret == 0, stderr

            quota = int(stdout.strip())

            ret, stdout, stderr = await sandbox.exec(
                [
                    "cat",
                    "/sys/fs/cgroup/cpu/cpu.cfs_period_us",
                ],
                timeout=10,
            )

            assert ret == 0, stderr

            period = int(stdout.strip())

            cpu_limit = quota / period

            print("CPU quota：", quota)
            print("CPU period：", period)
            print("实际 CPU 配额：", cpu_limit)

            assert cpu_limit == sandbox.cpu_limit

            print("CPU 限制验证通过")

            print("\n===== 测试五：验证内存限制 =====")

            ret, stdout, stderr = await sandbox.exec(
                [
                    "cat",
                    "/sys/fs/cgroup/memory/memory.limit_in_bytes",
                ],
                timeout=10,
            )

            assert ret == 0, stderr

            memory_bytes = int(stdout.strip())

            memory_mb = memory_bytes / 1024 / 1024

            print("内存限制字节数：", memory_bytes)
            print("内存限制 MiB：", memory_mb)

            assert memory_mb == 512

            print("内存限制验证通过")
            print("\n所有沙箱隔离配置验证通过")

        finally:
            await sandbox.stop()

            print("沙箱已停止")

if __name__ == "__main__":
    asyncio.run(test_sandbox_isolation())