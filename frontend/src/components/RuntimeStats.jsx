export default function RuntimeStats({
  stats,
  loading,
  onRefresh,
}) {
  const plans = stats?.persistence
  const agents = stats?.agents
  const hitl = stats?.hitl

  return (
    <section className="task-panel runtime-stats">
      <header>
        <h2>系统运行统计</h2>

        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
        >
          {loading ? "刷新中…" : "刷新统计"}
        </button>
      </header>

      {!stats ? (
        <p>
          {loading ? "加载中…" : "统计暂不可用"}
        </p>
      ) : (
        <>
          <p>
            计划存储 · {plans
              ? `${plans.storage_backend}，共 ${plans.total_plans} 份，已完成 ${plans.completed_plans}，未完成 ${plans.pending_plans}`
              : "暂不可用"}
          </p>

          <p>
            本进程 Agent · {agents.registered} 个，
            {agents.types.join("、") || "暂无注册"}
          </p>

          <p>
            本进程审批 · 待审批 {hitl.pending_approvals}，
            已记录 {hitl.approval_log_count} 条
          </p>
        </>
      )}
    </section>
  )
}