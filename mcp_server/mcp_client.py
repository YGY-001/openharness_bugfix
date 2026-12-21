from __future__ import annotations

import asyncio
import json
import sys

from pathlib import Path
from typing import Any

class MCPError(RuntimeError):
    """MCP 客户端异常基类。"""


class MCPProtocolError(MCPError):
    """MCP 消息格式或协议异常。"""


class MCPRequestError(MCPError):
    """JSON-RPC 请求错误。"""

    def __init__(
        self,
        code: int,
        message: str,
    ):
        self.code = code
        self.message = message

        super().__init__(
            f"MCP error {code}: {message}"
        )


class MCPToolError(MCPError):
    """MCP 工具内部执行失败。"""


class MCPTimeoutError(MCPError):
    """客户端等待 MCP 响应超时。"""
class BugFixMcpClient:
    """通过 stdio 与 BugFix MCP Server 通信。"""

    def __init__(self):

        self.name = "bugfix-client"
        self.version = "1.0.0"

        self.protocol_version = "2024-11-05"

        self._process: asyncio.subprocess.Process | None = None

        self._request_id = 0

        self._initialized = False

        self.server_info: dict[str, Any] = {}

        self.server_capabilities: dict[str, Any] = {}

        self._request_lock = asyncio.Lock()
    async def start(self) -> None:
        """启动 MCP Server 子进程。"""

        if (
            self._process is not None
            and self._process.returncode is None
        ):
            return

        project_root = Path(__file__).resolve().parent.parent

        self._process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            "-m",
            "mcp_server.mcp_server",
            "--stdio",
            cwd=str(project_root),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=None,
            limit=1024 * 1024,
        )

        self._initialized = False
        self._request_id = 0

        self.server_info = {}
        self.server_capabilities = {}
    def _require_process(self) -> asyncio.subprocess.Process:
        """获取正在运行的 MCP Server 子进程。"""

        if (
            self._process is None
            or self._process.returncode is not None
        ):
            raise RuntimeError(
                "MCP Server is not running"
            )

        return self._process

    async def _send_message(
        self,
        message: dict[str, Any],
    ) -> None:
        """向 MCP Server 发送一条 JSON-RPC 消息。"""

        process = self._require_process()

        if process.stdin is None:
            raise RuntimeError(
                "MCP Server stdin is unavailable"
            )

        data = json.dumps(
            message,
            ensure_ascii=False,
        )

        process.stdin.write(
            (data + "\n").encode("utf-8")
        )

        await process.stdin.drain()

    async def _read_message(self) -> dict[str, Any]:
        """从 MCP Server 的标准输出读取一条消息。"""

        process = self._require_process()

        if process.stdout is None:
            raise RuntimeError(
                "MCP Server stdout is unavailable"
            )

        line = await process.stdout.readline()

        if not line:
            raise RuntimeError(
                "MCP Server closed its output stream"
            )

        message = json.loads(
            line.decode("utf-8")
        )

        if not isinstance(message, dict):
            raise RuntimeError(
                "Invalid MCP message"
            )

        if message.get("jsonrpc") != "2.0":
            raise RuntimeError(
                "Invalid JSON-RPC version"
            )

        return message

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """发送 JSON-RPC 请求并等待响应。"""

        async with self._request_lock:

            self._request_id += 1

            req_id = self._request_id

            message = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }

            async def exchange() -> dict[str, Any]:

                await self._send_message(message)

                response = await self._read_message()

                if response.get("id") != req_id:
                    raise RuntimeError(
                        f"Response ID mismatch: "
                        f"expected {req_id}, "
                        f"got {response.get('id')}"
                    )

                return response

            try:
                response = await asyncio.wait_for(
                    exchange(),
                    timeout=timeout,
                )

            except asyncio.TimeoutError as exc:
                await self.stop()

                raise MCPTimeoutError(
                    f"MCP request '{method}' "
                    f"timed out after {timeout:g}s"
                ) from exc

            except asyncio.CancelledError:
                await self.stop()
                raise

            except Exception:
                await self.stop()
                raise

            if "error" in response:
                error = response["error"]

                if not isinstance(error, dict):
                    raise MCPProtocolError(
                        "Invalid JSON-RPC error object"
                    )

                code = error.get("code")
                message = error.get("message")

                if (
                        type(code) is not int
                        or not isinstance(message, str)
                ):
                    raise MCPProtocolError(
                        "Invalid JSON-RPC error fields"
                    )

                raise MCPRequestError(
                    code=code,
                    message=message,
                )

            result = response.get("result")

            if not isinstance(result, dict):
                raise MCPProtocolError(
                    "Invalid MCP response result"
                )

            return result
    async def notify(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> None:
        """发送 JSON-RPC 通知，无需等待响应。"""

        message = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
        }

        await self._send_message(message)

    async def initialize(self) -> dict[str, Any]:
        """与 MCP Server 完成初始化握手。"""

        if self._initialized:
            return self.server_info

        result = await self.request(
            "initialize",
            {
                "protocolVersion": self.protocol_version,

                "capabilities": {},

                "clientInfo": {
                    "name": self.name,
                    "version": self.version,
                },
            },
        )

        server_version = result.get("protocolVersion")

        if server_version != self.protocol_version:
            await self.stop()

            raise RuntimeError(
                f"Unsupported MCP protocol version: "
                f"{server_version}"
            )

        server_info = result.get("serverInfo")

        capabilities = result.get("capabilities")

        if (
            not isinstance(server_info, dict)
            or not isinstance(capabilities, dict)
        ):
            await self.stop()

            raise RuntimeError(
                "Invalid MCP initialization response"
            )

        self.server_info = server_info

        self.server_capabilities = capabilities

        await self.notify(
            "notifications/initialized"
        )

        self._initialized = True

        return self.server_info
    async def list_tools(
        self,
    ) -> list[dict[str, Any]]:
        """获取 MCP Server 提供的工具列表。"""

        if not self._initialized:
            raise RuntimeError(
                "MCP Client is not initialized"
            )

        if "tools" not in self.server_capabilities:
            raise RuntimeError(
                "MCP Server does not support tools"
            )

        result = await self.request(
            "tools/list",
        )

        tools = result.get("tools")

        if not isinstance(tools, list):
            raise RuntimeError(
                "Invalid tools/list response"
            )

        for tool in tools:
            if (
                not isinstance(tool, dict)
                or not isinstance(tool.get("name"), str)
                or not isinstance(tool.get("inputSchema"), dict)
            ):
                raise RuntimeError(
                    "Invalid tool definition"
                )

        return tools
    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float = 310.0,
    ) -> dict[str, Any]:
        """调用 MCP Server 提供的工具。"""

        if not self._initialized:
            raise RuntimeError(
                "MCP Client is not initialized"
            )

        if "tools" not in self.server_capabilities:
            raise RuntimeError(
                "MCP Server does not support tools"
            )

        result = await self.request(
            "tools/call",
            {
                "name": name,
                "arguments": (
                    arguments if arguments is not None else {}
                ),
            },
            timeout=timeout,
        )

        content = result.get("content")

        if not isinstance(content, list):
            raise MCPProtocolError(
                "Invalid tools/call response"
            )

        is_error = result.get("isError", False)

        if not isinstance(is_error, bool):
            raise MCPProtocolError(
                "Invalid tools/call error flag"
            )

        return result

    @staticmethod
    def parse_tool_result(
            result: dict[str, Any],
    ) -> dict[str, Any]:
        """解析 BugFix MCP 服务端返回的工具结果。"""

        content = result.get("content")

        if not isinstance(content, list) or not content:
            raise MCPProtocolError(
                "Tool returned empty content"
            )

        block = content[0]

        if (
                not isinstance(block, dict)
                or block.get("type") != "text"
        ):
            raise MCPProtocolError(
                "Expected a text content block"
            )

        text = block.get("text")

        if not isinstance(text, str):
            raise MCPProtocolError(
                "Invalid tool text content"
            )

        try:
            data = json.loads(text)

        except json.JSONDecodeError as exc:
            raise MCPProtocolError(
                "Tool returned invalid JSON"
            ) from exc

        if not isinstance(data, dict):
            raise MCPProtocolError(
                "Expected tool result to be an object"
            )

        if result.get("isError", False):
            raise MCPToolError(
                data.get("error", "Tool execution failed")
            )

        return data

    async def stop(self) -> None:
        """关闭 MCP Server 子进程。"""

        process = self._process

        if process is None:
            return

        try:
            if process.returncode is None:

                if process.stdin is not None:
                    process.stdin.close()

                try:
                    await asyncio.wait_for(
                        process.wait(),
                        timeout=5,
                    )

                except asyncio.TimeoutError:
                    if process.returncode is None:
                        process.kill()

                    await process.wait()

        finally:
            self._process = None
            self._initialized = False

            self.server_info = {}
            self.server_capabilities = {}

