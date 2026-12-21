from __future__ import annotations
from uuid import uuid4
import asyncio
import json
import logging
import sys
import re
from pathlib import Path

from typing import Any


logger = logging.getLogger("mcp_server")


class BugFixMcpServer:
    """BugFix MCP 服务端。"""

    def __init__(self):
        self.name = "bugfix-agent"
        self.version = "2.0.0"

        self.protocol_version = "2024-11-05"
        self._registry = None
        self._task_persistence = None

        self.capabilities: dict[str, Any] = {
            "tools": {},
        }

        self.tools: list[dict[str, Any]] = [
            {
                "name": "analyze_code",
                "description": (
                    "Reviewer 和 Analyzer 协同分析源代码，"
                    "识别潜在 Bug 并定位根因"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "需要分析的源代码",
                        },
                        "language": {
                            "type": "string",
                            "description": "编程语言，例如 java 或 python",
                        },
                    },
                    "required": ["code"],
                },
            },
            {
                "name": "generate_patch",
                "description": (
                    "通过 Fixer 根据 Bug 分析结果生成修复补丁"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "bug_location": {
                            "type": "string",
                            "description": "Bug 所在位置",
                        },
                        "bug_type": {
                            "type": "string",
                            "description": "Bug 类型",
                        },
                        "root_cause": {
                            "type": "string",
                            "description": "Bug 根因分析",
                        },
                        "fix_suggestion": {
                            "type": "string",
                            "description": "Analyzer 提供的修复建议",
                        },
                        "code": {
                            "type": "string",
                            "description": "原始源代码",
                        },
                    },
                    "required": [
                        "bug_location",
                        "code",
                    ],
                },
            },
            {
                "name": "run_test",
                "description": (
                    "通过 Validator 验证修复结果的正确性"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "fixed_code": {
                            "type": "string",
                            "description": "修复后的源代码",
                        },
                        "original_code": {
                            "type": "string",
                            "description": "修复前的原始代码",
                        },
                        "patch": {
                            "type": "string",
                            "description": "修复补丁",
                        },
                    },
                    "required": ["fixed_code"],
                },
            },
            {
                "name": "query_defects4j",
                "description": (
                    "查询 Defects4J 数据集中的 Bug 信息"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "project": {
                            "type": "string",
                            "description": "项目名称，例如 Math、Lang、Chart",
                        },
                        "bug_id": {
                            "type": "number",
                            "description": "Bug 编号",
                        },
                    },
                    "required": ["project"],
                },
            },
            {
                "name": "full_bugfix",
                "description": (
                    "执行完整的多 Agent 协作修复流程，"
                    "包括代码审查、根因分析、补丁生成和修复验证"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "需要修复的源代码",
                        },
                        "language": {
                            "type": "string",
                            "description": "编程语言",
                        },
                    },
                    "required": ["code"],
                },
            },
        ]

        self.client_info: dict[str, Any] = {}

        self.client_capabilities: dict[str, Any] = {}

        self._initialization_state = "new"
    @staticmethod
    def _success_response(
        req_id: int | str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """构建 JSON-RPC 成功响应。"""

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": result,
        }
    @staticmethod
    def _error_response(
        req_id: int | str | None,
        code: int,
        message: str,
    ) -> dict[str, Any]:
        """构建 JSON-RPC 错误响应。"""

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {
                "code": code,
                "message": message,
            },
        }

    async def handle_request(
            self,
            request: Any,
    ) -> dict[str, Any] | None:
        """校验并处理 MCP JSON-RPC 消息。"""

        # 1. 检查消息是否为 JSON 对象
        if not isinstance(request, dict):
            return self._error_response(
                None,
                -32600,
                "Invalid Request",
            )

        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params", {})

        # 2. 区分请求和通知
        is_notification = "id" not in request

        # 3. 检查请求 ID
        if not is_notification:
            if (
                    isinstance(req_id, bool)
                    or not isinstance(req_id, (int, str))
            ):
                return self._error_response(
                    None,
                    -32600,
                    "Invalid request id",
                )

        # 4. 检查协议版本和方法名称
        if (
                request.get("jsonrpc") != "2.0"
                or not isinstance(method, str)
                or not method
        ):
            return self._error_response(
                req_id,
                -32600,
                "Invalid Request",
            )

        # 5. 处理通知消息
        if is_notification:
            await self._handle_notification(
                method,
                params,
            )

            return None

        # 6. 检查 MCP 参数结构
        if not isinstance(params, dict):
            return self._error_response(
                req_id,
                -32602,
                "Invalid params",
            )

        # 7. 分发请求
        try:
            return await self._dispatch_request(
                req_id,
                method,
                params,
            )

        except Exception:
            logger.exception(
                "Failed to handle MCP request: %s",
                method,
            )

            return self._error_response(
                req_id,
                -32603,
                "Internal error",
            )
    def _handle_initialize(
        self,
        req_id: int | str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """处理 MCP 初始化请求。"""

        if self._initialization_state != "new":
            return self._error_response(
                req_id,
                -32600,
                "Server initialization already started",
            )

        protocol_version = params.get("protocolVersion")

        client_info = params.get("clientInfo")

        client_capabilities = params.get("capabilities")

        # 检查协议版本
        if (
            not isinstance(protocol_version, str)
            or not protocol_version.strip()
        ):
            return self._error_response(
                req_id,
                -32602,
                "Invalid protocolVersion",
            )

        # 检查客户端信息
        if (
            not isinstance(client_info, dict)
            or not isinstance(client_info.get("name"), str)
            or not isinstance(client_info.get("version"), str)
        ):
            return self._error_response(
                req_id,
                -32602,
                "Invalid clientInfo",
            )

        # 检查客户端能力
        if not isinstance(client_capabilities, dict):
            return self._error_response(
                req_id,
                -32602,
                "Invalid capabilities",
            )

        # 保存客户端信息
        self.client_info = client_info

        self.client_capabilities = client_capabilities

        # 当前服务端只支持一个协议版本
        if protocol_version != self.protocol_version:
            logger.info(
                "Client requested protocol %s, "
                "server supports %s",
                protocol_version,
                self.protocol_version,
            )

        self._initialization_state = "initializing"

        logger.info(
            "MCP initialization started for client %s",
            self.client_info["name"],
        )

        return self._success_response(
            req_id,
            {
                "protocolVersion": self.protocol_version,
                "capabilities": self.capabilities,
                "serverInfo": {
                    "name": self.name,
                    "version": self.version,
                },
            },
        )

    async def _handle_notification(
            self,
            method: str,
            params: Any,
    ) -> None:
        """处理无需响应的通知消息。"""

        if not isinstance(params, dict):
            logger.warning(
                "Invalid notification params: %s",
                method,
            )
            return

        if method == "notifications/initialized":

            if self._initialization_state != "initializing":
                logger.warning(
                    "Unexpected initialized notification, "
                    "current state: %s",
                    self._initialization_state,
                )
                return

            self._initialization_state = "ready"

            logger.info(
                "MCP initialization completed for client %s",
                self.client_info["name"],
            )

            return

        logger.debug(
            "Received MCP notification: %s",
            method,
        )
    def _find_tool(
        self,
        tool_name: str,
    ) -> dict[str, Any] | None:
        """根据工具名称查找工具定义。"""

        return next(
            (
                tool
                for tool in self.tools
                if tool["name"] == tool_name
            ),
            None,
        )
    @staticmethod
    def _validate_arguments(
        tool: dict[str, Any],
        arguments: dict[str, Any],
    ) -> str | None:
        """根据当前工具定义检查必填参数与基本类型。"""

        schema = tool.get("inputSchema", {})

        required = schema.get("required", [])

        properties = schema.get("properties", {})

        # 检查必填参数
        for field in required:

            if field not in arguments:
                return f"Missing required argument: {field}"

        # 检查参数类型
        for field, value in arguments.items():

            if field not in properties:
                continue

            field_schema = properties[field]

            expected_type = field_schema.get("type")

            if expected_type == "string":

                if not isinstance(value, str):
                    return f"Argument '{field}' must be a string"

            elif expected_type == "number":

                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                ):
                    return f"Argument '{field}' must be a number"
        if tool["name"] == "query_defects4j":
            project = arguments["project"]
            bug_id = arguments.get("bug_id", 1)

            if not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_]*",
                project,
            ):
                return "Invalid Defects4J project name"

            if (
                bug_id < 1
                or (isinstance(bug_id, float) and not bug_id.is_integer())
            ):
                return "bug_id must be a positive integer"
        return None
    @staticmethod
    def _tool_result(
        data: dict[str, Any],
        *,
        is_error: bool = False,
    ) -> dict[str, Any]:
        """构建 MCP 工具执行结果。"""

        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        data,
                        ensure_ascii=False,
                        indent=2,
                    ),
                }
            ],
            "isError": is_error,
        }
    def _get_agent_runtime(self):
        """懒加载 Agent 注册中心和任务持久化对象。"""

        if self._registry is None:
            from app.delegation.agent_registry import (
                get_agent_registry,
            )

            self._registry = get_agent_registry()

        if self._task_persistence is None:
            from app.task_persistence import TaskPersistence

            self._task_persistence = TaskPersistence()

        return self._registry, self._task_persistence

    async def _analyze_code(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """调用 Reviewer 和 Analyzer 协同分析代码。"""

        from app.context_isolation import (
            create_context_isolation,
        )
        from app.dynamic_pipeline import run_dynamic_pipeline

        code = arguments["code"]
        language = arguments.get("language", "java")

        if not code.strip():
            return {
                "error": "Code cannot be empty"
            }

        registry, task_persistence = self._get_agent_runtime()

        session_id = f"mcp_analyze_code_{uuid4().hex}"

        logger.info(
            "Starting MCP analyze_code: session=%s, language=%s",
            session_id,
            language,
        )

        pipeline_result = await run_dynamic_pipeline(
            session_id=session_id,
            description=(
                "审查提交的源代码，识别潜在 Bug，"
                "分析问题根因、影响范围并提出修复建议。"
            ),
            code=code,
            language=language,
            task_persistence=task_persistence,
            registry=registry,
            isolation=create_context_isolation(),
            mode="analyze",
            username="mcp_user",
        )

        if not pipeline_result.get("success"):
            return {
                "error": (
                    pipeline_result.get("error")
                    or "Code analysis failed"
                )
            }

        agent_results = pipeline_result.get(
            "agent_results", {}
        )

        reviewer = agent_results.get("code-reviewer") or {}

        analyzer = agent_results.get("bug-analyzer") or {}

        discussion = agent_results.get("discussion") or {}

        if not reviewer.get("success"):
            return {
                "error": (
                    reviewer.get("error")
                    or "Reviewer execution failed"
                )
            }

        if not analyzer.get("success"):
            return {
                "error": (
                    analyzer.get("error")
                    or "Analyzer execution failed"
                )
            }

        review_output = reviewer.get("structured_output") or {}

        analysis_output = analyzer.get("structured_output") or {}

        if not isinstance(review_output, dict):
            return {"error": "Invalid Reviewer output"}

        if not isinstance(analysis_output, dict):
            return {"error": "Invalid Analyzer output"}

        bugs = review_output.get("bug_candidates")

        if not isinstance(bugs, list):
            return {
                "error": "Reviewer returned invalid bug_candidates"
            }

        confirmed_bugs = analysis_output.get("confirmed_bugs")

        if not isinstance(confirmed_bugs, list):
            return {
                "error": "Analyzer returned invalid confirmed_bugs"
            }

        first_bug = (
            confirmed_bugs[0]
            if confirmed_bugs
            and isinstance(confirmed_bugs[0], dict)
            else {}
        )

        return {
            "review": {
                "bugs_found": len(bugs),
                "candidates": bugs,
                "code_quality": review_output.get(
                    "code_quality", "unknown"
                ),
            },
            "discussion": {
                "agreed": discussion.get("agreed", False),
                "consensus": discussion.get("consensus", {}),
            },
            "analysis": {
                "confirmed_bugs": confirmed_bugs,

                "bug_location": (
                    analysis_output.get("bug_location")
                    or first_bug.get("location")
                    or "unknown"
                ),
                "bug_type": (
                    analysis_output.get("bug_type")
                    or first_bug.get("type")
                    or "unknown"
                ),
                "root_cause": (
                    analysis_output.get("root_cause")
                    or analysis_output.get("root_cause_summary")
                    or first_bug.get("root_cause")
                    or "unknown"
                ),
                "fix_suggestion": (
                    analysis_output.get("fix_suggestion")
                    or analysis_output.get("fix_strategy")
                    or first_bug.get("recommended_fix")
                    or "unknown"
                ),
                "confidence": analysis_output.get(
                    "confidence", 0.5
                ),
            },
        }
    async def _generate_patch(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """根据已有的 Bug 分析结果，调用 Fixer 生成补丁。"""

        from app.context_isolation import (
            create_context_isolation,
        )
        from app.delegation.sub_agent import SubAgent

        code = arguments["code"]
        bug_location = arguments["bug_location"]

        if not code.strip():
            return {"error": "Code cannot be empty"}

        if not bug_location.strip():
            return {"error": "Bug location cannot be empty"}

        # 1. 获取 Fixer 定义。
        registry, _ = self._get_agent_runtime()

        definition = registry.get("code-fixer")

        if definition is None:
            return {
                "error": "Agent definition not found: code-fixer"
            }

        # 2. 整理调用者提供的分析结果。
        analysis_result = {
            "bug_location": bug_location,
            "bug_type": arguments.get("bug_type", ""),
            "root_cause": arguments.get("root_cause", ""),
            "fix_suggestion": arguments.get(
                "fix_suggestion", ""
            ),
        }

        # 3. 构建 Fixer 上下文。
        context = {
            "code": code,
            "analysis_result": analysis_result,
            "fix_discussion": {
                "consensus": {
                    "fix_approach": analysis_result[
                        "fix_suggestion"
                    ]
                }
            },
        }

        # 4. 创建本次调用的独立上下文。
        session_id = f"mcp_generate_patch_{uuid4().hex}"

        isolation = create_context_isolation()

        root_boundary = isolation.create_root_boundary(
            user_id=session_id,
        )

        logger.info(
            "Starting MCP generate_patch: session=%s",
            session_id,
        )

        # 5. 创建并执行 Fixer。
        fixer = SubAgent(
            definition=definition,
            task_prompt=(
                "根据上下文中的原始代码 code 和分析结果 "
                "analysis_result，生成修复补丁。"
                "参考 fix_discussion 中的修复建议，"
                "遵循最小化修改原则，保持原有代码风格。"
                "直接根据提供的代码进行分析，无需调用文件工具。"
                "输出 unified diff 格式的 patch、"
                "完整的 fixed_code 和 changes 数组。"
                "在 report 中用中文说明修复原因和修改内容。"
            ),
            context=context,
            isolation=isolation,
            parent_boundary=root_boundary,
            max_iterations=4,
        )

        result = await fixer.run()

        # 6. 检查执行结果。
        if not result.success:
            return {
                "error": (
                    result.error
                    or "Fixer execution failed"
                )
            }

        output = result.structured_output

        patch = output.get("patch")
        fixed_code = output.get("fixed_code")

        if not isinstance(patch, str) or not patch.strip():
            return {
                "error": "Fixer returned an empty patch"
            }

        if (
            not isinstance(fixed_code, str)
            or not fixed_code.strip()
        ):
            return {
                "error": "Fixer returned empty fixed code"
            }

        # 7. 转换为 MCP 工具的业务返回结构。
        return {
            "patch": patch,
            "fixed_code": fixed_code,
            "explanation": (
                output.get("fix_explanation")
                or result.report
            ),
            "confidence": output.get("confidence", 0.5),
        }
    async def _run_test(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """调用 Validator 对修复结果进行静态验证。"""

        from app.context_isolation import (
            create_context_isolation,
        )
        from app.delegation.sub_agent import SubAgent

        # 1. 获取调用参数。
        fixed_code = arguments["fixed_code"]
        original_code = arguments.get("original_code", "")
        patch = arguments.get("patch", "")

        if not fixed_code.strip():
            return {
                "error": "Fixed code cannot be empty"
            }

        # 2. 获取 Validator 定义。
        registry, _ = self._get_agent_runtime()

        definition = registry.get("test-validator")

        if definition is None:
            return {
                "error": "Agent definition not found: test-validator"
            }

        # 3. 构造验证上下文。
        context = {
            "code": original_code,
            "fixed_code": fixed_code,
            "patch": patch,
            "code-fixer_output": {
                "fixed_code": fixed_code,
                "patch": patch,
            },
        }

        # 4. 创建独立的上下文边界。
        session_id = f"mcp_run_test_{uuid4().hex}"

        isolation = create_context_isolation()

        root_boundary = isolation.create_root_boundary(
            user_id=session_id,
        )

        logger.info(
            "Starting MCP run_test: session=%s",
            session_id,
        )

        # 5. 创建并执行 Validator。
        validator = SubAgent(
            definition=definition,
            task_prompt=(
                "根据原始代码 code、修复后的 fixed_code "
                "以及 patch，对修复结果进行静态验证。"
                "检查修复是否正确、是否引入新的问题、"
                "是否存在明显的副作用。"
                "如果缺少原始代码或补丁，请说明验证范围受到的限制。"
                "当前没有提供代码执行工具，禁止声称实际运行过测试。"
                "bug_results 中每项的 executed 必须为 false。"
                "输出 test_passed、bug_results、new_issues "
                "和 recommendation。"
                "在 report 中用中文详细说明判断依据。"
            ),
            context=context,
            isolation=isolation,
            parent_boundary=root_boundary,
            max_iterations=4,
        )

        result = await validator.run()

        # 6. 检查 Agent 是否成功执行。
        if not result.success:
            return {
                "error": (
                    result.error
                    or "Validator execution failed"
                )
            }

        output = result.structured_output

        test_passed = output.get("test_passed")

        if not isinstance(test_passed, bool):
            return {
                "error": "Validator returned invalid test_passed"
            }

        new_issues = output.get("new_issues", [])

        if not isinstance(new_issues, list):
            return {
                "error": "Validator returned invalid new_issues"
            }

        # 7. 转换为 MCP 工具返回结构。
        return {
            "test_passed": test_passed,

            "validation_reason": (
                output.get("validation_reason")
                or result.report
            ),

            "side_effects": output.get(
                "side_effects",
                new_issues,
            ),

            "quality_score": output.get(
                "quality_score",
                0,
            ),

            "confidence": output.get(
                "confidence",
                0.5,
            ),
        }
    async def _discuss_fix_strategy(
        self,
        code: str,
        language: str,
        analysis: dict[str, Any],
    ) -> dict[str, Any]:
        """让 Analyzer 和 Fixer 讨论修复策略。"""

        from app.communication import (
            AgentCommunicationBus,
            DiscussionProtocol,
        )
        from app.llm_client import call_llm

        # 1. 创建本次讨论的通信总线。
        comm_bus = AgentCommunicationBus()

        comm_bus.register_agent("bug-analyzer")
        comm_bus.register_agent("code-fixer")

        # 2. 创建讨论协议。
        protocol = DiscussionProtocol(
            comm_bus=comm_bus,
            llm_caller=lambda prompt: call_llm(
                prompt,
                max_tokens=4000,
            ),
        )

        # 3. 发起修复策略讨论。
        discussion = await protocol.discuss(
            agent1="bug-analyzer",
            agent2="code-fixer",
            topic="Bug 修复策略",

            initial_data={
                "agent1_view": (
                    analysis.get("fix_suggestion")
                    or "请根据 Bug 根因提出最小化修复方案"
                ),
                "analysis": analysis,
            },

            case_context={
                "code": code,
                "language": language,
                "bug_location": analysis.get(
                    "bug_location", ""
                ),
                "root_cause": analysis.get(
                    "root_cause", ""
                ),
                "requirement": (
                    "讨论修复方案是否正确、是否存在副作用。"
                    "如果达成共识，在 consensus 中使用 "
                    "fix_approach 字段描述最终修复方案。"
                ),
            },
        )

        logger.info(
            "Analyzer-Fixer discussion finished: "
            "agreed=%s, rounds=%s",
            discussion.get("agreed"),
            discussion.get("rounds"),
        )

        return discussion
    async def _full_bugfix(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """执行完整的多 Agent 协同修复流程。"""

        code = arguments["code"]
        language = arguments.get("language", "java")

        if not code.strip():
            return {
                "error": "Code cannot be empty"
            }

        steps: list[dict[str, Any]] = []

        # Step 1-3：Reviewer 审查、双方讨论、Analyzer 分析。
        analysis_data = await self._analyze_code(
            {
                "code": code,
                "language": language,
            }
        )

        if "error" in analysis_data:
            return {
                "error": analysis_data["error"],
                "steps": steps,
            }

        review = analysis_data["review"]
        discussion_ra = analysis_data["discussion"]
        analysis = analysis_data["analysis"]

        steps.append({
            "step": "review",
            "result": "success",
            "bugs_found": review["bugs_found"],
        })

        steps.append({
            "step": "discuss_review_analyzer",
            "agreed": discussion_ra.get("agreed", False),
        })

        steps.append({
            "step": "analyze",
            "root_cause": analysis.get(
                "root_cause", ""
            )[:100],
        })

        # 没有候选 Bug 或确认的 Bug 时，提前结束。
        if (
            review["bugs_found"] == 0
            or not analysis["confirmed_bugs"]
        ):
            steps.append({
                "step": "no_bugs_found",
                "result": "skip",
            })

            return {
                "success": False,
                "message": "No bugs found",
                "steps": steps,
                "total_steps": len(steps),
            }

        # Step 4：Analyzer 和 Fixer 讨论修复策略。
        discussion_af = await self._discuss_fix_strategy(
            code=code,
            language=language,
            analysis=analysis,
        )

        steps.append({
            "step": "discuss_analyzer_fixer",
            "agreed": discussion_af.get("agreed", False),
        })

        # 默认使用 Analyzer 的修复建议。
        fix_suggestion = analysis.get("fix_suggestion", "")

        consensus = discussion_af.get("consensus", {})

        if (
            discussion_af.get("agreed") is True
            and isinstance(consensus, dict)
        ):
            fix_approach = consensus.get("fix_approach")

            if (
                isinstance(fix_approach, str)
                and fix_approach.strip()
            ):
                fix_suggestion = fix_approach

        # Step 5：Fixer 生成补丁。
        fix_result = await self._generate_patch(
            {
                "code": code,
                "bug_location": analysis["bug_location"],
                "bug_type": analysis["bug_type"],
                "root_cause": analysis["root_cause"],
                "fix_suggestion": fix_suggestion,
            }
        )

        if "error" in fix_result:
            steps.append({
                "step": "fix",
                "patch_generated": False,
            })

            return {
                "error": fix_result["error"],
                "steps": steps,
            }

        steps.append({
            "step": "fix",
            "patch_generated": bool(fix_result["patch"]),
        })

        # Step 6：Validator 验证修复结果。
        validation_result = await self._run_test(
            {
                "original_code": code,
                "fixed_code": fix_result["fixed_code"],
                "patch": fix_result["patch"],
            }
        )

        if "error" in validation_result:
            steps.append({
                "step": "validate",
                "result": "error",
            })

            return {
                "error": validation_result["error"],
                "steps": steps,
            }

        test_passed = validation_result["test_passed"]

        steps.append({
            "step": "validate",
            "passed": test_passed,
        })

        # 汇总完整修复结果。
        return {
            "success": test_passed,
            "steps": steps,

            "bug_location": analysis["bug_location"],
            "bug_type": analysis["bug_type"],
            "root_cause": analysis["root_cause"],
            "fix_suggestion": fix_suggestion,

            "patch": fix_result["patch"],
            "fixed_code": fix_result["fixed_code"],

            "test_passed": test_passed,
            "total_steps": len(steps),
        }
    
    async def _query_defects4j(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """查询 Defects4J 本地数据集。"""

        project = arguments.get("project", "Math")
        bug_id = int(arguments.get("bug_id", 1))

        return await asyncio.to_thread(
            self._read_defects4j,
            project,
            bug_id,
        )
    def _read_defects4j(
        self,
        project: str,
        bug_id: int,
    ) -> dict[str, Any]:
        """读取 Defects4J 项目元数据和补丁。"""

        defects4j_dir = (
            Path(__file__).resolve().parent.parent
            / "data"
            / "defects4j"
        )

        project_path = (
            defects4j_dir
            / "framework"
            / "projects"
            / project
        )

        result = {
            "project": project,
            "bug_id": bug_id,
            "exists": False,
            "info": {},
        }

        if project_path.is_dir():
            result["exists"] = True

            active_bugs_file = project_path / "active-bugs.csv"

            if active_bugs_file.is_file():
                result["info"]["available_bugs"] = (
                    active_bugs_file.read_text(
                        encoding="utf-8",
                        errors="replace",
                    ).strip()[:500]
                )

            metadata_dir = project_path / "modified_classes"

            if metadata_dir.is_dir():
                result["info"]["has_modified_classes"] = True

            patch_path = (
                project_path
                / "patches"
                / f"{bug_id}.src.patch"
            )

            if patch_path.is_file():
                result["info"]["patch_preview"] = (
                    patch_path.read_text(
                        encoding="utf-8",
                        errors="replace",
                    )[:500]
                )

                result["has_patch"] = True

            else:
                result["has_patch"] = False

        project_repos = defects4j_dir / "project_repos"

        if project_repos.is_dir():
            result["available_repos"] = [
                repo.name
                for repo in project_repos.iterdir()
                if repo.is_dir()
            ]

        return result

    async def handle_tool_call(
            self,
            tool_name: str,
            arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """根据工具名称分发具体的业务逻辑。"""

        if tool_name == "query_defects4j":
            return await self._query_defects4j(arguments)

        if tool_name == "analyze_code":
            return await self._analyze_code(arguments)

        if tool_name == "generate_patch":
            return await self._generate_patch(arguments)

        if tool_name == "run_test":
            return await self._run_test(arguments)

        if tool_name == "full_bugfix":
            return await self._full_bugfix(arguments)

        raise ValueError(
            f"Unknown tool: {tool_name}"
        )
    async def _handle_tools_call(
        self,
        req_id: int | str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """处理 MCP tools/call 请求。"""

        tool_name = params.get("name")

        arguments = params.get("arguments", {})

        # 1. 检查工具名称
        if (
            not isinstance(tool_name, str)
            or not tool_name.strip()
        ):
            return self._error_response(
                req_id,
                -32602,
                "Invalid tool name",
            )

        # 2. 检查参数结构
        if not isinstance(arguments, dict):
            return self._error_response(
                req_id,
                -32602,
                "Tool arguments must be an object",
            )

        # 3. 查找工具定义
        tool = self._find_tool(tool_name)

        if tool is None:
            return self._error_response(
                req_id,
                -32602,
                f"Unknown tool: {tool_name}",
            )

        # 4. 根据工具定义校验参数
        error = self._validate_arguments(
            tool,
            arguments,
        )

        if error is not None:
            return self._error_response(
                req_id,
                -32602,
                error,
            )

        # 5. 执行具体工具
        timeout = (
            600.0
            if tool_name == "full_bugfix"
            else 300.0
        )

        try:
            data = await asyncio.wait_for(
                self.handle_tool_call(
                    tool_name,
                    arguments,
                ),
                timeout=timeout,
            )

            result = self._tool_result(
                data,
                is_error="error" in data,
            )

        except asyncio.TimeoutError:

            result = self._tool_result(
                {
                    "error": f"Tool call timed out ({timeout:g}s)"
                },
                is_error=True,
            )

        except NotImplementedError as exc:

            result = self._tool_result(
                {
                    "error": str(exc)
                },
                is_error=True,
            )

        except Exception:

            logger.exception(
                "Tool execution failed: %s",
                tool_name,
            )

            result = self._tool_result(
                {
                    "error": f"Tool execution failed: {tool_name}"
                },
                is_error=True,
            )

        # 6. 返回 JSON-RPC 响应
        return self._success_response(
            req_id,
            result,
        )
    async def _dispatch_request(
            self,
            req_id: int | str,
            method: str,
            params: dict[str, Any],
    ) -> dict[str, Any]:
        """根据方法名称分发 MCP 请求。"""

        # 初始化请求
        if method == "initialize":
            return self._handle_initialize(
                req_id,
                params,
            )

        # MCP 心跳请求
        if method == "ping":
            return self._success_response(
                req_id,
                {},
            )

        # 正常业务请求需要完成初始化
        if self._initialization_state != "ready":
            return self._error_response(
                req_id,
                -32002,
                "Server not initialized",
            )

        if method == "tools/list":
            return self._success_response(
                req_id,
                {
                    "tools": self.tools,
                },
            )
        if method == "tools/call":
            return await self._handle_tools_call(
                req_id,
                params,
            )


        return self._error_response(
            req_id,
            -32601,
            f"Unknown method: {method}",
        )

    async def run_stdio(self) -> None:
        """通过标准输入输出运行 MCP 服务。"""

        logger.info("MCP server started")

        while True:

            line = await asyncio.to_thread(
                sys.stdin.readline
            )

            if not line:
                break

            line = line.strip()

            if not line:
                continue

            try:
                request = json.loads(line)

            except json.JSONDecodeError:
                response = self._error_response(
                    None,
                    -32700,
                    "Parse error",
                )

            else:
                response = await self.handle_request(
                    request
                )

            if response is not None:
                print(
                    json.dumps(
                        response,
                        ensure_ascii=False,
                    ),
                    flush=True,
                )

        logger.info("MCP server stopped")
async def main() -> None:

    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
    )

    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    server = BugFixMcpServer()

    if "--stdio" in sys.argv:
        await server.run_stdio()

    else:
        print("BugFix MCP Server")
        print("启动命令：python -m mcp_server.mcp_server --stdio")


if __name__ == "__main__":
    asyncio.run(main())