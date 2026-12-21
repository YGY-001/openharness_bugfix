import asyncio
import tempfile

from pathlib import Path

from app.backends.composite import CompositeBackend
from app.backends.local import LocalFSBackend
from app.sandbox.sandbox_backend import SandboxBackend


async def test_sandbox_vfs():

    with tempfile.TemporaryDirectory() as temp_dir:

        root = Path(temp_dir)

        sandbox_root = root / "sandbox_data"
        local_root = root / "local_data"

        sandbox_root.mkdir()
        local_root.mkdir()

        sandbox_backend = SandboxBackend(
            root=sandbox_root
        )

        local_backend = LocalFSBackend(
            root=local_root
        )

        vfs = CompositeBackend(
            default=sandbox_backend,
            routes={
                "/local": local_backend,
            },
        )

        try:
            await sandbox_backend.start()

            print("\n===== 测试一：检查后端路由 =====")

            assert sandbox_backend.is_sandboxed is True

            assert vfs.which_backend(
                "/project/main.py"
            ) == "SandboxBackend"

            assert vfs.which_backend(
                "/local/report.txt"
            ) == "LocalFSBackend"

            print("默认路由：SandboxBackend")
            print("/local 路由：LocalFSBackend")

            print("\n===== 测试二：通过 VFS 写入沙箱 =====")

            code_path = "/project/main.py"
            code = 'print("Hello Sandbox")\n'

            success = await vfs.write(
                code_path,
                code,
            )

            assert success is True

            result = await vfs.read(code_path)

            assert result == code

            print("沙箱文件内容：", result)

            print("\n===== 测试三：通过 VFS 写入本地 =====")

            report_path = "/local/report.txt"

            report = "Bug 修复成功"

            success = await vfs.write(
                report_path,
                report,
            )

            assert success is True

            result = await vfs.read(report_path)

            assert result == report

            print("本地文件内容：", result)

            print("\n===== 测试四：验证实际文件位置 =====")

            sandbox_file = (
                sandbox_root / "project" / "main.py"
            )

            local_file = (
                local_root / "local" / "report.txt"
            )

            assert sandbox_file.exists()
            assert local_file.exists()

            assert sandbox_file.read_text(
                encoding="utf-8"
            ) == code

            assert local_file.read_text(
                encoding="utf-8"
            ) == report

            assert not (
                local_root / "project" / "main.py"
            ).exists()

            assert not (
                sandbox_root / "local" / "report.txt"
            ).exists()

            print("沙箱挂载路径：", sandbox_file)
            print("本地存储路径：", local_file)

            print("\n===== 测试五：目录创建与列举 =====")

            assert await vfs.mkdir("/project/tests")

            assert await vfs.mkdir("/local/logs")

            sandbox_entries = await vfs.list_dir(
                "/project"
            )

            local_entries = await vfs.list_dir(
                "/local"
            )

            assert "main.py" in sandbox_entries
            assert "tests" in sandbox_entries

            assert "report.txt" in local_entries
            assert "logs/" in local_entries

            print("沙箱目录：", sandbox_entries)
            print("本地目录：", local_entries)

            print("\n===== 测试六：存在性检查 =====")

            assert await vfs.exists(code_path)

            assert await vfs.exists(report_path)

            assert not await vfs.exists(
                "/project/missing.py"
            )

            print("存在性检查通过")

            print("\n===== 测试七：动态添加路由 =====")

            vfs.add_route(
                "/project/reports",
                local_backend,
            )

            assert vfs.which_backend(
                "/project/reports/result.txt"
            ) == "LocalFSBackend"

            assert vfs.which_backend(
                "/project/main.py"
            ) == "SandboxBackend"

            print("动态添加路由成功")

            print("\n===== 测试八：最长前缀匹配 =====")

            vfs.add_route(
                "/local/code",
                sandbox_backend,
            )

            assert vfs.which_backend(
                "/local/code/demo.py"
            ) == "SandboxBackend"

            assert vfs.which_backend(
                "/local/report.txt"
            ) == "LocalFSBackend"

            await vfs.write(
                "/local/code/demo.py",
                "print(123)",
            )

            assert (
                sandbox_root
                / "local"
                / "code"
                / "demo.py"
            ).exists()

            print("最长前缀匹配成功")

            print("\n===== 测试九：删除文件 =====")

            assert await vfs.delete(code_path)

            assert await vfs.delete(report_path)

            assert not await vfs.exists(code_path)

            assert not await vfs.exists(report_path)

            print("文件删除成功")

            print("\nVFS 与 Docker 沙箱集成测试全部通过")

        finally:
            await sandbox_backend.stop()


if __name__ == "__main__":
    asyncio.run(test_sandbox_vfs())