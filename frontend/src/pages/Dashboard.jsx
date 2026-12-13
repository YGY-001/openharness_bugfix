import { useEffect, useState } from "react"
import { getHealth, getStats, getTasks, submitBug } from "../api"
import CodeForm from "../components/CodeForm"
import SessionPanel from "../components/SessionPanel"
import TaskHistory from "../components/TaskHistory"
import StatsCards from "../components/StatsCards"
import { useNavigate } from "react-router-dom"
import TrajectoryStatsPanel from "../components/TrajectoryStatsPanel"

export default function Dashboard({ username, onLogout }) {
    const navigate = useNavigate()

    function openTask(taskId) {
      navigate(`/task/${encodeURIComponent(taskId)}`)
    }

  const [stats, setStats] = useState(null)
  const [tasks, setTasks] = useState([])
  const [taskStatus, setTaskStatus] = useState("")
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [refreshKey, setRefreshKey] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [submitMessage, setSubmitMessage] = useState("")
  const [submitError, setSubmitError] = useState("")
  const [healthStatus, setHealthStatus] = useState("checking")
  const [mode, setMode] = useState("analyze")

  useEffect(() => {
      let active = true

      async function checkHealth() {
        try {
          const data = await getHealth()

          if (active) {
            setHealthStatus(data.status === "ok" ? "online" : "offline")
          }
        } catch {
          if (active) {
            setHealthStatus("offline")
          }
        }
      }

      checkHealth()

      return () => {
        active = false
      }
  }, [])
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

        <StatsCards
          stats={stats}
          loading={loading}
          healthStatus={healthStatus}
        />
      <section className="task-panel">
        <h2>提交 Bug</h2>

        <CodeForm
          onSubmitBug={handleSubmitBug}
          submitting={submitting}
          mode={mode}
          onModeChange={setMode}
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
          onOpenTask={openTask}
      />
      <TrajectoryStatsPanel />
      <SessionPanel
          refreshKey={refreshKey}
          onOpenTask={openTask}
      />
    </main>
  )
}