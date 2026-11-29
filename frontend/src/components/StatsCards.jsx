export default function StatsCards({ stats, loading }) {
  const cards = [
    { label: "总任务数", value: stats?.total },
    { label: "待处理", value: stats?.pending },
    { label: "执行中", value: stats?.running },
    { label: "已完成", value: stats?.completed },
    { label: "失败", value: stats?.failed },
  ]

  return (
    <section className="stats-grid">
      {cards.map((card) => (
        <article className="stat-card" key={card.label}>
          <span>{card.label}</span>
          <strong>{loading ? "…" : (card.value ?? 0)}</strong>
        </article>
      ))}
    </section>
  )
}