async def run_analysis_demo(
    client: BugFixMcpClient,
    code: str,
) -> dict[str, Any]:
    """通过 MCP 调用真实的代码分析工具。"""

    print("\n========== MCP 代码分析 ==========")

    print("\n提交的原始代码：")
    print(code)

    print("正在调用 Reviewer 和 Analyzer...")

    result = await client.call_tool(
        "analyze_code",
        {
            "code": code,
            "language": "python",
        },
    )

    data = client.parse_tool_result(result)

    review = data["review"]
    discussion = data["discussion"]
    analysis = data["analysis"]

    print("\n========== Reviewer 审查结果 ==========")

    print("疑似 Bug 数量：", review["bugs_found"])

    print("代码质量：", review["code_quality"])

    print(
        json.dumps(
            review["candidates"],
            ensure_ascii=False,
            indent=2,
        )
    )

    print("\n========== Agent 讨论结果 ==========")

    print("是否达成共识：", discussion["agreed"])

    print(
        json.dumps(
            discussion["consensus"],
            ensure_ascii=False,
            indent=2,
        )
    )

    print("\n========== Analyzer 分析结果 ==========")

    print("Bug 位置：", analysis["bug_location"])

    print("Bug 类型：", analysis["bug_type"])

    print("根本原因：", analysis["root_cause"])

    print("修复建议：", analysis["fix_suggestion"])

    print("置信度：", analysis["confidence"])

    print("\n确认的 Bug：")

    print(
        json.dumps(
            analysis["confirmed_bugs"],
            ensure_ascii=False,
            indent=2,
        )
    )
    return data
