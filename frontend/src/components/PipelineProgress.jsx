export default function PipelineProgress({ task }) {
  const plan = task.plan || []
  const completedSteps = task.completed_steps || []
  const failedSteps = task.failed_steps || []

  if (plan.length === 0) {
    return <p>计划尚未生成。</p>
  }

  return (
    <ol className="pipeline-list">
      {plan.map((step, index) => {
        let status = "waiting"

        if (failedSteps.includes(step)) {
          status = "failed"
        } else if (completedSteps.includes(step)) {
          status = "completed"
        } else if (
          task.status === "running" &&
          index === task.current_step
        ) {
          status = "current"
        }

        const statusLabels = {
          completed: "已完成",
          failed: "失败",
          current: "进行中",
          waiting: "等待中",
        }

        const icons = {
          completed: "✓",
          failed: "×",
          current: "…",
          waiting: index + 1,
        }

        return (
          <li className={`pipeline-item ${status}`} key={`${index}-${step}`}>
            <span className="pipeline-indicator">{icons[status]}</span>
            <span className="pipeline-step-title">{step}</span>
            <span className="pipeline-step-status">
              {statusLabels[status]}
            </span>
          </li>
        )
      })}
    </ol>
  )
}