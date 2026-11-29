import { useEffect, useState } from "react"
import { getSessions, resumeSession } from "../api"

const statusLabels = {
  pending: "待处理",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
  no_bugs_found: "未发现问题",
}

export default function SessionPanel({ onOpenTask, refreshKey }) {
  const [sessions, setSessions] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")
  const [resumingSessionId, setResumingSessionId] = useState(null)

  useEffect(() => {
    let active = true

    setLoading(true)
    setError("")

    async function loadSessions() {
      try {
        const data = await getSessions(20)
        if (active) setSessions(data.sessions)
      } catch (err) {
        if (active) setError(err.message)
      } finally {
        if (active) setLoading(false)
      }
    }

    loadSessions()

    return () => {
      active = false
    }
  }, [refreshKey])

  async function handleResume(session) {
    setResumingSessionId(session.session_id)
    setError("")
    setMessage("")

    try {
      const result = await resumeSession(session.session_id)

      if (result.resumable && result.task_id) {
        onOpenTask(result.task_id)
      } else {
        setMessage("这个会话已经完成，无法继续恢复。")
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setResumingSessionId(null)
    }
  }

  return (
    <section className="task-panel">
      <h2>会话恢复</h2>

      {loading && <p>正在加载会话...</p>}

      {!loading && error && (
        <p className="dashboard-error">{error}</p>
      )}

      {message && <p className="session-message">{message}</p>}

      {!loading && !error && sessions.length === 0 && (
        <p className="empty-state">还没有会话记录。</p>
      )}

      {!loading && !error && sessions.length > 0 && (
        <ul className="session-list">
          {sessions.map((session) => (
            <li className="session-row" key={session.session_id}>
              <div className="session-info">
                <strong>{session.task_id}</strong>

                <span>
                  状态：{statusLabels[session.status] || session.status}
                </span>

                <span>
                  步骤：{session.current_step ?? 0} / {session.total_steps ?? 0}
                </span>

                <span>
                  进度：{Math.round((session.progress || 0) * 100)}%
                </span>

                <small>会话 ID：{session.session_id}</small>
              </div>

              <button
                type="button"
                className="resume-button"
                disabled={
                  !session.resumable || resumingSessionId !== null
                }
                onClick={() => handleResume(session)}
              >
                {resumingSessionId === session.session_id
                  ? "正在恢复..."
                  : session.resumable
                    ? "恢复会话"
                    : "不可恢复"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}