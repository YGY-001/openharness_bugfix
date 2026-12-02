from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
import asyncio
import logging
import uuid
import json
from collections.abc import Awaitable, Callable, AsyncIterator

logger = logging.getLogger(__name__)

class InterruptType(Enum):
    """人工介入请求的类别。"""

    APPROVAL = "approval"
    DATA_REQUEST = "data_request"
    CONFIRMATION = "confirmation"


class ApprovalDecision(Enum):
    """人工审批的决定。"""

    APPROVED = "approved"
    REJECTED = "rejected"
    MODIFIED = "modified"


@dataclass
class HITLConfig:
    """人工介入功能的配置。"""

    data_tools: list[str] = field(
        default_factory=lambda: [
            "request_missing_info",
            "request_reproduction_steps",
            "request_env_version",
        ]
    )

    interrupt_before: list[str] = field(default_factory=list)
    interrupt_after: list[str] = field(default_factory=list)

    interrupt_on_tools: list[str] = field(
        default_factory=lambda: [
            "write_file",
            "git_commit",
            "apply_patch",
        ]
    )

    approval_timeout: int = 300
    auto_approve_safe_ops: bool = True

    safe_tools: list[str] = field(
        default_factory=lambda: [
            "read_file",
            "grep_search",
            "glob_search",
        ]
    )

    require_approval_for_severity: list[str] = field(
        default_factory=lambda: ["HIGH", "CRITICAL"]
    )

    log_approvals: bool = True
    approval_log_path: str = "data/approval_log.jsonl"


@dataclass
class DataRequest:
    """Agent 向用户请求补充信息。"""

    request_id: str
    tool_name: str
    question: str
    expected_format: str
    context: dict[str, Any]
    timestamp: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )


@dataclass
class DataResponse:
    """用户对补充信息请求的回答。"""

    request_id: str
    answer: str
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )


@dataclass
class ApprovalRequest:
    """Agent 向用户请求批准某个操作。"""

    request_id: str
    request_type: InterruptType
    action: str
    detail: dict[str, Any]
    severity: str = "MEDIUM"
    timestamp: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )
    timeout: int = 300
    current_state: dict[str, Any] = field(default_factory=dict)
    conversation_summary: str = ""


@dataclass
class ApprovalResponse:
    """用户对操作审批请求的决定。"""

    request_id: str
    decision: ApprovalDecision
    comment: str = ""
    modifications: dict[str, Any] = field(default_factory=dict)
    responder: str = "human"
    timestamp: str = field(
        default_factory=lambda: datetime.now().isoformat()
    )


@dataclass
class HITLEvent:
    """人工介入流程产生的事件。"""

    event_type: str
    request: ApprovalRequest | None = None
    data_request: DataRequest | None = None
    response: ApprovalResponse | None = None
    data_response: DataResponse | None = None
    message: str = ""

HITLEventCallback = Callable[[HITLEvent], Awaitable[None]]

