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
        // 动态流水线的状态列表保存 Agent 名称；旧流程可能保存完整步骤文本。
        const agentName = step.split(": ", 1)[0]
        let status = "waiting"

        if (failedSteps.includes(step) || failedSteps.includes(agentName)) {
          status = "failed"
        } else if (
          completedSteps.includes(step) ||
          completedSteps.includes(agentName)
        ) {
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
        const stepStatusLabel =
        status === "current" && task.retry_count > 0
        ? task.retrying
          ? `等待重试（${task.retry_count}/${task.max_retries}）`
          : `重试中（${task.retry_count}/${task.max_retries}）`
        : statusLabels[status]
        return (
          <li className={`pipeline-item ${status}`} key={`${index}-${step}`}>
            <span className="pipeline-indicator">{icons[status]}</span>
            <span className="pipeline-step-title">{step}</span>
            <span className="pipeline-step-status">
              {stepStatusLabel}
            </span>
          </li>
        )
      })}
    </ol>
  )
}
