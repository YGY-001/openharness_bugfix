import { useEffect, useState } from "react"
import { getTask } from "../api"
import PipelineProgress from "../components/PipelineProgress"
import ResultsPanel from "../components/ResultsPanel"
import { useNavigate, useParams } from "react-router-dom"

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
      <section className="task-panel">
          <h2>任务信息</h2>
          <p>任务 ID：{task.task_id}</p>
          <p>会话 ID：{task.session_id}</p>
          <p>编程语言：{task.language || "未知"}</p>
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

      <ResultsPanel task={task} />




    </main>
  )
}