async def run_step_by_step_demo(
    client: BugFixMcpClient,
    code: str,
) -> None:
    """由 MCP Client 编排分析、修复和验证流程。"""

    # 第一步：分析代码。
    analysis_data = await run_analysis_demo(
        client,
        code,
    )

    review = analysis_data["review"]
    analysis = analysis_data["analysis"]

    if (
        review["bugs_found"] == 0
        or not analysis["confirmed_bugs"]
    ):
        print("\n没有确认的 Bug，结束修复流程。")
        return

    # 第二步：生成补丁。
    print("\n========== Fixer 生成补丁 ==========")

    fix_result = await client.call_tool(
        "generate_patch",
        {
            "code": code,
            "bug_location": analysis["bug_location"],
            "bug_type": analysis["bug_type"],
            "root_cause": analysis["root_cause"],
            "fix_suggestion": analysis["fix_suggestion"],
        },
    )

    fix_data = client.parse_tool_result(fix_result)

    print("\n修复补丁：")
    print(fix_data["patch"])

    print("\n修复后的代码：")
    print(fix_data["fixed_code"])

    print("\n修复说明：")
    print(fix_data["explanation"])

    # 第三步：验证修复结果。
    print("\n========== Validator 验证 ==========")

    validation_result = await client.call_tool(
        "run_test",
        {
            "original_code": code,
            "fixed_code": fix_data["fixed_code"],
            "patch": fix_data["patch"],
        },
    )

    validation_data = client.parse_tool_result(
        validation_result
    )

    print("\n模型静态判断：", validation_data["test_passed"])

    print("\n判断理由：")
    print(validation_data["validation_reason"])

    print("\n潜在副作用：")

    print(
        json.dumps(
            validation_data["side_effects"],
            ensure_ascii=False,
            indent=2,
        )
    )

    print("\n========== 分步修复结束 ==========")

    if validation_data["test_passed"]:
        print("模型静态验证通过。")
    else:
        print("模型静态验证未通过，需要继续修复。")

