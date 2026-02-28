import { Stats } from "../types/models";

interface Props {
  stats: Stats | null;
}

export const StatsPanel = ({ stats }: Props) => {
  const platformRows = Object.entries(stats?.platformBreakdown ?? {});

  return (
    <section className="panel">
      <header className="panel-head">
        <p className="eyebrow">Performance</p>
        <h2>Application Stats</h2>
      </header>

      <div className="stats-grid">
        <article>
          <p>Total Applied</p>
          <strong>{stats?.totalApplied ?? 0}</strong>
        </article>
        <article>
          <p>Success Rate</p>
          <strong>{stats?.successRate ?? 0}%</strong>
        </article>
        <article>
          <p>Flagged</p>
          <strong>{stats?.totalFlagged ?? 0}</strong>
        </article>
        <article>
          <p>Skipped</p>
          <strong>{stats?.totalSkipped ?? 0}</strong>
        </article>
      </div>

      <div className="platform-table">
        <h3>Platform breakdown</h3>
        {platformRows.length === 0 ? (
          <p className="hint">No data yet.</p>
        ) : (
          <ul>
            {platformRows.map(([platform, count]) => (
              <li key={platform}>
                <span>{platform}</span>
                <span>{count}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
};
