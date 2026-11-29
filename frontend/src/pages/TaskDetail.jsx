import { useEffect, useState } from "react"
import { getTask } from "../api"
import PipelineProgress from "../components/PipelineProgress"

const statusLabels = {
  pending: "待处理",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
  no_bugs_found: "未发现问题",
}

const resultSections = [
  ["代码审查结果", "review_result"],
  ["Bug 分析结果", "analysis_result"],
  ["修复结果", "fix_result"],
  ["验证结果", "validation_result"],
]

function formatResult(value) {
  if (value == null) return "暂无结果"
  if (typeof value === "string") return value
  return JSON.stringify(value, null, 2)
}

export default function TaskDetail({
  taskId,
  username,
  onBack,
  onLogout,
}) {
  const [task, setTask] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [pollError, setPollError] = useState("")

  useEffect(() => {
    let active = true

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
        <button  className="back-button" onClick={onBack}>返回任务列表</button>
        <p className="dashboard-error">{error}</p>
      </main>
    )
  }

  if (!task) return null

  return (
    <main className="dashboard-shell">
      <header className="app-header">
        <div>
          <button className="back-button" onClick={onBack}>← 返回任务列表</button>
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
          <h2>执行计划</h2>
          <PipelineProgress task={task} />
        </section>

      {resultSections.map(([title, field]) => (
        <section className="task-panel" key={field}>
          <h2>{title}</h2>
          <pre className="result-block">
            {formatResult(task[field])}
          </pre>
        </section>
      ))}

      {task.patch && (
        <section className="task-panel">
          <h2>补丁</h2>
          <pre className="result-block">{task.patch}</pre>
        </section>
      )}

      {task.fixed_code && (
        <section className="task-panel">
          <h2>修复后的代码</h2>
          <pre className="result-block">{task.fixed_code}</pre>
        </section>
      )}
    </main>
  )
}