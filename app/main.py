import asyncio
import logging
from datetime import datetime
from uuid import uuid4
from fastapi import FastAPI, HTTPException, BackgroundTasks,Query,Depends
from app.schemas import (
    BugSubmitRequest, BugSubmitAccepted , ResumeRequest, BugTaskListResponse,
    UserRegisterRequest, UserRegisterResponse, UserLoginRequest, UserLoginResponse, SessionListResponse,
    TaskStatsResponse,BugTaskDetailResponse,HITLDataRequest,HITLApproveRequest,
    TrajectoryResponse,TrajectorySummary,HealthResponse,
)
from contextlib import asynccontextmanager
from app.delegation.agent_registry import get_agent_registry
from app.skill_router import (
    discover_skills,
    load_routed_skills,
)
from app.auth_security import hash_password, verify_password, create_access_token
from app.task_store import TaskStore
from app.task_runner import (
    run_bugfix_task,
    task_persistence,
    reserve_task,
    trajectory_store,

)
from app.user_store import UserStore
from app.auth_dependencies import get_current_user
from app.human_in_the_loop import hitl_manager
from app.memory_writer import memory_writer
from app.skill_persistence import SkillPersistence
from redis.exceptions import RedisError
from app.skill_dream_trigger import maybe_run_dream
from time import monotonic
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

@asynccontextmanager
async def lifespan(app: FastAPI):

    # 1. 获取 Agent 注册表。
    registry = get_agent_registry()

    # 2. 扫描本地固定技能和公共技能。
    local = await discover_skills(registry)

    # 3. 获取 Redis 客户端。
    client = await task_persistence.get_redis_client()

    persistence = SkillPersistence(client)

    # 4. 增量同步技能。
    report = await persistence.sync_all(local)

    # 5. 从 Redis 恢复技能元数据。
    restored = await persistence.restore_from_store(
        local,
    )

    # 6. 合并本地目录与恢复结果。
    registry.public_skills = {
        **local,
        **restored,
    }

    # 暂时保留，方便观察恢复结果。
    print("Skill sync:", report)

    print(
        "Restored:", len(restored),
        "Local fallback:", len(local) - len(restored),
    )

    # 7. 技能路由预热。
    await load_routed_skills(registry)

    # 8. 启动后台记忆写入协程。
    memory_writer.start()

    try:
        yield

    finally:
        await memory_writer.stop()

app = FastAPI(
    title="Bugfix Agent",
    lifespan=lifespan,
)
# 获取项目根目录
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 获取前端构建目录
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

# 获取静态资源目录
ASSETS_DIR = FRONTEND_DIST / "assets"
if ASSETS_DIR.is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=ASSETS_DIR),
        name="assets",
    )

started_at = monotonic()

