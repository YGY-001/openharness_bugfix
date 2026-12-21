export default function StatsCards({ stats, loading, healthStatus }) {
  const healthLabels = {
      checking: "检查中",
      online: "在线",
      degraded: "部分功能受限",
      offline: "离线",
      unknown: "未知",
    }

    const cards = [
    {
      label: "总任务数",
      value: loading ? "…" : (stats?.total ?? "—"),
    },
    {
      label: "待处理",
      value: loading ? "…" : (stats?.pending ?? "—"),
    },
    {
      label: "执行中",
      value: loading ? "…" : (stats?.running ?? "—"),
    },
    {
      label: "已完成",
      value: loading ? "…" : (stats?.completed ?? "—"),
    },
    {
      label: "失败",
      value: loading ? "…" : (stats?.failed ?? "—"),
    },
    {
      label: "未发现问题",
      value: loading ? "…" : (stats?.no_bugs_found ?? "—"),
    },
    {
      label: "API 状态",
      value: healthLabels[healthStatus] || "未知",
    },
  ]

  return (
    <section className="stats-grid">
      {cards.map((card) => (
        <article className="stat-card" key={card.label}>
          <span>{card.label}</span>
          <strong>{card.value}</strong>
        </article>
      ))}
    </section>
  )
}