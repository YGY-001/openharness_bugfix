import asyncio
import tempfile
from pathlib import Path
from textwrap import dedent

from app.sandbox.sandbox import SecuritySandbox


async def test_sandbox_files():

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

            print("\n===== 测试一：创建多级目录 =====")

            directory = "/workspace/project/src"

            success = await sandbox.mkdir(directory)

            assert success is True

            print("目录创建成功：", directory)

            print("\n===== 测试二：写入 Python 文件 =====")

            file_path = "/workspace/project/src/main.py"

            content = dedent("""
                def add(a, b):
                    return a + b

                print(add(2, 3))
            """)

            success = await sandbox.write_file(
                file_path,
                content,
            )

            assert success is True

            print("文件写入成功")

            print("\n===== 测试三：读取文件 =====")

            result = await sandbox.read_file(file_path)

            print("读取到的文件内容：")
            print(result)

            assert result == content

            print("文件内容一致")

            print("\n===== 测试四：执行刚写入的文件 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["python", file_path],
                timeout=10,
            )

            print("退出码：", ret)
            print("标准输出：", stdout)
            print("错误输出：", stderr)

            assert ret == 0
            assert stdout.strip() == "5"
            assert stderr == ""

            print("\n===== 测试五：验证绑定挂载 =====")

            host_file = (
                Path(temp_dir)
                / "project"
                / "src"
                / "main.py"
            )

            assert host_file.exists()

            host_content = host_file.read_text(
                encoding="utf-8"
            )

            assert host_content == content

            print("宿主机文件路径：", host_file)
            print("宿主机与容器文件内容一致")

            print("\n===== 测试六：覆盖写入 =====")

            new_content = 'print("Updated")\n'

            success = await sandbox.write_file(
                file_path,
                new_content,
            )

            assert success is True

            result = await sandbox.read_file(file_path)

            assert result == new_content

            print("覆盖写入成功")

            print("\n===== 测试七：读取不存在的文件 =====")

            try:
                await sandbox.read_file(
                    "/workspace/not_exists.py"
                )

            except FileNotFoundError as exc:
                print("成功捕获异常：", exc)

            else:
                raise AssertionError(
                    "读取不存在的文件应该抛出异常"
                )
            print("\n===== 测试八：列举目录 =====")

            entries = await sandbox.list_dir(directory)

            print("目录内容：", entries)

            assert isinstance(entries, list)
            assert "main.py" in entries

            print("目录列举成功")

            print("\n===== 测试九：文件存在性检查 =====")

            exists = await sandbox.file_exists(file_path)

            print("main.py 是否存在：", exists)

            assert exists is True

            assert await sandbox.file_exists(
                "/workspace/not_exists.py"
            ) is False

            print("文件存在性检查通过")

            

            print("\n===== 测试十：目录存在性检查 =====")

            exists = await sandbox.dir_exists(directory)

            print("src 目录是否存在：", exists)

            assert exists is True

            assert await sandbox.dir_exists(
                "/workspace/not_exists_dir"
            ) is False

            print("目录存在性检查通过")
            print("\n===== 测试十一：区分文件和目录 =====")

            assert await sandbox.file_exists(directory) is False

            assert await sandbox.dir_exists(file_path) is False

            print("文件和目录类型判断正确")

            print("\n===== 测试十二：删除文件 =====")

            success = await sandbox.delete(file_path)

            assert success is True

            assert await sandbox.file_exists(file_path) is False

            assert host_file.exists() is False

            print("容器内文件已删除")
            print("宿主机对应文件也已删除")

            print("\n===== 测试十三：递归删除目录 =====")

            nested_dir = "/workspace/project/src/utils"

            nested_file = (
                "/workspace/project/src/utils/helper.py"
            )

            assert await sandbox.mkdir(nested_dir) is True

            assert await sandbox.write_file(
                nested_file,
                "print('helper')",
            ) is True

            assert await sandbox.file_exists(
                nested_file
            ) is True

            success = await sandbox.delete(
                "/workspace/project"
            )

            assert success is True

            assert await sandbox.dir_exists(
                "/workspace/project"
            ) is False

            assert await sandbox.file_exists(
                nested_file
            ) is False

            assert not (Path(temp_dir) / "project").exists()

            print("多级目录递归删除成功")

            print("\n===== 测试十四：重复删除 =====")

            success = await sandbox.delete(
                "/workspace/project"
            )

            assert success is True

            print("重复删除测试通过")

            print("\n文件读写测试全部通过")

        finally:
            await sandbox.stop()


if __name__ == "__main__":
    asyncio.run(test_sandbox_files())