task_store = TaskStore()
user_store = UserStore()
async def _read_plan_stats():
    """读取计划统计，读取失败时允许接口降级返回。"""

    try:
        return await task_persistence.get_stats()

    except (
        RedisError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        logging.exception("Plan statistics unavailable")
        return None

@app.get("/api/health", response_model=HealthResponse)
async def health():
    storage = await asyncio.to_thread(
        task_store.redis_status
    )

    stats = await _read_plan_stats()

    count = get_agent_registry().count

    components = {
        "agent_registry": (
            f"active ({count} agents)"
            if count
            else "empty"
        ),

        "hitl_manager": (
            "active"
            if hitl_manager is not None
            else "unavailable"
        ),

        "task_persistence": (
            stats["storage_backend"]
            if stats
            else "unavailable"
        ),
    }
    healthy = (
            count > 0
            and hitl_manager is not None
            and storage == "connected"
            and stats is not None
            and stats["storage_backend"] == "redis"
    )

    return HealthResponse(
        status="healthy" if healthy else "degraded",
        version=app.version,
        uptime_seconds=monotonic() - started_at,
        redis=storage,
        stats=stats,
        components=components,
    )
@app.post(
    "/api/register",
    response_model=UserRegisterResponse,
    status_code=201,
)
def register(user: UserRegisterRequest):
    password_hash = hash_password(user.password)

    created = user_store.create_user(
        username=user.username,
        password_hash=password_hash,
        email=user.email,
    )

    if not created:
        raise HTTPException(
            status_code=409,
            detail="Username already exists",
        )

    return {
        "status": "registered",
        "username": user.username,
    }
@app.post("/api/login", response_model=UserLoginResponse)
def login(user: UserLoginRequest):
    stored_user = user_store.get_user(user.username)

    if (
        stored_user is None
        or not verify_password(
            user.password,
            stored_user["password_hash"],
        )
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password",
        )

    token = create_access_token(user.username)

    return {
        "status": "success",
        "username": user.username,
        "token": token,
    }

@app.get("/api/bug/tasks", response_model=BugTaskListResponse)
async def list_bug_tasks(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    username: str = Depends(get_current_user),
):
    return task_store.list_tasks(
        username=username,
        status=status,
        limit=limit,
    )

@app.post("/api/bug/submit", response_model=BugSubmitAccepted)
async def submit_bug(
        bug: BugSubmitRequest,background_tasks:BackgroundTasks,username:str = Depends(get_current_user)):
    now = datetime.now()
    task_id = f"task_{now:%Y%m%d%H%M%S}_{uuid4().hex[:6]}"
    session_id = f"session-{task_id}"

    task = {
        "username":username,
        "task_id": task_id,
        "session_id": session_id,
        "status": "pending",
        "progress": 0.0,
        "completed_steps": [],
        "failed_steps": [],
        "created_at": now.isoformat(),
        "approval_required": False,
        "code": bug.code,
        "language": bug.language,
        "description": bug.description or "",
        "file_path": bug.file_path or "",
        "severity": bug.severity,
        "test_case": bug.test_case,
        "mode":bug.mode
    }
    task_store.save(task_id, task)

    # fastapi的后台函数，把 run_bugfix_task 和它需要的两个参数登记起来，之后再调用
    background_tasks.add_task(
        run_bugfix_task,
        task_store,
        task_id,
    )
    return BugSubmitAccepted(
        status="submitted",
        task_id=task_id,
        session_id=session_id,
        message=f"Task submitted. Poll GET /api/bug/task/{task_id} for results.",
    )

@app.get("/api/bug/task/{task_id}", response_model=BugTaskDetailResponse)
async def get_bug_task(task_id: str,username: str = Depends(get_current_user), ):
    task = task_store.get(task_id)
    if task is None or task.get("username") != username:
        raise HTTPException(status_code=404, detail="Task not found")
    return task

@app.post("/api/hitl/approve")
async def submit_hitl_approval(
    request: HITLApproveRequest,
    username: str = Depends(get_current_user),
):
    task = task_store.get(request.task_id)

    # 确认任务存在且属于当前登录用户。
    if task is None or task.get("username") != username:
        raise HTTPException(
            status_code=404,
            detail="Task not found",
        )

    # 确认这个审批 ID 确实是该任务当前等待的审批。
    if (
        not task.get("approval_required")
        or task.get("approval_id") != request.approval_id
    ):
        raise HTTPException(
            status_code=404,
            detail="Approval request not found",
        )
    # 校验修改后批准的内容。
    if request.decision == "modified":

        changes = request.modifications

        text = changes.get("description")

        if (
            set(changes) != {"description"}
            or not isinstance(text, str)
            or not 1 <= len(text.strip()) <= 10000
        ):
            raise HTTPException(
                status_code=422,
                detail="请只提交问题描述，长度为 1 到 10000 个字符。",
            )

        text = text.strip()

        # 描述没有实际变化。
        if text == (task.get("description") or "").strip():
            raise HTTPException(
                status_code=422,
                detail="描述未变化，请直接批准。",
            )

        changes["description"] = text

    elif request.modifications:

        raise HTTPException(
            status_code=422,
            detail="只有修改后批准才能携带修改内容。",
        )
    accepted = hitl_manager.submit_approval(
        request_id=request.approval_id,
        decision=request.decision,
        comment=request.comment,
        modifications=request.modifications,
    )

    if not accepted:
        raise HTTPException(
            status_code=409,
            detail="Approval request is no longer pending",
        )

    task_store.update(
        request.task_id,
        {
            "approval_required": False,
            "approval_id": None,
        },
    )

    return {
        "status": "accepted",
        "decision": request.decision,
        "task_id": request.task_id,
    }
@app.post("/api/hitl/data")
async def submit_hitl_data(
    request: HITLDataRequest,
    username: str = Depends(get_current_user),
):
    task = task_store.get(request.task_id)

    # 确认任务存在且属于当前登录用户。
    if task is None or task.get("username") != username:
        raise HTTPException(
            status_code=404,
            detail="Task not found",
        )

    # 确认这个请求 ID 是该任务当前等待的数据请求。
    if task.get("data_request_id") != request.request_id:
        raise HTTPException(
            status_code=404,
            detail="Data request not found",
        )

    accepted = hitl_manager.submit_data_response(
        request_id=request.request_id,
        answer=request.answer,
        metadata=request.metadata,
    )

    if not accepted:
        raise HTTPException(
            status_code=409,
            detail="Data request is no longer pending",
        )

    task_store.update(
        request.task_id,
        {
            "data_request_id": None,
            "data_question": None,
        },
    )

    return {
        "status": "accepted",
        "task_id": request.task_id,
    }

@app.get("/api/hitl/pending")
async def list_pending_hitl(
    username: str = Depends(get_current_user),
):
    task_result = task_store.list_tasks(
        username=username,
        limit=100,
    )

    pending = []

    for task in task_result.get("tasks", []):
        task_id = task.get("task_id")

        if task.get("approval_required") and task.get("approval_id"):
            pending.append({
                "request_id": task["approval_id"],
                "task_id": task_id,
                "type": "approval",
                "severity": task.get("severity", "MEDIUM"),
                "description": task.get("description", ""),
            })

        if task.get("data_request_id"):
            pending.append({
                "request_id": task["data_request_id"],
                "task_id": task_id,
                "type": "data_request",
                "question": task.get("data_question", ""),
                "description": task.get("description", ""),
            })

    return {
        "pending": pending,
        "count": len(pending),
    }

@app.post("/api/session/resume")
async def resume_session(request: ResumeRequest,background_tasks:BackgroundTasks,
                         username:str = Depends(get_current_user),):
    snapshot = await task_persistence.load_agent_state(request.session_id)

    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail="Session snapshot not found",
        )

    state = snapshot.get("state") or {}

    is_dynamic_checkpoint = (
            state.get("workflow") == "dynamic_delegation"
    )

    if is_dynamic_checkpoint:
        agent_plan = state.get("agent_plan")
        current_step = state.get("current_step", -1)

        checkpoint_is_valid = (
                isinstance(agent_plan, list)
                and isinstance(state.get("plan_id"), str)
                and bool(state.get("plan_id"))
                and isinstance(current_step, int)
                and 0 <= current_step <= len(agent_plan)
        )
    else:
        # 兼容原来 Plan-Execute / LangGraph 使用的检查点。
        checkpoint_is_valid = bool(state.get("last_node"))

    if not checkpoint_is_valid:
        raise HTTPException(
            status_code=409,
            detail="Snapshot does not contain a valid resume checkpoint",
        )
    prefix = "session-"
    if not request.session_id.startswith(prefix):
        raise HTTPException(
            status_code=400,
            detail="Invalid session_id",
        )

    task_id = request.session_id.removeprefix(prefix)
    task = task_store.get(task_id)

    if task is not None and task.get("username") != username:
        raise HTTPException(
            status_code=404,
            detail="Session snapshot not found",
        )

    if task is None and state.get("username") != username:
        raise HTTPException(
            status_code=404,
            detail="Session snapshot not found",
        )

    if state.get("username") not in (None, username):
        raise HTTPException(
            status_code=404,
            detail="Session snapshot not found",
        )

    # 旧快照可能没有 username；确认任务所有者后补入，供后续保存。
    state["username"] = username

    if state.get("done"):
        return {
            "status": "already_completed",
            "resumable": False,
            "session_id": request.session_id,
        }

    if task is None:
        code = state.get("code")
        if not isinstance(code, str):
            raise HTTPException(
                status_code=404,
                detail="Original task data is unavailable",
            )

        task = {
            "task_id": task_id,
            "session_id": request.session_id,
            "username": username,
            "status": "pending",
            "progress": 0.0,
            "completed_steps": [],
            "failed_steps": [],
            "created_at": snapshot.get("saved_at"),
            "approval_required": False,
            "code": code,
            "language": state.get("language", "java"),
            "description": state.get("description") or "",
            "file_path": "",
            "severity": "MEDIUM",
            "test_case": state.get("test_case"),
            "mode": state.get("mode", "auto"),
        }
        task_store.save(task_id, task)

    if not reserve_task(task_id):
        raise HTTPException(
            status_code=409,
            detail="Task is already running",
        )

    background_tasks.add_task(
        run_bugfix_task,
        task_store,
        task_id,
        state,
        task_reserved=True,
    )

    return {
        "status": "resuming",
        "resumable": True,
        "task_id": task_id,
        "session_id": request.session_id,
        "checkpoint_id": snapshot.get("checkpoint_id"),
        "current_step": state.get("current_step", 0),
        "total_steps": (
            len(state.get("agent_plan", []))
            if is_dynamic_checkpoint
            else len(state.get("plan", []))
        ),
    }

