import { ApplicationRecord } from "../types/models";

interface Props {
  items: ApplicationRecord[];
}

export const ApplicationsFeed = ({ items }: Props) => {
  return (
    <section className="panel">
      <header className="panel-head">
        <p className="eyebrow">Live Feed</p>
        <h2>Applications</h2>
      </header>

      <div className="feed-list">
        {items.length === 0 && <p className="hint">No applications yet.</p>}
        {items.map((item) => (
          <article key={item.id} className={`feed-card status-${item.status}`}>
            <div>
              <h3>{item.job_title}</h3>
              <p>
                {item.company} · {item.platform}
              </p>
            </div>
            <div className="feed-meta">
              <span>{item.status}</span>
              <a href={item.job_url} target="_blank" rel="noreferrer">
                Job Link
              </a>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
};