class HITLManager:
    """管理 Agent 发出的人工介入请求。"""

    def __init__(self, config: HITLConfig | None = None):
        self.config = config or HITLConfig()

        # request_id -> 正在等待回答的数据请求
        self._pending_data_requests: dict[str, DataRequest] = {}

        # 正在等待审批的请求
        self._pending_approvals: dict[str, ApprovalRequest] = {}
        # 已经完成审批的记录
        self._approval_log: list[dict[str, Any]] = []

        #  正在等待确认的请求
        self._pending_confirmations: dict[str, ApprovalRequest] = {}

        # request_id -> 用来接收用户回答的 asyncio.Queue
        self._response_queues: dict[str, asyncio.Queue] = {}

    def get_interrupt_before_nodes(self) -> list[str]:
        """返回需要在执行前检查的节点名称。"""
        return list(self.config.interrupt_before)

    def get_interrupt_after_nodes(self) -> list[str]:
        """返回需要在执行后检查的节点名称。"""
        return list(self.config.interrupt_after)

    def should_interrupt_tool(
        self,
        tool_name: str,
        tool_input: dict[str, Any] | None = None,
    ) -> bool:
        """判断一个工具是否属于需要审批的操作。"""

        if (
            self.config.auto_approve_safe_ops
            and tool_name in self.config.safe_tools
        ):
            return False

        return tool_name in self.config.interrupt_on_tools

    def should_interrupt_node(self, node_name: str) -> bool:
        """判断节点名称是否配置在 interrupt_before 中。"""
        return node_name in self.config.interrupt_before

    async def data_interrupt(
        self,
        tool_name: str,
        question: str,
        expected_format: str = "free_text",
        context: dict[str, Any] | None = None,
        timeout: int = 300,
    ) -> AsyncIterator[HITLEvent]:
        """发出数据请求，等待用户回答，然后产生恢复事件。"""

        request = DataRequest(
            request_id=f"data-{uuid.uuid4().hex[:12]}",
            tool_name=tool_name,
            question=question,
            expected_format=expected_format,
            context=context or {},
        )

        # 先登记请求和队列，再发出中断事件。
        # 这样其他代码收到事件后，就可以用 request_id 提交回答。
        self._pending_data_requests[request.request_id] = request
        queue: asyncio.Queue = asyncio.Queue()
        self._response_queues[request.request_id] = queue

        logger.info(
            "[HITL] Waiting for user input: %s",
            request.request_id,
        )

        # 第一个事件：告诉调用者“这里需要人来回答”。
        yield HITLEvent(
            event_type="interrupt",
            data_request=request,
            message=f"[数据补充] {question}",
        )

        try:
            # 暂停当前协程，直到有人把 DataResponse 放进 queue，
            # 或者等待时间超过 timeout 秒。
            response: DataResponse = await asyncio.wait_for(
                queue.get(),
                timeout=timeout,
            )

            logger.info(
                "[HITL] Received user input: %s",
                request.request_id,
            )

            # 第二个事件：把用户回答交还给调用者。
            yield HITLEvent(
                event_type="resume",
                data_request=request,
                data_response=response,
                message=f"[已收到回答] {response.answer}",
            )

        except asyncio.TimeoutError:
            # 等待超时后，不再继续等，发出 timeout 事件。
            logger.warning(
                "[HITL] User input timed out: %s",
                request.request_id,
            )

            yield HITLEvent(
                event_type="timeout",
                data_request=request,
                message=f"[等待超时] {question}",
            )

        finally:
            # 不管收到回答还是超时，都清理这次请求的临时数据。
            self._pending_data_requests.pop(request.request_id, None)
            self._response_queues.pop(request.request_id, None)

    def submit_data_response(
        self,
        request_id: str,
        answer: str,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        """提交用户的补充信息；返回是否成功放入等待队列。"""

        queue = self._response_queues.get(request_id)

        # 除了确认队列存在，还要确认它确实是数据请求。
        if (
            queue is None
            or request_id not in self._pending_data_requests
        ):
            logger.warning(
                "[HITL] No pending data request: %s",
                request_id,
            )
            return False

        response = DataResponse(
            request_id=request_id,
            answer=answer,
            metadata=metadata or {},
        )

        queue.put_nowait(response)
        return True
    async def approval_interrupt(
        self,
        action: str,
        detail: dict[str, Any],
        severity: str = "MEDIUM",
        current_state: dict[str, Any] | None = None,
        timeout: int | None = None,
    ) -> AsyncIterator[HITLEvent]:
        """执行重要操作前请求用户审批。"""

        timeout = timeout or self.config.approval_timeout

        # 低风险的安全工具可以自动批准。
        # 高风险操作即使属于安全工具，也会进入人工审批流程。
        if (
            severity not in self.config.require_approval_for_severity
            and self.config.auto_approve_safe_ops
            and action in self.config.safe_tools
        ):
            request = ApprovalRequest(
                request_id=f"auto-{uuid.uuid4().hex[:8]}",
                request_type=InterruptType.APPROVAL,
                action=action,
                detail=detail,
                severity=severity,
            )

            yield HITLEvent(
                event_type="approved",
                request=request,
                message=f"[自动批准] {action} 属于安全操作",
            )
            return

        request = ApprovalRequest(
            request_id=f"approval-{uuid.uuid4().hex[:12]}",
            request_type=InterruptType.APPROVAL,
            action=action,
            detail=detail,
            severity=severity,
            timeout=timeout,
            current_state=current_state or {},
        )

        # 记录待审批请求，并创建专属队列来接收审批决定。
        self._pending_approvals[request.request_id] = request
        queue: asyncio.Queue = asyncio.Queue()
        self._response_queues[request.request_id] = queue

        logger.info(
            "[HITL] Approval requested: %s [%s]",
            action,
            severity,
        )

        # 把审批请求交给调用者，调用者需要将它展示给用户。
        yield HITLEvent(
            event_type="interrupt",
            request=request,
            message=f"[审批请求] {action}，风险等级：{severity}",
        )

        try:
            # 等待用户通过 submit_approval 提交决定。
            response: ApprovalResponse = await asyncio.wait_for(
                queue.get(),
                timeout=timeout,
            )

            if self.config.log_approvals:
                self._log_approval(request, response)

            # 决定值会成为事件类型：
            # "approved"、"rejected" 或 "modified"。
            yield HITLEvent(
                event_type=response.decision.value,
                request=request,
                response=response,
                message=response.comment,
            )

        except asyncio.TimeoutError:
            # 审批超时按拒绝处理，避免未经批准就继续执行。
            timeout_response = ApprovalResponse(
                request_id=request.request_id,
                decision=ApprovalDecision.REJECTED,
                comment="审批超时，自动拒绝",
            )

            if self.config.log_approvals:
                self._log_approval(request, timeout_response)

            yield HITLEvent(
                event_type="timeout",
                request=request,
                response=timeout_response,
                message="审批超时，操作未获批准",
            )

        finally:
            # 无论批准、拒绝还是超时，都清理本次等待数据。
            self._pending_approvals.pop(request.request_id, None)
            self._response_queues.pop(request.request_id, None)

    def submit_approval(
        self,
        request_id: str,
        decision: str,
        comment: str = "",
        modifications: dict[str, Any] | None = None,
    ) -> bool:
        """提交审批决定；返回是否成功放入等待队列。"""

        queue = self._response_queues.get(request_id)

        # 防止把审批响应放进数据请求的队列。
        is_pending = (
                request_id in self._pending_approvals
                or request_id in self._pending_confirmations
        )
        if queue is None or not is_pending:
            logger.warning(
                "[HITL] No pending approval: %s",
                request_id,
            )
            return False

        try:
            approval_decision = ApprovalDecision(decision)
        except ValueError:
            # 无法识别的决定按拒绝处理，避免意外放行操作。
            approval_decision = ApprovalDecision.REJECTED

        response = ApprovalResponse(
            request_id=request_id,
            decision=approval_decision,
            comment=comment,
            modifications=modifications or {},
        )

        queue.put_nowait(response)
        return True

    async def confirm(
        self,
        question: str,
        timeout: int = 120,
    ) -> AsyncIterator[HITLEvent]:
        """向用户提出是/否确认，并等待回答。"""

        request = ApprovalRequest(
            request_id=f"confirm-{uuid.uuid4().hex[:12]}",
            request_type=InterruptType.CONFIRMATION,
            action="confirm",
            detail={"question": question},
            severity="MEDIUM",
            timeout=timeout,
        )

        self._pending_confirmations[request.request_id] = request

        queue: asyncio.Queue = asyncio.Queue()
        self._response_queues[request.request_id] = queue

        yield HITLEvent(
            event_type="interrupt",
            request=request,
            message=f"[确认] {question}",
        )

        try:
            response: ApprovalResponse = await asyncio.wait_for(
                queue.get(),
                timeout=timeout,
            )

            yield HITLEvent(
                event_type=response.decision.value,
                request=request,
                response=response,
                message=response.comment,
            )

        except asyncio.TimeoutError:
            timeout_response = ApprovalResponse(
                request_id=request.request_id,
                decision=ApprovalDecision.REJECTED,
                comment="确认超时，按拒绝处理",
            )

            yield HITLEvent(
                event_type="timeout",
                request=request,
                response=timeout_response,
                message="确认超时，按拒绝处理",
            )

        finally:
            self._pending_confirmations.pop(request.request_id, None)
            self._response_queues.pop(request.request_id, None)

    def answer_confirm(
        self,
        request_id: str,
        approved: bool,
        comment: str = "",
    ) -> bool:
        """提交确认结果。"""

        decision = "approved" if approved else "rejected"

        return self.submit_approval(
            request_id=request_id,
            decision=decision,
            comment=comment,
        )

    def create_langgraph_interrupt_data(
        self,
        request: ApprovalRequest,
    ) -> dict[str, Any]:
        """把审批请求转换成可以传给 LangGraph 的普通字典。"""

        return {
            "hitl_request_id": request.request_id,
            "hitl_type": request.request_type.value,
            "hitl_action": request.action,
            "hitl_detail": request.detail,
            "hitl_severity": request.severity,
        }

    def parse_langgraph_resume_data(
        self,
        resume_data: dict[str, Any],
    ) -> ApprovalResponse:
        """把 LangGraph 恢复时收到的字典还原成审批响应。"""

        decision_text = resume_data.get("decision", "rejected")

        try:
            decision = ApprovalDecision(decision_text)
        except ValueError:
            # 恢复数据里的决定值无效时，按拒绝处理。
            decision = ApprovalDecision.REJECTED

        return ApprovalResponse(
            request_id=resume_data.get("request_id", ""),
            decision=decision,
            comment=resume_data.get("comment", ""),
            modifications=resume_data.get("modifications", {}),
        )

    def get_pending_approvals(self) -> list[ApprovalRequest]:
        """返回当前仍在等待用户决定的审批请求。"""

        return list(self._pending_approvals.values())

    def get_pending_data_requests(self) -> list[DataRequest]:
        """返回所有正在等待用户补充信息的请求。"""

        return list(self._pending_data_requests.values())

    def get_pending_confirmations(self) -> list[ApprovalRequest]:
        """返回所有正在等待是/否确认的请求。"""

        return list(self._pending_confirmations.values())

    def get_approval_log(
        self,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """返回最近的审批记录。"""

        if limit <= 0:
            return []

        return [
            dict(entry)
            for entry in self._approval_log[-limit:]
        ]

    def get_hitl_summary(self) -> dict[str, Any]:
        """返回 HITL 管理器的计数和关键配置。"""

        return {
            "pending_approvals": len(self._pending_approvals),
            "pending_data_requests": len(self._pending_data_requests),
            "pending_confirmations": len(self._pending_confirmations),
            "total_approvals_logged": len(self._approval_log),
            "config": {
                "interrupt_before": list(
                    self.config.interrupt_before
                ),
                "interrupt_after": list(
                    self.config.interrupt_after
                ),
                "interrupt_on_tools": list(
                    self.config.interrupt_on_tools
                ),
                "auto_approve_safe_ops": (
                    self.config.auto_approve_safe_ops
                ),
            },
        }
    def _log_approval(
        self,
        request: ApprovalRequest,
        response: ApprovalResponse,
    ) -> None:
        """把一次审批结果追加到内存中的历史列表。"""

        entry = {
            "request_id": request.request_id,
            "action": request.action,
            "severity": request.severity,
            "decision": response.decision.value,
            "comment": response.comment,
            "request_time": request.timestamp,
            "response_time": response.timestamp,
        }

        self._approval_log.append(entry)


def create_request_missing_info_tool(
    hitl_manager: HITLManager,
    publish_event: HITLEventCallback,
):
    """创建一个供 Agent 请求用户补充信息的异步函数。"""

    async def request_missing_info(
        question: str,
        expected_format: str = "free_text",
    ) -> str:
        """向用户询问 Agent 分析所缺少的信息。"""

        answer = "未收到回答。"

        async for event in hitl_manager.data_interrupt(
            tool_name="request_missing_info",
            question=question,
            expected_format=expected_format,
        ):
            # 把 interrupt、resume 或 timeout 事件交给外部处理。
            await publish_event(event)

            if (
                event.event_type == "resume"
                and event.data_response is not None
            ):
                answer = event.data_response.answer

            elif event.event_type == "timeout":
                answer = "等待用户回答超时。"

        return answer

    return request_missing_info


def create_request_approval_tool(
    hitl_manager: HITLManager,
    publish_event: HITLEventCallback,
):
    """创建一个供 Agent 请求操作审批的异步函数。"""

    async def request_approval(
        action: str,
        detail_json: str,
        severity: str = "MEDIUM",
    ) -> str:
        """在执行重要操作前请求用户批准或拒绝。"""

        detail = json.loads(detail_json)

        outcome: dict[str, Any] = {
            "decision": "timeout",
            "comment": "没有收到审批结果。",
            "modifications": {},
        }

        async for event in hitl_manager.approval_interrupt(
            action=action,
            detail=detail,
            severity=severity,
        ):
            # 把审批请求交给外部处理；interrupt 事件通常要显示在界面上。
            await publish_event(event)

            if event.event_type in {
                "approved",
                "rejected",
                "modified",
            }:
                response = event.response

                outcome = {
                    "decision": event.event_type,
                    "comment": response.comment if response else "",
                    "modifications": (
                        response.modifications if response else {}
                    ),
                }

            elif event.event_type == "timeout":
                outcome = {
                    "decision": "timeout",
                    "comment": event.message,
                    "modifications": {},
                }

        return json.dumps(outcome, ensure_ascii=False)

    return request_approval
#全局共享实例
def create_hitl_manager(
    interrupt_before: list[str] | None = None,
    interrupt_on_tools: list[str] | None = None,
    approval_timeout: int = 300,
) -> HITLManager:
    """按给定策略创建 HITL 管理器。"""

    config = HITLConfig(
        interrupt_before=(
            interrupt_before
            if interrupt_before is not None
            else ["fix"]
        ),
        interrupt_on_tools=(
            interrupt_on_tools
            if interrupt_on_tools is not None
            else ["write_file", "git_commit", "apply_patch"]
        ),
        approval_timeout=approval_timeout,
    )

    return HITLManager(config=config)


# 全局共享实例
hitl_manager = create_hitl_manager(
    interrupt_before=["fix"],
)