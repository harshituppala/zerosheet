import type { InvariantsReport } from "../types";
import { formatCents } from "../format";

interface ConservationBarProps {
  invariants: InvariantsReport | null;
}

export function ConservationBar({ invariants }: ConservationBarProps) {
  const verified = invariants?.verified ?? false;
  const driftCents = invariants?.drift_cents ?? 0;

  return (
    <section className="conservation-grid" aria-label="Ledger Conservation Metrics">
      <div className="metric-tile">
        <div className="metric-label">
          <span>Total Debits</span>
          <span className="badge badge-slate">CAD</span>
        </div>
        <div className="metric-value">
          {invariants ? formatCents(invariants.total_debits_cents) : "$0.00"}
        </div>
        <div className="metric-meta">
          {invariants ? `${invariants.total_entries.toLocaleString()} ledger rows` : "Loading"}
        </div>
      </div>

      <div className="metric-tile">
        <div className="metric-label">
          <span>Total Credits</span>
          <span className="badge badge-slate">CAD</span>
        </div>
        <div className="metric-value">
          {invariants ? formatCents(invariants.total_credits_cents) : "$0.00"}
        </div>
        <div className="metric-meta">
          {invariants
            ? `Net sum ${formatCents(invariants.sum_account_balances_cents)}`
            : "Loading"}
        </div>
      </div>

      <div className={`metric-tile ${verified ? "verified-tile" : "alert-tile"}`}>
        <div className="metric-label">
          <span>Accounting Drift</span>
          <span className={`badge ${verified ? "badge-emerald" : "badge-rose"}`}>
            {verified ? "VERIFIED" : "CHECK FAILED"}
          </span>
        </div>
        <div className={`metric-value ${verified ? "text-emerald" : "text-rose"}`}>
          {formatCents(driftCents)}
        </div>
        <div className="metric-meta">
          {invariants
            ? `Unbalanced tx: ${invariants.unbalanced_transactions} | Mismatched: ${invariants.mismatched_account_balances}`
            : "Awaiting proof"}
        </div>
      </div>

      <div className="metric-tile">
        <div className="metric-label">
          <span>Duplicate Charges Blocked</span>
          <span className="badge badge-cyan">IDEMPOTENT</span>
        </div>
        <div className="metric-value text-cyan">
          {invariants ? invariants.duplicate_blocks.toLocaleString() : "0"}
        </div>
        <div className="metric-meta">
          {invariants
            ? `Duplicate keys in DB: ${invariants.duplicate_idempotency_keys}`
            : "SHA256 guarded"}
        </div>
      </div>

      <div className="metric-tile">
        <div className="metric-label">
          <span>Posted Transactions</span>
          <span className="badge badge-slate">ACID</span>
        </div>
        <div className="metric-value">
          {invariants ? invariants.total_transactions.toLocaleString() : "0"}
        </div>
        <div className="metric-meta">
          {invariants
            ? `Outbox pending: ${invariants.unpublished_outbox_events}`
            : "PostgreSQL 16"}
        </div>
      </div>
    </section>
  );
}
