from pydantic import BaseModel,Field
from typing import Any, Literal


#会话恢复
class ResumeRequest(BaseModel):
    session_id: str

#审批请求
class HITLApproveRequest(BaseModel):
    approval_id: str = Field(min_length=1)
    decision: Literal["approved", "rejected", "modified"]
    comment: str = Field(default="", max_length=2000)
    modifications: dict[str, Any] = Field(default_factory=dict)
    task_id: str = Field(min_length=1)
#补充信息请求
class HITLDataRequest(BaseModel):
    request_id: str = Field(min_length=1)
    answer: str = Field(min_length=1, max_length=10000)
    metadata: dict[str, Any] = Field(default_factory=dict)
    task_id: str = Field(min_length=1)

# bug请求接受
class BugSubmitRequest(BaseModel):
    code: str
    language: str = "java"
    description: str | None = None
    file_path: str | None = None
    severity: str = "MEDIUM"
    test_case: str | None = None
    mode: Literal["analyze", "fix","auto"] = "auto"

# bug请求返回
class BugSubmitAccepted(BaseModel):
    status: str
    task_id: str
    session_id: str
    message: str

# bug回复
class BugTaskResponse(BaseModel):
    task_id: str
    session_id: str
    status: str
    language: str | None = None
    severity: str | None = None
    description: str | None = None
    progress: float = 0.0
    plan_title: str | None = None
    plan: list[str] = Field(default_factory=list)
    current_step: int | None = None
    total_steps: int | None = None
    completed_steps: list[str] = Field(default_factory=list)
    failed_steps: list[str] = Field(default_factory=list)
    review_result: dict[str, Any] | None = None
    analysis_result: dict[str, Any] | None = None
    fix_result: dict[str, Any] | None = None
    validation_result: dict[str, Any] | None = None
    discussion: dict[str, Any] | None = None
    patch: str | None = None
    fixed_code: str | None = None
    error: str | None = None
    created_at: str | None = None
    completed_at: str | None = None
    approval_required: bool = False
    approval_id: str | None = None
    data_request_id: str | None = None
    data_question: str | None = None
    mode: Literal["auto", "analyze", "fix"] = "auto"
    retry_count: int = 0
    max_retries: int = 0
    retrying: bool = False
#前端展示返回
class BugTaskDetailResponse(BugTaskResponse):
    code: str | None = None
    file_path: str | None = None
    test_case: str | None = None

# bug task列表返回
class BugTaskListResponse(BaseModel):
    tasks: list[BugTaskResponse] = Field(default_factory=list)
    total: int = 0

# 查询自己可恢复的会话
class SessionSummary(BaseModel):
    session_id: str
    task_id: str
    status: str
    progress: float = 0.0
    current_step: int | None = None
    total_steps: int | None = None
    created_at: str | None = None
    resumable: bool = False


class SessionListResponse(BaseModel):
    sessions: list[SessionSummary] = Field(default_factory=list)
    total: int = 0

# 注册
class UserRegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    email: str | None = None

class UserRegisterResponse(BaseModel):
    status: str
    username: str
#登录
class UserLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)

class UserLoginResponse(BaseModel):
    status: str
    username: str
    token: str

#统计用户任务
class TaskCounts(BaseModel):
    total: int = 0
    pending: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0
    no_bugs_found: int = 0

class AgentStats(BaseModel):
    registered: int = Field(ge=0)
    types: list[str]


class HITLStats(BaseModel):
    approval_log_count: int = Field(ge=0)
    pending_approvals: int = Field(ge=0)

class PlanStats(BaseModel):
    total_plans: int = Field(ge=0)
    pending_plans: int = Field(ge=0)
    completed_plans: int = Field(ge=0)
    storage_backend: Literal["redis", "file"]

class TaskStatsResponse(BaseModel):
    tasks: TaskCounts
    agents: AgentStats
    hitl: HITLStats
    persistence: PlanStats | None
#单次Agent执行记录
class TrajectoryAttempt(BaseModel):
    agent: str

    run_id: str

    phase: str

    success: bool

    plan_step: int | None = None

    task: str = ""

    report: str = ""

    step_count: int | None = None

    timestamp: str | None = None

    test_passed: bool | None = None

    duration: float

    actions: list[str]

    tool_calls: list[str] = Field(
        default_factory=list
    )

    compression: dict[str, int] = Field(
        default_factory=dict
    )

#单个任务的统计结果
class TrajectoryStats(BaseModel):
    attempt_count: int

    agent_counts: dict[str, int]

    retry_count: int

    tool_count: int

    tool_counts: dict[str, int]

    agent_seconds: float

#单个任务的完整轨迹
class TrajectoryResponse(BaseModel):
    task_id: str

    session_id: str

    status: str

    success: bool | None = None

    final_result: dict[str, str] = Field(
        default_factory=dict
    )

    saved_at: str

    stats: TrajectoryStats

    trajectory: list[TrajectoryAttempt]

#多个任务的汇总统计
class TrajectorySummary(TrajectoryStats):
    task_count: int

    status_counts: dict[str, int]

    avg_attempt_seconds: float



class HealthResponse(BaseModel):
    status: Literal["healthy", "degraded"]

    version: str

    uptime_seconds: float = Field(ge=0)

    redis: Literal[
        "connected",
        "memory_fallback",
        "unavailable",
    ]

    stats: PlanStats | None = None
    components: dict[str, str]