async def run_full_bugfix_demo(
    client: BugFixMcpClient,
    code: str,
) -> None:
    """通过一次 MCP 工具调用完成完整协作流程。"""

    print("\n========== MCP 完整修复 ==========")

    print("\n提交的原始代码：")
    print(code)

    print("\n正在执行多 Agent 协作修复...")

    result = await client.call_tool(
        "full_bugfix",
        {
            "code": code,
            "language": "python",
        },
        timeout=610.0,
    )

    data = client.parse_tool_result(result)

    print("\n========== 执行步骤 ==========")

    for index, step in enumerate(
        data["steps"],
        start=1,
    ):
        print(f"\n步骤 {index}：{step['step']}")

        print(
            json.dumps(
                step,
                ensure_ascii=False,
                indent=2,
            )
        )

    print("\n步骤记录总数：", data["total_steps"])

    if data.get("message") == "No bugs found":
        print("\n没有确认的 Bug，无需修复。")
        return

    print("\n========== Bug 分析结果 ==========")

    print("Bug 位置：", data["bug_location"])

    print("Bug 类型：", data["bug_type"])

    print("根本原因：", data["root_cause"])

    print("修复建议：", data["fix_suggestion"])

    print("\n========== 修复补丁 ==========")

    print(data["patch"])

    print("\n========== 修复后的代码 ==========")

    print(data["fixed_code"])

    print("\n========== 最终结果 ==========")

    print("模型静态判断：", data["test_passed"])

    print("修复流程是否成功：", data["success"])

async def main() -> None:

    mode = sys.argv[1] if len(sys.argv) > 1 else "analyze"

    if mode not in {"analyze", "steps", "full"}:
        print("支持的运行模式：analyze、steps、full")
        return

    code = """def add(a, b):
    return a - b
"""

    client = BugFixMcpClient()

    try:
        await client.start()

        print("MCP Server 进程已启动")

        server_info = await client.initialize()

        print("MCP 初始化成功")

        print("服务端信息：")
        print(
            json.dumps(
                server_info,
                ensure_ascii=False,
                indent=2,
            )
        )

        print("服务端能力：")
        print(
            json.dumps(
                client.server_capabilities,
                ensure_ascii=False,
                indent=2,
            )
        )

        result = await client.request("ping")

        print("Ping 响应：", result)

        tools = await client.list_tools()

        print(f"\n发现 {len(tools)} 个 MCP 工具")

        for index, tool in enumerate(tools, start=1):

            print(f"\n工具 {index}：{tool['name']}")

            print("功能描述：", tool.get("description", ""))

            schema = tool["inputSchema"]

            properties = schema.get("properties", {})

            required = schema.get("required", [])

            print("输入参数：")

            for name, info in properties.items():
                param_type = info.get("type", "unknown")

                description = info.get("description", "")

                required_text = (
                    "必填" if name in required else "可选"
                )

                print(
                    f"  - {name} "
                    f"({param_type}, {required_text}) "
                    f"{description}"
                )
        print("\n========== Defects4J 查询 ==========")

        for bug_id in (1, 99999):

            result = await client.call_tool(
                "query_defects4j",
                {
                    "project": "Math",
                    "bug_id": bug_id,
                },
            )

            data = client.parse_tool_result(result)

            print(f"\n查询 Math-{bug_id}")

            print("项目是否存在：", data["exists"])

            if not data["exists"]:
                print("未找到本地项目数据")
                continue

            print("是否存在补丁：", data["has_patch"])

            info = data.get("info", {})

            if data["has_patch"]:
                print("\n补丁预览：")

                print(
                    info.get("patch_preview", "")
                )

            else:
                print("未找到对应的修复补丁")
        if mode == "analyze":
            await run_analysis_demo(client, code)

        elif mode == "steps":
            await run_step_by_step_demo(client, code)

        elif mode == "full":

            await run_full_bugfix_demo(client, code)


    except MCPRequestError as exc:

        print(

            f"\nMCP 请求失败，错误码 {exc.code}，"

            f"原因：{exc.message}",

            file=sys.stderr,

        )

        raise SystemExit(1) from exc


    except MCPToolError as exc:

        print(

            f"\n工具执行失败：{exc}",

            file=sys.stderr,

        )

        raise SystemExit(1) from exc


    except MCPTimeoutError as exc:

        print(

            f"\nMCP 请求超时：{exc}",

            file=sys.stderr,

        )

        raise SystemExit(1) from exc


    except MCPProtocolError as exc:

        print(

            f"\nMCP 协议异常：{exc}",

            file=sys.stderr,

        )

        raise SystemExit(1) from exc


    except (RuntimeError, OSError, ValueError) as exc:

        print(

            f"\nMCP 客户端运行异常：{exc}",

            file=sys.stderr,

        )

        raise SystemExit(1) from exc


    finally:

        await client.stop()

        print("MCP Server 已关闭")


if __name__ == "__main__":
    asyncio.run(main())
