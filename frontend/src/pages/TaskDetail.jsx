import { useEffect, useState } from "react"
import {
  getTask,
  submitHITLApproval,
  submitHITLData,
} from "../api"
import PipelineProgress from "../components/PipelineProgress"
import ResultsPanel from "../components/ResultsPanel"
import { useNavigate, useParams } from "react-router-dom"
import TrajectoryPanel from "../components/TrajectoryPanel"

const modeLabels = {
  auto: "自动规划",
  analyze: "Bug 分析",
  fix: "完整修复",
}

const statusLabels = {
  pending: "待处理",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
  no_bugs_found: "未发现问题",
}


export default function TaskDetail({ username, onLogout })
{
  const { taskId } = useParams()
  const navigate = useNavigate()
  const [task, setTask] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [pollError, setPollError] = useState("")
  const [hitlAnswer, setHitlAnswer] = useState("")
  const [approvalComment, setApprovalComment] = useState("")
  const [hitlSubmitting, setHitlSubmitting] = useState(false)
  const [hitlMessage, setHitlMessage] = useState("")
  const [hitlError, setHitlError] = useState("")
  const [descriptionDraft, setDescriptionDraft] = useState(null)

  useEffect(() => {
    setDescriptionDraft(null)
    setApprovalComment("")
  }, [task?.approval_id])

  const originalDescription = task?.description ?? ""

  const approvalDescription =
    descriptionDraft ?? originalDescription

  const descriptionChanged =
    approvalDescription.trim() !== originalDescription.trim()

  async function handleSubmitHITLData(event) {
      event.preventDefault()

      setHitlSubmitting(true)
      setHitlMessage("")
      setHitlError("")

      try {
        await submitHITLData(
          task.task_id,
          task.data_request_id,
          hitlAnswer,
        )

        setHitlAnswer("")
        setHitlMessage("回答已提交。")
        setTask(await getTask(taskId))
      } catch (err) {
        setHitlError(err.message)
      } finally {
        setHitlSubmitting(false)
      }
  }

async function handleSubmitApproval(decision) {

  const modified = decision === "modified"

  const text = approvalDescription.trim()

  // 校验修改后的问题描述。
  if (modified && (!text || text.length > 10000)) {
    setHitlError("问题描述需要 1 到 10000 个字符。")
    return
  }

  setHitlSubmitting(true)
  setHitlError("")
  setHitlMessage("")

  try {
    await submitHITLApproval(
      task.task_id,
      task.approval_id,
      decision,
      approvalComment,
      modified ? { description: text } : {},
    )

    setApprovalComment("")

    const messages = {
      approved: "已提交批准。",
      modified: "已提交新描述并批准。",
      rejected: "已提交拒绝。",
    }

    setHitlMessage(messages[decision])

    setTask(await getTask(taskId))

  } catch (err) {
    setHitlError(err.message)

  } finally {
    setHitlSubmitting(false)
  }
}
  useEffect(() => {
      let active = true

      setLoading(true)
      setError("")
      setPollError("")
      setTask(null)

      async function loadTask() {
        try {
          const data = await getTask(taskId)
          if (active) setTask(data)
        } catch (err) {
          if (active) setError(err.message)
        } finally {
          if (active) setLoading(false)
        }
      }

      loadTask()

      return () => {
        active = false
      }
    }, [taskId])
  useEffect(() => {
  if (
    !task ||
    (task.status !== "pending" && task.status !== "running")
  ) {
    return
  }

  let active = true
  let requestInFlight = false

  const timerId = window.setInterval(async () => {
        // 上一次请求还没结束时，跳过这次轮询，避免请求堆积
        if (requestInFlight) return

        requestInFlight = true

        try {
          const data = await getTask(taskId)

          // 如果用户已经离开页面，就不再更新页面状态
          if (!active) return

          setTask(data)
          setPollError("")
        } catch (err) {
          if (active) {
            setPollError(err.message)
          }
        } finally {
          requestInFlight = false
        }
      }, 2000)

      return () => {
        active = false
        window.clearInterval(timerId)
      }
    }, [taskId, task?.status])

  if (loading) {
    return <main className="dashboard-shell">正在加载任务详情...</main>
  }

  if (error) {
    return (
      <main className="dashboard-shell">
        <button  className="back-button" onClick={() => navigate("/")}>返回任务列表</button>
        <p className="dashboard-error">{error}</p>
      </main>
    )
  }

  if (!task) return null

  return (
    <main className="dashboard-shell">
      <header className="app-header">
        <div>
          <button className="back-button" onClick={() => navigate("/")}>← 返回任务列表</button>
          <h1>任务详情</h1>
          <p>{task.task_id}</p>
        </div>

        <div className="user-menu">
          <span>{username}</span>
          <button onClick={onLogout}>退出登录</button>
        </div>
      </header>
      <section className="task-panel">
        <h2>执行状态</h2>
        <p>
          状态：{statusLabels[task.status] || task.status}
        </p>
        <p>
          步骤：{task.current_step ?? 0} / {task.total_steps ?? 0}
        </p>
        <progress value={task.progress || 0} max="1" />
        <span>
          {" "}{Math.round((task.progress || 0) * 100)}%
        </span>
        {pollError && (
          <p className="dashboard-error">
            状态刷新失败：{pollError}，系统会继续尝试刷新。
          </p>
        )}
        {task.error && (
          <p className="dashboard-error">{task.error}</p>
        )}
      </section>
       {(task.data_request_id || task.approval_required) && (
  <section className="task-panel hitl-panel">
    <div className="hitl-heading">
      <span className="hitl-badge">等待你的处理</span>
      <h2>人工介入</h2>
    </div>

    {task.data_request_id && (
      <form className="hitl-form" onSubmit={handleSubmitHITLData}>
        <label className="hitl-label">
          Agent 的问题
          <span className="hitl-question">
            {task.data_question || "Agent 需要补充信息。"}
          </span>
        </label>

        <textarea
          className="hitl-input"
          value={hitlAnswer}
          onChange={(event) => setHitlAnswer(event.target.value)}
          placeholder="输入回答"
          required
        />

        <button
          className="hitl-button hitl-button-primary"
          type="submit"
          disabled={hitlSubmitting}
        >
          {hitlSubmitting ? "提交中..." : "提交回答"}
        </button>
      </form>
    )}

        {task.approval_required && task.approval_id && (
          <div className="hitl-form">
            <p className="hitl-question">
              Agent 正在等待你批准或拒绝操作。
            </p>
            <label className="hitl-label">
              问题描述（修改后将用于修复和验证）

              <textarea
                className="hitl-input"
                value={approvalDescription}
                onChange={(event) =>
                  setDescriptionDraft(event.target.value)
                }
                disabled={hitlSubmitting}
                maxLength={10000}
              />
            </label>
            <label className="hitl-label">
              审批备注
              <textarea
                className="hitl-input"
                value={approvalComment}
                onChange={(event) => setApprovalComment(event.target.value)}
                placeholder="可选：说明批准或拒绝的理由"
              />
            </label>

            <div className="hitl-actions">
              <button
                  className="hitl-button hitl-button-approve"
                  type="button"
                  disabled={hitlSubmitting}
                  onClick={() => handleSubmitApproval(
                    descriptionChanged ? "modified" : "approved"
                  )}
                >
                  {descriptionChanged ? "修改后批准" : "批准"}
            </button>

              <button
                className="hitl-button hitl-button-reject"
                type="button"
                disabled={hitlSubmitting}
                onClick={() => handleSubmitApproval("rejected")}
              >
                拒绝
              </button>
            </div>
          </div>
        )}

        {hitlMessage && <p className="hitl-message">{hitlMessage}</p>}
        {hitlError && <p className="dashboard-error">{hitlError}</p>}
      </section>
    )}
      <section className="task-panel">
          <h2>任务信息</h2>
          <p>任务 ID：{task.task_id}</p>
          <p>会话 ID：{task.session_id}</p>
          <p>编程语言：{task.language || "未知"}</p>
          <p>执行模式：{modeLabels[task.mode] || "自动规划"}</p>
          <p>
            创建时间：
            {task.created_at
              ? new Date(task.created_at).toLocaleString()
              : "未知"}
          </p>

          {task.description && (
            <p>问题描述：{task.description}</p>
          )}
         <p>严重程度：{task.severity || "未指定"}</p>
        <p>源文件：{task.file_path || "未提供"}</p>

        {task.completed_at && (
          <p>
            完成时间：
            {new Date(task.completed_at).toLocaleString()}
          </p>
        )}

        {task.test_case && (
          <div className="task-input-field">
            <strong>提交的测试用例</strong>
            <pre className="result-block">{task.test_case}</pre>
          </div>
        )}
        </section>

        {task.code && (
          <section className="task-panel">
            <h2>提交的原始代码</h2>
            <pre className="result-block source-code">{task.code}</pre>
          </section>
        )}
      <section className="task-panel">
          <h2>执行计划</h2>
          <PipelineProgress task={task} />
        </section>

        {["completed", "failed", "no_bugs_found"].includes(task.status) && (
          <TrajectoryPanel
            key={task.task_id}
            taskId={task.task_id}
          />
        )}

       <ResultsPanel task={task} />




    </main>
  )
}