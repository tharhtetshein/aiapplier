import { ApplicationRecord } from "../types/models";

interface Props {
  items: ApplicationRecord[];
  busyId: string | null;
  onReview: (applicationId: string, action: "approve" | "reject") => Promise<void>;
}

export const FlaggedQueue = ({ items, busyId, onReview }: Props) => {
  return (
    <section className="panel">
      <header className="panel-head">
        <p className="eyebrow">Manual Queue</p>
        <h2>Flagged Jobs</h2>
      </header>

      <div className="queue-list">
        {items.length === 0 && <p className="hint">No flagged jobs.</p>}
        {items.map((item) => {
          const isBusy = busyId === item.id;
          return (
            <article key={item.id} className="queue-card">
              <div>
                <h3>{item.job_title}</h3>
                <p>{item.company}</p>
              </div>
              <div className="queue-actions">
                <button
                  disabled={isBusy}
                  className="approve-btn"
                  onClick={() => onReview(item.id, "approve")}
                >
                  {isBusy ? "..." : "Approve"}
                </button>
                <button
                  disabled={isBusy}
                  className="reject-btn"
                  onClick={() => onReview(item.id, "reject")}
                >
                  {isBusy ? "..." : "Reject"}
                </button>
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
};
