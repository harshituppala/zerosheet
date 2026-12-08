import type { FraudAlert } from "../types";
import { formatRuleLabel, formatTime } from "../format";

interface FraudFeedProps {
  alerts: FraudAlert[];
}

function severityBadgeClass(severity: string): string {
  switch (severity) {
    case "CRITICAL":
      return "badge-rose";
    case "HIGH":
      return "badge-amber";
    default:
      return "badge-cyan";
  }
}

export function FraudFeed({ alerts }: FraudFeedProps) {
  return (
    <section className="card" aria-label="Live Fraud Velocity Alert Feed">
      <div className="card-header">
        <div>
          <h2 className="card-title">Live Fraud Velocity Alert Feed</h2>
          <p className="card-subtitle">
            Asynchronous alerts scored from Redis Streams outbox events.
          </p>
        </div>
        <span className="badge badge-amber">{alerts.length} ALERTS</span>
      </div>

      {alerts.length === 0 ? (
        <div className="empty-state">
          No fraud alerts yet. Enable Trigger Card Testing Fraud Burst and run a stress burst to
          observe real time sliding window detection.
        </div>
      ) : (
        <div className="fraud-list">
          {alerts.map((alert) => {
            const summary =
              typeof alert.details.summary === "string"
                ? alert.details.summary
                : "Velocity threshold exceeded";
            return (
              <article key={alert.id} className={`fraud-item sev-${alert.severity}`}>
                <div className="fraud-item-top">
                  <span className="fraud-rule-name">{formatRuleLabel(alert.rule_code)}</span>
                  <span className={`badge ${severityBadgeClass(alert.severity)}`}>
                    {alert.severity}
                  </span>
                </div>
                <div className="fraud-summary-text">{summary}</div>
                <div className="fraud-meta">
                  <span>Account: {alert.account_name}</span>
                  <span>{formatTime(alert.created_at)}</span>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
