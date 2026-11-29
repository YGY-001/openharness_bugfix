import { useEffect, useState } from "react"
import { getStats, getTasks, submitBug } from "../api"
import CodeForm from "../components/CodeForm"
import TaskDetail from "./TaskDetail"
import SessionPanel from "../components/SessionPanel"
import TaskHistory from "../components/TaskHistory"
import StatsCards from "../components/StatsCards"

const statusLabels = {
  pending: "待处理",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
  no_bugs_found: "未发现问题",
}

export default function Dashboard({ username, onLogout }) {
  const [stats, setStats] = useState(null)
  const [tasks, setTasks] = useState([])
  const [taskStatus, setTaskStatus] = useState("")
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [refreshKey, setRefreshKey] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [submitMessage, setSubmitMessage] = useState("")
  const [submitError, setSubmitError] = useState("")
  const [selectedTaskId, setSelectedTaskId] = useState(null)


  async function handleSubmitBug(bug) {
    setSubmitting(true)
    setSubmitError("")
    setSubmitMessage("")

    try {
      const result = await submitBug(bug)
      setSubmitMessage(
        `任务已提交：${result.task_id}`,
      )
      setRefreshKey((value) => value + 1)
      return true
    } catch (err) {
      setSubmitError(err.message)
      return false
    } finally {
      setSubmitting(false)
    }
}
  useEffect(() => {
  let active = true

  setLoading(true)
  setError("")

      async function loadDashboard() {
        try {
          const [statsData, taskData] = await Promise.all([
            getStats(),
            getTasks(taskStatus || null, 20),
          ])

          if (!active) return

          setStats(statsData.tasks)
          setTasks(taskData.tasks)
        } catch (err) {
          if (active) {
            setError(err.message)
          }
        } finally {
          if (active) {
            setLoading(false)
          }
        }
      }

      loadDashboard()

      return () => {
        active = false
      }
    }, [refreshKey, taskStatus])


  if (selectedTaskId) {
      return (
        <TaskDetail
          taskId={selectedTaskId}
          username={username}
          onBack={() => setSelectedTaskId(null)}
          onLogout={onLogout}
        />
      )
    }
  return (
    <main className="dashboard-shell">
      <header className="app-header">
        <div>
          <h1>Bugfix Agent</h1>
          <p>Multi-Agent 智能代码修复系统</p>
        </div>

        <div className="user-menu">
          <span>{username}</span>
          <button onClick={onLogout}>退出登录</button>
        </div>
      </header>

      <StatsCards stats={stats} loading={loading} />

      <section className="task-panel">
        <h2>提交 Bug</h2>

        <CodeForm
          onSubmitBug={handleSubmitBug}
          submitting={submitting}
        />

        {submitMessage && (
          <p className="form-message success">{submitMessage}</p>
        )}

        {submitError && (
          <p className="form-message error">{submitError}</p>
        )}
      </section>

      <TaskHistory
          tasks={tasks}
          loading={loading}
          error={error}
          selectedStatus={taskStatus}
          onStatusChange={setTaskStatus}
          onOpenTask={setSelectedTaskId}
      />
      <SessionPanel
          refreshKey={refreshKey}
          onOpenTask={setSelectedTaskId}
      />
    </main>
  )
}