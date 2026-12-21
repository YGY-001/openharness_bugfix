import asyncio
import tempfile
from pathlib import Path

from app.sandbox.sandbox import (
    SecuritySandbox,
    SandboxUnavailableError,
)
from textwrap import dedent

async def test_sandbox_exec():

    with tempfile.TemporaryDirectory() as temp_dir:

        sandbox = SecuritySandbox(
            project_root=Path(temp_dir),
            cpu_limit=1.0,
            memory_limit="512m",
        )

        print("\n===== 测试一：未启动时执行命令 =====")

        try:
            await sandbox.exec(["pwd"])
        except SandboxUnavailableError as exc:
            print("成功捕获异常：", exc)
        else:
            raise AssertionError("未启动时应该抛出异常")

        try:
            await sandbox.start()

            print("\n===== 测试二：检查工作目录 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["pwd"],
                timeout=10,
            )

            print("退出码：", ret)
            print("工作目录：", stdout)

            assert ret == 0
            assert stdout.strip() == "/workspace"

            print("\n===== 测试三：检查运行用户 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["whoami"],
                timeout=10,
            )

            print("运行用户：", stdout)

            assert ret == 0
            assert stdout.strip() == "sandbox"

            print("\n===== 测试四：执行 Python 命令 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["python", "-c", "print(2 + 3)"],
                timeout=10,
            )

            print("退出码：", ret)
            print("标准输出：", stdout)
            print("错误输出：", stderr)

            assert ret == 0
            assert stdout.strip() == "5"
            assert stderr == ""

            print("\n===== 测试五：标准输入 =====")

            ret, stdout, stderr = await sandbox.exec(
                [
                    "python",
                    "-c",
                    "name = input(); print('Hello', name)",
                ],
                stdin="YGY\n",
                timeout=10,
            )

            print("标准输出：", stdout)

            assert ret == 0
            assert stdout.strip() == "Hello YGY"

            print("\n===== 测试六：环境变量 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["printenv", "APP_ENV"],
                env={"APP_ENV": "test"},
                timeout=10,
            )

            print("环境变量：", stdout)

            assert ret == 0
            assert stdout.strip() == "test"

            print("\n===== 测试七：执行失败 =====")

            ret, stdout, stderr = await sandbox.exec(
                ["python", "-c", "print(1 / 0)"],
                timeout=10,
            )

            print("退出码：", ret)
            print("错误输出：", stderr)

            assert ret != 0
            assert "ZeroDivisionError" in stderr

            print("\n===== 测试八：exec_python 多行代码 =====")

            code = dedent("""
            def multiply(a, b):
                return a * b

            result = multiply(6, 7)

            print(result)
            """)

            ret, stdout, stderr = await sandbox.exec_python(
                code
            )

            print("退出码：", ret)
            print("标准输出：", stdout)
            print("错误输出：", stderr)

            assert ret == 0
            assert stdout.strip() == "42"
            assert stderr == ""

            print("\n===== 测试九：exec_python 异常 =====")

            ret, stdout, stderr = await sandbox.exec_python(
                "print(1 / 0)"
            )

            print("退出码：", ret)
            print("错误输出：", stderr)

            assert ret != 0
            assert "ZeroDivisionError" in stderr

            print("\n===== 测试十：exec_shell 管道 =====")

            ret, stdout, stderr = await sandbox.exec_shell(
                "printf 'a\\nb\\nc\\n' | wc -l"
            )

            print("退出码：", ret)
            print("标准输出：", stdout)

            assert ret == 0
            assert stdout.strip() == "3"
            assert stderr == ""

            print("\n===== 测试十一：自定义退出码 =====")

            ret, stdout, stderr = await sandbox.exec_shell(
                "exit 7"
            )

            print("退出码：", ret)

            assert ret == 7

            print("\n===== 测试十二：命令执行超时 =====")

            timeout_code = dedent("""
            import time
            from pathlib import Path

            Path("/tmp/started").touch()

            time.sleep(4)

            Path("/tmp/finished").touch()
            """)

            ret, stdout, stderr = await sandbox.exec_python(
                timeout_code,
                timeout=2,
            )

            print("退出码：", ret)
            print("标准输出：", stdout)
            print("错误输出：", stderr)

            assert ret == -1
            assert stdout == ""
            assert "timed out" in stderr

            print("超时返回测试通过")

            print("\n===== 测试十三：超时后的进程状态 =====")

            check_code = dedent("""
            from pathlib import Path

            print(
                Path("/tmp/started").exists(),
                Path("/tmp/finished").exists()
            )
            """)

            ret, stdout, stderr = await sandbox.exec_python(
                check_code,
                timeout=10,
            )

            assert ret == 0

            print("超时后立即检查：", stdout.strip())

            await asyncio.sleep(4)

            ret, stdout, stderr = await sandbox.exec_python(
                check_code,
                timeout=10,
            )

            assert ret == 0

            print("等待四秒后检查：", stdout.strip())

            if stdout.strip() == "True True":
                print("发现容器内部进程在超时后继续执行")

            elif stdout.strip() == "True False":
                print("尚未发现容器内部程序执行完成")

            else:
                print("未检测到预期的程序启动标记")

            print("\n===== 测试十四：超时后继续执行 =====")

            ret, stdout, stderr = await sandbox.exec_python(
                "print('Sandbox still works')",
                timeout=10,
            )

            print("退出码：", ret)
            print("标准输出：", stdout)

            assert ret == 0
            assert stdout.strip() == "Sandbox still works"
            assert sandbox.is_running is True

            print("超时后沙箱仍然可以继续使用")


            print("\n所有 exec 测试通过")

        finally:
            await sandbox.stop()


if __name__ == "__main__":
    asyncio.run(test_sandbox_exec())
