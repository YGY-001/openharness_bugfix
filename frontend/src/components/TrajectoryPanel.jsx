import { useEffect, useState } from "react"
import { getTaskTrajectory } from "../api"

const phaseLabels = {
  initial: "首次执行",
  retry: "失败重试",
  feedback_fix: "反馈返修",
  feedback_validate: "重新验证",
}
function AttemptRow({ item, number }) {
  return (
    <li className="trace-row">

      <span className="trace-number">
        {number}
      </span>

      <div className="trace-body">

        <div className="trace-line">

          <strong>{item.agent}</strong>

          <span>
            {phaseLabels[item.phase] || item.phase}
          </span>

          <span
            className={
              item.success ? "trace-ok" : "trace-bad"
            }
          >
            {item.success ? "执行成功" : "执行失败"}
          </span>

          {item.test_passed === true && (
            <span className="trace-ok">
              验证通过
            </span>
          )}

          {item.test_passed === false && (
            <span className="trace-bad">
              验证未通过
            </span>
          )}

          <span className="trace-time">
            {item.duration.toFixed(3)} 秒
          </span>

        </div>

        <div>
          动作顺序 · {item.actions.join(" → ") || "无动作记录"}
        </div>

        <div>
          工具调用 · {item.tool_calls.length} 次
        </div>

      </div>
    </li>
  )
}

export default function TrajectoryPanel({ taskId }) {
  const [record, setRecord] = useState(null)

  const [error, setError] = useState("")

  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    let active = true
    let timer

    setError("")
    setRecord(null)

    async function load(retriesLeft) {
      try {
        const data = await getTaskTrajectory(taskId)

        if (active) {
          setRecord(data)
        }

      } catch (err) {
        if (!active) return

        // 轨迹文件可能还没有完成写入。
        if (err.status === 404 && retriesLeft > 0) {
          timer = window.setTimeout(
            () => load(retriesLeft - 1),
            1000
          )

          return
        }

        setError(
          err.status === 404
            ? "暂未找到这次任务的执行轨迹。"
            : err.message
        )
      }
    }

    load(2)

    return () => {
      active = false
      window.clearTimeout(timer)
    }

  }, [taskId, reloadKey])
    return (
    <section className="task-panel">

      <h2>执行轨迹</h2>

      {!record && !error && (
        <p>正在读取执行轨迹…</p>
      )}

      {error && (
        <div>
          <p>{error}</p>

          <button
            className="back-button"
            onClick={() => setReloadKey(k => k + 1)}
          >
            重新加载
          </button>
        </div>
      )}

      {record && (
        <>
          <p>
            Agent 执行 {record.stats.attempt_count} 次 ·
            失败重试 {record.stats.retry_count} 次 ·
            工具调用 {record.stats.tool_count} 次 ·
            Agent 累计耗时 {record.stats.agent_seconds.toFixed(3)} 秒
          </p>

          {record.trajectory.length === 0 && (
            <p>没有 Agent 执行记录。</p>
          )}

          <ol className="pipeline-list">

            {record.trajectory.map((item, index) => (
              <AttemptRow
                key={item.run_id}
                item={item}
                number={index + 1}
              />
            ))}

          </ol>
        </>
      )}

    </section>
  )
}