from __future__ import annotations
import re
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any
import json
from app.context_isolation import ContextBoundary, ContextIsolation
from app.delegation.agent_definition import AgentDefinition
import httpx
import asyncio
from app.llm_client import get_api_config

logger = logging.getLogger("delegation.sub_agent")

_SYNTHESIS_FIELD_TYPES = {
    "string": str,
    "array": list,
    "object": dict,
    "boolean": bool,
    "integer": int,
}

@dataclass
class SubAgentResult:
    """子 Agent 一次任务的执行结果。"""

    agent_type: str
    task_id: str
    success: bool
    report: str
    structured_output: dict[str, Any]
    steps: list[dict[str, Any]]
    start_time: float
    end_time: float
    error: str | None = None

    @property
    def duration(self) -> float:
        """返回任务运行时长，单位为秒。"""

        return self.end_time - self.start_time

    @property
    def step_count(self) -> int:
        """返回记录的执行步骤数量。"""

        return len(self.steps)

class SubAgent:
    """接收任务并保存执行任务所需依赖的子 Agent。"""

    def __init__(
        self,
        definition: AgentDefinition,
        task_prompt: str,
        context: dict[str, Any] | None = None,
        llm_config: dict[str, Any] | None = None,
        max_iterations: int = 3,
        tools: dict[str, Any] | None = None,
        compressor: Any = None,
        isolation: ContextIsolation | None = None,
        parent_boundary: ContextBoundary | None = None,
        extra_skills: dict[str, str] | None = None,
    ):
        self.definition = definition
        self.task_prompt = task_prompt
        self.context = context or {}
        self.llm_config = llm_config or {}
        self.max_iterations = max_iterations
        self.tools = tools or {}
        self.compressor = compressor
        self.isolation = isolation
        self.parent_boundary = parent_boundary
        self.extra_skills = extra_skills or {}

        self._task_id = uuid.uuid4().hex[:12]
        self._steps: list[dict[str, Any]] = []
        self._child_boundary: ContextBoundary | None = None

    @property
    def task_id(self) -> str:
        return self._task_id

    @property
    def agent_type(self) -> str:
        return self.definition.name

    async def run(self) -> SubAgentResult:
        """执行子 Agent 任务并返回结果。"""

        start = time.time()

        logger.info(
            "[SubAgent:%s:%s] Starting task: %s...",
            self.agent_type,
            self._task_id,
            self.task_prompt[:80],
        )

        try:
            # 有隔离管理器和父边界时，为本次任务创建子边界。
            if self.isolation and self.parent_boundary:
                self._child_boundary = self.isolation.fork(
                    parent=self.parent_boundary,
                    agent_type=self.agent_type,
                    task_prompt=self.task_prompt,
                    context=self.context,
                )

            # 运行 Agent 的 ReAct 循环，并把执行步骤整理成最终报告。
            steps = await self._run_react_loop()

            if not steps:
                raise RuntimeError(
                    "SubAgent completed without executing any steps."
                )
            report, structured = await self._synthesize(steps)

            # 有子边界时，把结构化结果合并回父边界，再清理子边界。
            if (
                self.isolation
                and self.parent_boundary
                and self._child_boundary
            ):
                self.isolation.merge(
                    parent=self.parent_boundary,
                    child=self._child_boundary,
                    child_result={
                        "report": report,
                        "structured_output": structured,
                    },
                    merge_strategy="structured_only",
                )
                self.isolation.cleanup(self._child_boundary)

            end = time.time()

            return SubAgentResult(
                agent_type=self.agent_type,
                task_id=self._task_id,
                success=True,
                report=report,
                structured_output=structured,
                steps=steps,
                start_time=start,
                end_time=end,
            )

        except Exception as exc:
            end = time.time()

            logger.exception(
                "[SubAgent:%s:%s] Task failed",
                self.agent_type,
                self._task_id,
            )

            # 执行过程中出错时，也尝试清理已经创建的子边界。
            if self._child_boundary and self.isolation:
                try:
                    self.isolation.cleanup(self._child_boundary)
                except Exception:
                    logger.exception(
                        "[SubAgent:%s] Failed to clean up child boundary",
                        self._task_id,
                    )

            return SubAgentResult(
                agent_type=self.agent_type,
                task_id=self._task_id,
                success=False,
                report=f"Task failed: {exc}",
                structured_output={},
                steps=self._steps,
                start_time=start,
                end_time=end,
                error=str(exc),
            )
    async def _run_react_loop(self) -> list[dict[str, Any]]:
        """反复执行 Think → Act，直到完成或达到轮数上限。"""

        steps: list[dict[str, Any]] = []
        memory: list[dict[str, str]] = []

        # 每次任务开始时构建系统提示词和任务提示词。
        system_msg = self._build_system_message()
        user_msg = self._build_user_message()

        for iteration in range(self.max_iterations):
            logger.debug(
                "[SubAgent:%s] Iteration %s/%s",
                self._task_id,
                iteration + 1,
                self.max_iterations,
            )

            # 如果对话上下文太长，先尝试压缩。
            if self.compressor and self.compressor.needs_compression:
                await self.compressor.compress()
                logger.debug(
                    "[SubAgent:%s] Context compressed: %s",
                    self._task_id,
                    self.compressor.stats,
                )

            # Think：让模型决定下一步行动。
            think_result = await self._think(
                system_msg,
                memory,
                user_msg,
                iteration,
            )

            if not think_result:
                raise RuntimeError(
                    "SubAgent returned an empty thinking result."
                )

            # 先记录模型的思考和行动决定。
            step = {
                "iteration": iteration + 1,
                "thought": think_result.get("analysis", ""),
                "action": think_result.get("action", "observe"),
                "action_detail": think_result.get("action_detail", ""),
            }
            steps.append(step)

            action = think_result.get("action", "")

            # Act：模型判断任务已完成。
            if action == "finalize":
                step["result"] = think_result.get("final_answer", "")
                break

            # Act：执行名称匹配的工具。
            elif action in self.tools:
                tool_result = await self._call_tool(
                    action,
                    think_result.get("action_input", {}),
                )
                step["result"] = tool_result

                # 保存工具结果，下一轮 Think 时作为上下文。
                result_str = json.dumps(
                    tool_result,
                    ensure_ascii=False,
                )
                memory.append({
                    "role": "tool",
                    "content": result_str,
                })

                if self.compressor:
                    self.compressor.add_message("tool", result_str)

            # Act：observe 表示记录模型提供的观察结果。
            elif action == "observe":
                step["result"] = think_result.get("observation", "")

            # 模型返回了未注册的行动名称。
            else:
                step["result"] = f"Unknown action: {action}"

        return steps

    async def _think(
        self,
        system_msg: str,
        memory: list[dict[str, str]],
        user_msg: str,
        iteration: int,
    ) -> dict[str, Any]  :
        """调用大模型，获取下一步行动决定。"""

        messages = [
            {
                "role": "system",
                "content": system_msg,
            }
        ]

        # 把最近的工具结果放进本轮对话上下文。
        for entry in memory[-6:]:
            messages.append(entry)

        if iteration == 0:
            # 第一轮提供完整任务说明。
            messages.append({
                "role": "user",
                "content": user_msg,
            })
        else:
            # 后续轮次让模型根据工具结果继续。
            messages.append({
                "role": "user",
                "content": (
                    "请继续执行任务。如果已完成，请使用 finalize 动作。"
                    "使用中文回复。"
                ),
            })

        try:
            response = await self._call_llm(messages)
            return self._parse_thinking_response(response)

        except Exception:
            logger.exception(
                "[SubAgent:%s] Think failed",
                self._task_id,
            )
            raise
    def _parse_thinking_response(
        self,
        response: str,
    ) -> dict[str, Any]:
        """把模型的思考响应解析为行动字典。"""

        try:
            json_str = self._extract_json(response)
            data = json.loads(json_str)
            return data

        except (json.JSONDecodeError, ValueError):
            # 模型返回普通文本时，把整段文本当成最终回答。
            return {
                "analysis": "Task completed based on text response",
                "action": "finalize",
                "final_answer": response,
            }

    def _extract_json(self, text: str) -> str:
        """从模型文本中提取 JSON 内容。"""

        # 只去掉包住整个回答的围栏，保留 JSON 字符串中的代码围栏。
        match = re.fullmatch(
            r"\s*```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```\s*",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            return match.group(1).strip()

        # 找不到代码围栏时，提取第一个 { 到最后一个 } 之间的内容。
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            return match.group(0).strip()

        # 没找到 JSON 样式内容，就把原文本交给 json.loads 尝试。
        return text


    async def _call_llm(
            self,
            messages: list[dict[str, str]],
    ) -> str:
        """向模型发送多轮消息并返回模型文本。"""

        default_config = get_api_config()

        api_key = (
                self.llm_config.get("api_key")
                or self.llm_config.get("openai_api_key")
                or default_config["api_key"]
        )
        base_url = (
                self.llm_config.get("base_url")
                or self.llm_config.get("openai_base_url")
                or default_config["base_url"]
        ).rstrip("/")
        model = (
                self.llm_config.get("model")
                or default_config["model"]
        )

        if not api_key:
            raise RuntimeError(
                "Missing API key. Set DEEPSEEK_API_KEY in the project .env file."
            )

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": 4000,
            "temperature": 0.3,
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            data: dict[str, Any] = response.json()

        try:
            choice = data["choices"][0]
            message = choice["message"]
            content = message.get("content")
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(
                "The model API returned an unexpected response format."
            ) from exc

        if not isinstance(content, str) or not content.strip():
            finish_reason = choice.get("finish_reason", "unknown")
            reasoning_present = bool(message.get("reasoning_content"))

            raise RuntimeError(
                "The model API returned empty content "
                f"(finish_reason={finish_reason}, "
                f"reasoning_content_present={reasoning_present})."
            )

        return content.strip()

    def _describe_tools(self) -> str:
        """把可用工具整理成提示词中的文字列表。"""

        if not self.tools:
            return "无特殊工具，仅可进行分析和推理。"

        lines = []

        for name, func in self.tools.items():
            doc = getattr(func, "__doc__", "无描述") or "无描述"
            first_line = doc.strip().split("\n")[0]
            lines.append(f"- **{name}**: {first_line}")

        return "\n".join(lines)

    def _extract_skill_body(self, content: str) -> str:
        """去掉 Skill Markdown 文件顶部的 YAML front matter。"""
        if not content.startswith("---"):
            return content
        end_index = content.find("\n---", 4)
        if end_index == -1:
            return content
        return content[end_index + 4:].lstrip("\n")

    def _build_system_message(self) -> str:
        """构建包含角色、工具、格式规则和动态 Skill 的系统提示词。"""
        tools_desc = self._describe_tools()
        schema_desc = json.dumps(
            self.definition.output_schema,
            ensure_ascii=False,
            indent=2,
        )
        base = f"""{self.definition.system_prompt}

        ## 可用工具
        {tools_desc}

        ## 输出格式要求
        你必须以JSON格式输出每一步的决策:

        {{
          "analysis": "对当前状态的分析（中文）",
          "action": "工具名称 或 observe 或 finalize",
          "action_input": {{"param": "value"}},
          "action_detail": "动作说明（中文）"
        }}

        如果任务已完成，使用 action="finalize" 并提供:
        {{
          "analysis": "任务完成总结",
          "action": "finalize",
          "final_answer": "完整的执行结果报告（中文）"
        }}

        ## 输出Schema
        最终报告必须符合以下结构:
        {schema_desc}
        """

        if self.extra_skills:
            skill_sections = []
            for skill_name, skill_body in self.extra_skills.items():
                body_only = self._extract_skill_body(skill_body)
                truncated = body_only[:800]
                if len(body_only) > 800:
                    truncated += (
                        "\n\n[... 内容已截断，完整内容可通过 "
                        "load_skill 获取 ...]"
                    )
                skill_sections.append(
                    f"### 动态加载 Skill: {skill_name}\n{truncated}"
                )
            base += "\n## 动态加载的扩展技能（根据任务自动匹配）\n\n"
            base += "\n\n".join(skill_sections)
            base += "\n\n请结合以上扩展技能完成当前任务。\n"

        return base

    def _build_user_message(self) -> str:
        """构建首轮发送给模型的任务消息。"""
        context_str = json.dumps(
            self.context,
            ensure_ascii=False,
            indent=2,
        )
        return f"""## 任务
        {self.task_prompt}
    
        ## 上下文
        {context_str}
    
        请开始执行任务。先分析当前状态，然后选择下一步动作。使用中文回复。"""

    def _build_synthesize_system(self) -> str:
        """构建最终报告阶段的系统提示词。"""
        fields = []
        example = {"report": "填写面向用户的中文报告"}
        for field, spec in self.definition.output_schema.items():
            if not isinstance(spec, dict):
                spec = {"type": spec}
            field_type = spec.get("type", "string")
            description = spec.get("description", "")
            fields.append(f"- {field} ({field_type})：{description}")
            example_type = _SYNTHESIS_FIELD_TYPES.get(field_type, str)
            example[field] = spec.get("example", example_type())

        fields_text = "\n".join(fields)
        example_json = json.dumps(example, ensure_ascii=False, indent=2)
        role_prompt = self.definition.system_prompt or f"你是{self.definition.description}。"
        return (
            f"{role_prompt}\n\n"
            "根据原始任务、上下文和执行步骤生成最终结果。"
            "使用任务的真实内容替换示例值。没有条目时使用空数组。\n"
            "只输出一个合法 JSON 对象。把下列字段和中文 report 放在同一个顶层对象。"
            "不要使用外层 Markdown 围栏或 structured_output、data 等包装字段。"
            "report 可以包含 Markdown，代码和补丁须作为 JSON 字符串正确转义。\n\n"
            f"字段说明：\n{fields_text}\n\n"
            f"输出示例：\n{example_json}"
        )

    async def _synthesize(
        self,
        steps: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any]]:
        """把 ReAct 执行步骤汇总成报告和结构化结果。"""

        if not steps:
            return "No steps executed.", {}

        steps_summary = json.dumps(
            steps,
            ensure_ascii=False,
            indent=2,
        )

        messages = [
            {
                "role": "system",
                "content": self._build_synthesize_system(),
            },
            {
                "role": "user",
                "content": (
                    f"任务：{self.task_prompt}\n\n"
                    "上下文（包括源代码、期望行为和前序 Agent 结果）：\n"
                    f"{json.dumps(self.context, ensure_ascii=False, indent=2)}\n\n"
                    f"执行步骤:\n{steps_summary}\n\n"
                    "请结合任务上下文和执行步骤，按指定格式生成最终结果。"
                ),
            },
        ]

        try:
            response = await self._call_llm(messages)
            try:
                return self._parse_synthesize_response(response)
            except ValueError as exc:
                logger.warning(
                    "[SubAgent:%s:%s] Invalid synthesis result; requesting a correction: %s",
                    self.agent_type,
                    self._task_id,
                    exc,
                )
                messages.extend([
                    {"role": "assistant", "content": response},
                    {
                        "role": "user",
                        "content": (
                            f"上一次回答未通过格式校验：{exc}\n"
                            "请按系统消息中的示例，重新输出一份完整的顶层 JSON 对象。"
                            "保留原回答中有证据支持的结论，从原任务和执行步骤补齐遗漏字段。"
                            "不要编造代码变更或声称运行了未执行的测试。"
                        ),
                    },
                ])
                corrected_response = await self._call_llm(messages)
                return self._parse_synthesize_response(corrected_response)
        except Exception:
            logger.exception(
                "[SubAgent:%s] Synthesize failed",
                self._task_id,
            )
            raise

    def _parse_synthesize_response(
        self,
        response: str,
    ) -> tuple[str, dict[str, Any]]:
        """把最终模型响应解析为报告和结构化结果。"""

        try:
            data = json.loads(response)
        except json.JSONDecodeError:
            try:
                data = json.loads(self._extract_json(response))
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "SubAgent synthesis response is not valid JSON."
                ) from exc

        if not isinstance(data, dict):
            raise ValueError("SubAgent synthesis response must be a JSON object.")

        output = data.get("structured_output", data)
        if not isinstance(output, dict):
            raise ValueError("structured_output must be a JSON object.")

        missing_fields = self.definition.output_schema.keys() - output.keys()
        if missing_fields:
            raise ValueError(
                f"SubAgent synthesis is missing fields: {sorted(missing_fields)}"
            )

        for field, spec in self.definition.output_schema.items():
            field_type = spec.get("type") if isinstance(spec, dict) else spec
            expected_type = _SYNTHESIS_FIELD_TYPES.get(field_type)
            if output[field] is None or (
                expected_type is not None and type(output[field]) is not expected_type
            ):
                raise ValueError(f"Invalid field '{field}': expected {field_type}.")

        structured_output = {
            key: value for key, value in output.items() if key != "report"
        }
        report = data.get("report") or output.get("report")
        if not isinstance(report, str) or not report.strip():
            report = json.dumps(structured_output, ensure_ascii=False, indent=2)
        return report, structured_output

    async def _call_tool(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
    ) -> Any:
        """查找并执行一个已注册工具。"""

        func = self.tools.get(tool_name)

        if not func:
            return {"error": f"Tool not found: {tool_name}"}

        try:
            if asyncio.iscoroutinefunction(func):
                return await func(**tool_input)

            return func(**tool_input)

        except Exception as exc:
            return {
                "error": f"Tool '{tool_name}' failed: {exc}"
            }
