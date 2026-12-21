import { useEffect, useState } from "react"
import { getHealth, getStats, getTasks, submitBug } from "../api"
import CodeForm from "../components/CodeForm"
import SessionPanel from "../components/SessionPanel"
import TaskHistory from "../components/TaskHistory"
import StatsCards from "../components/StatsCards"
import { useNavigate } from "react-router-dom"
import TrajectoryStatsPanel from "../components/TrajectoryStatsPanel"
import RuntimeStats from "../components/RuntimeStats"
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
  const [submitError, setSubmitError] = useState("")
  const [healthStatus, setHealthStatus] = useState("checking")
  const [mode, setMode] = useState("analyze")

  useEffect(() => {
      let active = true

      async function checkHealth() {
        try {
          const data = await getHealth()

          if (active) {
              const states = {
                ok: "online",
                healthy: "online",
                degraded: "degraded",
              }

              setHealthStatus(states[data.status] ?? "unknown")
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

    try {
      // 1. 向后端提交任务
      const result = await submitBug(bug)

      // 2. 自动进入任务详情页
      openTask(result.task_id)

      return true
    } catch (err) {
      // 3. 提交失败时留在当前页面
      setSubmitError(err.message)

      return false
    } finally {
      // 4. 恢复提交状态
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

          setStats(statsData)
          setTasks(taskData.tasks)
        } catch (err) {
          if (active) {
              setStats(null)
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
          stats={stats?.tasks}
          loading={loading}
          healthStatus={healthStatus}
        />
        <RuntimeStats
          stats={stats}
          loading={loading}
          onRefresh={() => setRefreshKey(value => value + 1)}
        />
      <section className="task-panel">
        <h2>提交 Bug</h2>

        <CodeForm
          onSubmitBug={handleSubmitBug}
          submitting={submitting}
          mode={mode}
          onModeChange={setMode}
        />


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