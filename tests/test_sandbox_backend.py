import asyncio
import tempfile
from pathlib import Path

from app.backends.base import Backend
from app.sandbox.sandbox import SecuritySandbox
from app.sandbox.sandbox_backend import SandboxBackend


async def test_sandbox_backend():

    with tempfile.TemporaryDirectory() as temp_dir:

        root = Path(temp_dir)

        backend = SandboxBackend(root=root)

        print("\n===== 测试一：Backend 类型 =====")

        assert isinstance(backend, Backend)
        assert backend.is_sandboxed is False

        print("Backend 类型检查通过")

        print("\n===== 测试二：虚拟路径解析 =====")

        resolved = backend._resolve(
            "/project/src/main.py"
        )

        print("解析结果：", resolved)

        assert str(resolved) == (
            "/workspace/project/src/main.py"
        )

        try:
            print("\n===== 测试三：自动启动沙箱 =====")

            await backend.start()

            assert backend.is_sandboxed is True
            assert backend._started_here is True

            print("沙箱启动成功")

            print("\n===== 测试四：自动创建父目录并写入 =====")

            path = "/project/src/main.py"

            content = 'print("Hello Backend")\n'

            success = await backend.write(
                path,
                content,
            )

            assert success is True

            print("文件写入成功")

            print("\n===== 测试五：读取文件 =====")

            result = await backend.read(path)

            print("实际内容：", result)

            assert result == content

            print("\n===== 测试六：验证宿主机映射 =====")

            host_path = (
                root / "project" / "src" / "main.py"
            )

            assert host_path.exists()

            assert host_path.read_text(
                encoding="utf-8"
            ) == content

            print("宿主机路径：", host_path)

            print("\n===== 测试七：检查存在性 =====")

            assert await backend.exists(path)
            assert await backend.exists("/project/src")

            assert not await backend.exists(
                "/project/missing.py"
            )

            print("存在性检查通过")

            print("\n===== 测试八：列举目录 =====")

            entries = await backend.list_dir(
                "/project/src"
            )

            print("目录内容：", entries)

            assert "main.py" in entries

            print("\n===== 测试九：删除文件 =====")

            assert await backend.delete(path)

            assert not await backend.exists(path)

            assert not host_path.exists()

            print("文件删除成功")

        finally:
            await backend.stop()

        assert backend.is_sandboxed is False
        assert backend._started_here is False

        print("\n===== 测试十：复用外部沙箱 =====")

        external = SecuritySandbox(
            project_root=root,
            cpu_limit=1.0,
            memory_limit="512m",
        )

        try:
            await external.start()

            shared_backend = SandboxBackend(
                sandbox=external,
                root=root,
            )

            await shared_backend.start()

            assert shared_backend.is_sandboxed is True
            assert shared_backend._started_here is False

            await shared_backend.stop()

            assert external.is_running is True

            ret, stdout, stderr = await external.exec(
                ["pwd"],
                timeout=10,
            )

            assert ret == 0
            assert stdout.strip() == "/workspace"

            print("外部沙箱仍然能够正常执行命令")

        finally:
            await external.stop()

        print("\nSandboxBackend 测试全部通过")


if __name__ == "__main__":
    asyncio.run(test_sandbox_backend())