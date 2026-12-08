from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable

logger = logging.getLogger("app.communication")

LLMCaller = Callable[[str], Awaitable[str]]


@dataclass
class AgentMessage:
    from_agent: str
    to_agent: str
    message_type: str
    content: str
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )
    confidence: float = 1.0


class AgentCommunicationBus:
    """保存 Agent 之间发送的消息。"""

    def __init__(self) -> None:
        self.message_queue: dict[str, list[AgentMessage]] = {}
        self.agents: dict[str, Any] = {}
        self.conversation_history: list[AgentMessage] = []

    def register_agent(
        self,
        agent_name: str,
        handler: Any = None,
    ) -> None:
        self.agents[agent_name] = handler
        self.message_queue.setdefault(agent_name, [])

    def send_message(self, message: AgentMessage) -> bool:
        if message.to_agent not in self.message_queue:
            logger.warning(
                "Unknown message recipient: %s",
                message.to_agent,
            )
            return False

        self.message_queue[message.to_agent].append(message)
        self.conversation_history.append(message)
        return True


class DiscussionProtocol:
    """让 Reviewer 和 Analyzer 围绕 Bug 是否成立交换意见。"""

    def __init__(
        self,
        comm_bus: AgentCommunicationBus,
        llm_caller: LLMCaller,
        max_rounds: int = 3,
    ) -> None:
        self.comm_bus = comm_bus
        self.llm_caller = llm_caller
        self.max_rounds = max_rounds

    async def discuss(
        self,
        agent1: str,
        agent2: str,
        topic: str,
        initial_data: dict[str, Any],
        *,
        case_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        history: list[AgentMessage] = []
        disagreements: list[str] = []
        agreed = False
        consensus: dict[str, Any] = {}

        first_message = AgentMessage(
            from_agent=agent1,
            to_agent=agent2,
            message_type="discuss",
            content=f"我的分析结果是：{initial_data.get('agent1_view', '')}",
            data=initial_data,
        )
        self.comm_bus.send_message(first_message)
        history.append(first_message)

        agent2_response = await self._generate_response(
            responder=agent2,
            initiator=agent1,
            received_message=first_message,
            topic=topic,
            case_context=case_context,
        )
        history.append(agent2_response)

        if agent2_response.data.get("agree", False):
            agreed = True
            consensus = agent2_response.data.get(
                "consensus",
                initial_data,
            )

        round_number = 1

        while not agreed and round_number < self.max_rounds:
            round_number += 1

            agent1_response = await self._generate_response(
                responder=agent1,
                initiator=agent2,
                received_message=agent2_response,
                topic=topic,
                case_context=case_context,
            )
            history.append(agent1_response)

            if agent1_response.data.get("agree", False):
                agreed = True
                consensus = agent1_response.data.get("consensus", {})
                break

            agent2_response = await self._generate_response(
                responder=agent2,
                initiator=agent1,
                received_message=agent1_response,
                topic=topic,
                case_context=case_context,
            )
            history.append(agent2_response)

            if agent2_response.data.get("agree", False):
                agreed = True
                consensus = agent2_response.data.get("consensus", {})
                break

            disagreements.append(
                agent2_response.data.get("disagreement_point", "")
            )

        return {
            "agreed": agreed,
            "consensus": consensus,
            "disagreements": disagreements,
            "rounds": round_number,
            "discussion_history": [
                {
                    "from": message.from_agent,
                    "to": message.to_agent,
                    "content": message.content,
                    "data": message.data,
                }
                for message in history
            ],
        }

    async def _generate_response(
        self,
        responder: str,
        initiator: str,
        received_message: AgentMessage,
        topic: str,
        case_context: dict[str, Any] | None,
    ) -> AgentMessage:
        prompt = f"""你是 {responder} Agent，正在和 {initiator} Agent
讨论：{topic}

原始任务证据：
{json.dumps(case_context or {}, ensure_ascii=False, indent=2)}

对方的观点：
{received_message.content}

附带数据：
{json.dumps(received_message.data, ensure_ascii=False, indent=2)}

请对照原始任务证据判断是否同意。若不同意，说明分歧并提出你的观点。
输出 JSON，包含 agree、reason、my_view、consensus、
disagreement_point、confidence 字段。只输出 JSON。"""

        response_text = await self.llm_caller(prompt)
        response_data: dict[str, Any]

        try:
            json_start = response_text.find("{")
            json_end = response_text.rfind("}") + 1

            if json_start < 0 or json_end <= json_start:
                raise ValueError("No JSON object in model response")

            parsed = json.loads(response_text[json_start:json_end])
            if not isinstance(parsed, dict):
                raise ValueError("Model response JSON is not an object")

            response_data = parsed
        except (json.JSONDecodeError, ValueError):
            response_data = {
                "agree": False,
                "reason": "无法解析讨论结果",
                "confidence": 0.5,
            }

        return AgentMessage(
            from_agent=responder,
            to_agent=initiator,
            message_type="discuss",
            content=f"我的回应：{response_data.get('reason', '')}",
            data=response_data,
            confidence=response_data.get("confidence", 0.5),
        )