@app.get("/api/session/list", response_model=SessionListResponse)
async def list_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    username: str = Depends(get_current_user),
):
    task_page = task_store.list_tasks(
        username=username,
        limit=limit,
    )

    sessions = []

    for task in task_page["tasks"]:
        session_id = task.get("session_id")
        if not session_id:
            continue

        snapshot = await task_persistence.load_agent_state(session_id)
        state = snapshot.get("state", {}) if snapshot else {}

        state_username = state.get("username")
        owner_matches = state_username in (None, username)

        has_dynamic_checkpoint = (
                state.get("workflow") == "dynamic_delegation"
                and isinstance(state.get("agent_plan"), list)
                and bool(state.get("plan_id"))
                and isinstance(state.get("current_step"), int)
                and 0 <= state.get("current_step", -1) <= len(
            state.get("agent_plan", [])
        )
        )

        has_resume_checkpoint = (
                bool(state.get("last_node"))
                or has_dynamic_checkpoint
        )

        resumable = (
                snapshot is not None
                and has_resume_checkpoint
                and state.get("done") is not True
                and owner_matches
        )

        sessions.append(
            {
                "session_id": session_id,
                "task_id": task["task_id"],
                "status": task.get("status", "unknown"),
                "progress": task.get("progress", 0.0),
                "current_step": task.get("current_step"),
                "total_steps": task.get("total_steps"),
                "created_at": task.get("created_at"),
                "resumable": resumable,
            }
        )

    return {
        "sessions": sessions,
        "total": task_page["total"],
    }

