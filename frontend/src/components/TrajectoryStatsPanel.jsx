import { useEffect, useState } from "react"
import { getTrajectoryStats } from "../api"

function CountBars({ title, counts, total }) {
  const rows = Object.entries(counts).sort(
    (a, b) => b[1] - a[1]
  )

  return (
    <div>
      <h3>{title}</h3>

      {total === 0 && (
        <p>暂无记录</p>
      )}

      {total > 0 && rows.map(([name, count]) => (
        <div className="usage-row" key={name}>

          <span>{name}</span>

          <strong>{count} 次</strong>

          <div
            className="usage-track"
            aria-hidden="true"
          >
            <div
              style={{
                width: `${(count / total) * 100}%`
              }}
            />
          </div>

        </div>
      ))}
    </div>
  )
}

export default function TrajectoryStatsPanel() {
  const [data, setData] = useState(null)

  const [loading, setLoading] = useState(true)

  const [error, setError] = useState("")

  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    let active = true

    async function loadStats() {
      setLoading(true)
      setError("")

      try {
        const result = await getTrajectoryStats()

        if (active) {
          setData(result)
        }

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

    loadStats()

    return () => {
      active = false
    }

  }, [reloadKey])
    return (
    <section className="task-panel usage-panel">

      <div className="usage-header">

        <h2>历史运行统计</h2>

        <button
          className="back-button"
          disabled={loading}
          onClick={() => setReloadKey(k => k + 1)}
        >
          {loading ? "加载中…" : "刷新统计"}
        </button>

      </div>

      {error && (
        <p className="dashboard-error" role="alert">
          {data
            ? "刷新失败，仍显示上次结果。"
            : "统计加载失败。"
          }
          {error}
        </p>
      )}

      {data?.task_count === 0 && (
        <p>
          暂无已归档任务。任务结束并保存轨迹后，可在这里查看统计。
        </p>
      )}

      {data && data.task_count > 0 && (
        <>
          <p>
            已归档 {data.task_count} 个任务 ·
            已完成 {data.status_counts.completed ?? 0}
            {" · "}失败 {data.status_counts.failed ?? 0}
            {" · "}未发现问题 {data.status_counts.no_bugs_found ?? 0}
          </p>

          <div className="stats-grid">

            <div className="stat-card">
              <span>Agent 执行</span>
              <strong>{data.attempt_count} 次</strong>
            </div>

            <div className="stat-card">
              <span>失败重试</span>
              <strong>{data.retry_count} 次</strong>
            </div>

            <div className="stat-card">
              <span>工具调用</span>
              <strong>{data.tool_count} 次</strong>
            </div>

            <div className="stat-card">
              <span>单次执行平均耗时</span>
              <strong>
                {data.avg_attempt_seconds.toFixed(2)} 秒
              </strong>
            </div>

          </div>

          <div className="usage-charts">

            <CountBars
              title="Agent 执行分布"
              counts={data.agent_counts}
              total={data.attempt_count}
            />

            <CountBars
              title="工具调用分布"
              counts={data.tool_counts}
              total={data.tool_count}
            />

          </div>
        </>
      )}

    </section>
  )
}