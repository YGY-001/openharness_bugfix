import asyncio
import tempfile
from pathlib import Path
from textwrap import dedent

from app.sandbox.sandbox import SecuritySandbox
ORIGINAL_CODE = dedent("""
    def add(a, b):
        return a - b
""")


FIXED_CODE = dedent("""
    def add(a, b):
        return a + b
""")

TEST_CASES = [
    (2, 3, 5),
    (-1, 1, 0),
    (0, 0, 0),
    (-2, -3, -5),
    (1.5, 2.5, 4.0),
]

def build_test_code(source_code: str) -> str:
    """将待验证代码和测试用例组合成可执行程序。"""

    test_code = dedent(f"""
        test_cases = {TEST_CASES!r}

        passed = 0
        failed = 0

        for a, b, expected in test_cases:
            actual = add(a, b)

            try:
                assert actual == expected

                passed += 1

                print(
                    f"[PASS] add({{a}}, {{b}}) = {{actual}}"
                )

            except AssertionError:
                failed += 1

                print(
                    f"[FAIL] add({{a}}, {{b}}) "
                    f"expected={{expected}}, actual={{actual}}"
                )

        print(f"Passed: {{passed}}")
        print(f"Failed: {{failed}}")

        assert failed == 0, f"{{failed}} test cases failed"
    """)

    return source_code + "\n\n" + test_code

async def run_validation(
    sandbox: SecuritySandbox,
    source_code: str,
    label: str,
) -> tuple[int, str, str]:
    """在 Docker 沙箱中执行代码及测试用例。"""

    print(f"\n========== {label} ==========")

    complete_code = build_test_code(source_code)

    ret, stdout, stderr = await sandbox.exec_python(
        complete_code,
        timeout=10,
    )

    print("退出码：", ret)

    print("\n标准输出：")
    print(stdout)

    if stderr:
        print("错误输出：")
        print(stderr)

    return ret, stdout, stderr

async def test_sandbox_bugfix():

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

            # 验证原始代码
            old_ret, old_stdout, old_stderr = await run_validation(
                sandbox,
                ORIGINAL_CODE,
                "修复前",
            )

            assert old_ret == 1
            assert "Passed: 1" in old_stdout
            assert "Failed: 4" in old_stdout
            assert "AssertionError" in old_stderr

            # 验证修复代码
            new_ret, new_stdout, new_stderr = await run_validation(
                sandbox,
                FIXED_CODE,
                "修复后",
            )

            assert new_ret == 0
            assert "Passed: 5" in new_stdout
            assert "Failed: 0" in new_stdout
            assert new_stderr == ""

            print("\n========== 验证结论 ==========")

            print("修复前：1/5")
            print("修复后：5/5")
            print("Bug 修复验证通过")

        finally:
            await sandbox.stop()

            print("沙箱已停止")


if __name__ == "__main__":
    asyncio.run(test_sandbox_bugfix())