@app.get("/api/stats", response_model=TaskStatsResponse)
async def get_task_stats(
    username: str = Depends(get_current_user),
):
    # 1. 当前用户的任务统计
    tasks = await asyncio.to_thread(
        task_store.get_task_stats,
        username,
    )

    # 2. 获取已注册的 Agent 类型
    types = sorted(
        get_agent_registry().agent_types
    )

    # 3. 获取计划持久化统计
    persistence = await _read_plan_stats()

    # 4. 获取人工审批统计
    summary = hitl_manager.get_hitl_summary()

    # 5. 组装返回结果
    return {
        "tasks": tasks,

        "persistence": persistence,

        "agents": {
            "registered": len(types),
            "types": types,
        },

        "hitl": {
            "approval_log_count": summary[
                "total_approvals_logged"
            ],
            "pending_approvals": summary[
                "pending_approvals"
            ],
        },
    }

@app.get(
    "/api/bug/task/{task_id}/trajectory",
    response_model=TrajectoryResponse,
)
def get_task_trajectory(
    task_id: str,
    username: str = Depends(get_current_user),
):
    """查询当前用户指定任务的执行轨迹。"""

    record = trajectory_store.get_trajectory(
        username,
        task_id,
    )

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Trajectory not found",
        )

    return record

@app.get(
    "/api/stats/trajectories",
    response_model=TrajectorySummary,
)
def get_trajectory_stats(
    username: str = Depends(get_current_user),
):
    """获取当前用户的历史执行统计。"""

    return trajectory_store.get_stats(username)

@app.post("/api/skills/dream")
async def trigger_dream(
    force: bool = Query(default=False),
    username: str = Depends(get_current_user),
):
    """手动触发当前用户的 Skill 离线整理。"""

    try:
        # 1. 获取 Redis 客户端。
        client = await task_persistence.get_redis_client()

        if client is None:
            raise HTTPException(
                status_code=503,
                detail="Redis unavailable",
            )

        # 2. 创建当前用户的个人技能存储对象。
        store = SkillPersistence(
            client,
            username=username,
        )

        # 3. 定义延迟加载技能目录的函数。
        async def load_catalog():

            registry = get_agent_registry()

            return await discover_skills(
                registry,
                username=username,
                public_catalog=registry.public_skills,
            )

        # 4. 尝试执行离线整理。
        report = await maybe_run_dream(
            store,
            load_catalog,
            force=force,
        )

        # 5. 今天已经执行过。
        if report is None:

            # 查询最近一次整理摘要。
            summary = await client.hget(
                f"{store.prefix}:dream:meta",
                "last_summary",
            )

            return {
                "status": "already_run_today",
                "hint": "pass force=true to re-run",
                "last_summary": summary,
            }

        # 6. 整理成功，返回完整报告。
        return {
            "status": "ok",
            **report,
        }

    except (RedisError, OSError) as exc:

        raise HTTPException(
            status_code=503,
            detail="Skill storage unavailable",
        ) from exc

@app.get("/", include_in_schema=False)
async def root():
    index = FRONTEND_DIST / "index.html"

    if index.is_file():
        return FileResponse(index)

    return {
        "name": app.title,
        "version": app.version,
        "docs": "/docs",
        "health": "/api/health",
    }
@app.get("/vite.svg", include_in_schema=False)
async def site_icon():
    icon = FRONTEND_DIST / "vite.svg"

    if icon.is_file():
        return FileResponse(icon)

    raise HTTPException(
        status_code=404,
        detail="Not found",
    )
@app.get("/task/{task_id}", include_in_schema=False)
async def task_page(task_id: str):
    index = FRONTEND_DIST / "index.html"

    if not index.is_file():
        raise HTTPException(
            status_code=404,
            detail="Not found",
        )

    return FileResponse(index)