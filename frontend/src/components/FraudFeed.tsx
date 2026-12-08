import type { FraudAlert } from "../types";
import { formatRuleLabel, formatSeverityLabel, formatTime } from "../format";

interface FraudFeedProps {
  alerts: FraudAlert[];
}

function severityTagClass(severity: string): string {
  switch (severity.toUpperCase()) {
    case "CRITICAL":
      return "tag-rose";
    case "HIGH":
      return "tag-amber";
    default:
      return "tag-neutral";
  }
}

function severityDotClass(severity: string): string {
  switch (severity.toUpperCase()) {
    case "CRITICAL":
      return "critical";
    case "HIGH":
      return "high";
    default:
      return "medium";
  }
}

export function FraudFeed({ alerts }: FraudFeedProps) {
  return (
    <section
      id="fraud-alerts"
      className="panel fraud-panel"
      aria-label="Real time fraud alerts"
    >
      <div className="panel-header panel-header-center">
        <div>
          <h2 className="panel-title">Real time fraud alerts</h2>
          <p className="panel-subtitle">Flags unusual spending patterns as transfers arrive.</p>
        </div>
        <span className="count-pill mono">
          {alerts.length} {alerts.length === 1 ? "alert" : "alerts"}
        </span>
      </div>

      {alerts.length === 0 ? (
        <div className="empty-state">
          No alerts yet. Turn on Simulate suspicious spending above and run a stress test to watch
          real time detection in action.
        </div>
      ) : (
        <div className="fraud-list">
          {alerts.map((alert) => {
            const summary =
              typeof alert.details.summary === "string"
                ? alert.details.summary
                : "Spending velocity threshold exceeded";
            return (
              <article key={alert.id} className="fraud-row">
                <div className="fraud-row-top">
                  <div className="fraud-rule-group">
                    <span className={`fraud-dot ${severityDotClass(alert.severity)}`} />
                    <span className="fraud-rule-name">{formatRuleLabel(alert.rule_code)}</span>
                  </div>
                  <div className="fraud-right-meta">
                    <span className={`tag ${severityTagClass(alert.severity)}`}>
                      {formatSeverityLabel(alert.severity)}
                    </span>
                    <span className="fraud-time">{formatTime(alert.created_at)}</span>
                  </div>
                </div>
                <div className="fraud-detail">
                  <span className="fraud-account">{alert.account_name}</span> · {summary}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
