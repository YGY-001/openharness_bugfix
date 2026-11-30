const statusLabels = {
  pending: "待处理",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
  no_bugs_found: "未发现问题",
}
const modeLabels = {
  auto: "自动规划",
  analyze: "Bug 分析",
  fix: "完整修复",
}
export default function TaskHistory({
  tasks,
  loading,
  error,
  selectedStatus,
  onStatusChange,
  onOpenTask,
}) {
  return (
    <section className="task-panel">
      <h2>最近任务</h2>

      <label className="task-filter">
        状态筛选
        <select
          value={selectedStatus}
          onChange={(event) => onStatusChange(event.target.value)}
        >
          <option value="">全部状态</option>
          <option value="pending">待处理</option>
          <option value="running">执行中</option>
          <option value="completed">已完成</option>
          <option value="failed">失败</option>
          <option value="no_bugs_found">未发现问题</option>
        </select>
      </label>

      {loading && <p>正在加载任务...</p>}

      {!loading && error && (
        <p className="dashboard-error">{error}</p>
      )}

      {!loading && !error && tasks.length === 0 && (
        <p className="empty-state">还没有任务记录。</p>
      )}

      {!loading && !error && tasks.length > 0 && (
        <ul className="task-list">
          {tasks.map((task) => (
            <li key={task.task_id}>
              <button
                type="button"
                className="task-row task-row-button"
                onClick={() => onOpenTask(task.task_id)}
              >
                <div className="task-main">
                  <strong>{task.task_id}</strong>
                  <span>{statusLabels[task.status] || task.status}</span>
                </div>
                <div className="task-meta">
                  <span>语言：{task.language || "未知"}</span>
                  <span>模式：{modeLabels[task.mode] || "自动规划"}</span>
                  {task.severity && (
                    <span>严重程度：{task.severity}</span>
                  )}
                </div>

                {task.description && (
                  <p className="task-description">
                    描述：{task.description}
                  </p>
                )}

                <div className="task-progress">
                  <progress value={task.progress || 0} max="1" />
                  <span>
                    {Math.round((task.progress || 0) * 100)}%
                  </span>
                </div>

                <small>
                  {task.created_at
                    ? new Date(task.created_at).toLocaleString()
                    : "创建时间未知"}
                </small>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}