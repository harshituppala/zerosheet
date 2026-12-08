import { useEffect, useMemo, useState } from "react";
import type { Dispute, DisputeOutcome, TransactionSummary } from "../types";
import {
  formatCents,
  formatDisputeStatus,
  formatShortDate,
  formatTxType,
} from "../format";

interface DisputeWorkbenchProps {
  transactions: TransactionSummary[];
  disputes: Dispute[];
  busy: boolean;
  onOpenDispute: (transactionId: string, reason: string) => Promise<void>;
  onRequestEvidence: (dispute: Dispute) => Promise<void>;
  onSubmitEvidence: (dispute: Dispute, summary: string) => Promise<void>;
  onResolveDispute: (
    dispute: Dispute,
    outcome: DisputeOutcome,
    note: string
  ) => Promise<void>;
}

function statusBadgeClass(status: Dispute["status"]): string {
  switch (status) {
    case "OPEN":
      return "badge-amber";
    case "EVIDENCE_REQUESTED":
      return "badge-cyan";
    case "UNDER_REVIEW":
      return "badge-slate";
    case "RESOLVED_CUSTOMER_WIN":
      return "badge-emerald";
    case "RESOLVED_MERCHANT_WIN":
      return "badge-emerald";
  }
}

function lifecycleRank(status: Dispute["status"]): number {
  switch (status) {
    case "OPEN":
      return 1;
    case "EVIDENCE_REQUESTED":
      return 2;
    case "UNDER_REVIEW":
      return 3;
    case "RESOLVED_CUSTOMER_WIN":
    case "RESOLVED_MERCHANT_WIN":
      return 4;
  }
}

export function DisputeWorkbench({
  transactions,
  disputes,
  busy,
  onOpenDispute,
  onRequestEvidence,
  onSubmitEvidence,
  onResolveDispute,
}: DisputeWorkbenchProps) {
  const disputableTransactions = useMemo(
    () => transactions.filter((tx) => tx.tx_type === "TRANSFER" && tx.dispute_id === null),
    [transactions]
  );

  const [selectedTxId, setSelectedTxId] = useState<string>("");
  const [reason, setReason] = useState<string>("Merchandise not received as described");
  const [selectedDisputeId, setSelectedDisputeId] = useState<string>("");
  const [evidenceInput, setEvidenceInput] = useState<string>(
    "Signed courier delivery receipt and invoice #ATL-2026-884"
  );

  useEffect(() => {
    if (
      disputableTransactions.length > 0 &&
      !disputableTransactions.some((t) => t.id === selectedTxId)
    ) {
      setSelectedTxId(disputableTransactions[0].id);
    }
  }, [disputableTransactions, selectedTxId]);

  useEffect(() => {
    if (disputes.length > 0 && !disputes.some((d) => d.id === selectedDisputeId)) {
      setSelectedDisputeId(disputes[0].id);
    }
  }, [disputes, selectedDisputeId]);

  const activeDispute = disputes.find((d) => d.id === selectedDisputeId) ?? null;

  const entryTotals = useMemo(() => {
    if (!activeDispute) {
      return { debits: 0, credits: 0 };
    }
    return activeDispute.ledger_entries.reduce(
      (acc, entry) => {
        if (entry.direction === "DEBIT") {
          acc.debits += entry.amount_cents;
        } else {
          acc.credits += entry.amount_cents;
        }
        return acc;
      },
      { debits: 0, credits: 0 }
    );
  }, [activeDispute]);

  const rank = activeDispute ? lifecycleRank(activeDispute.status) : 0;

  return (
    <section className="card" aria-label="Interactive Dispute Resolution Workbench">
      <div className="card-header">
        <div>
          <h2 className="card-title">Interactive Dispute Resolution Workbench</h2>
          <p className="card-subtitle">
            Execute state transitions with optimistic version locking, 15 day SLA tracking, and
            live double entry escrow postings.
          </p>
        </div>
        <span className="badge badge-emerald">ESCROW DOUBLE ENTRY</span>
      </div>

      <div className="workbench-grid">
        <div>
          <div className="field-group">
            <label className="field-label" htmlFor="dispute-tx-select">
              Select Transfer to Dispute
            </label>
            <select
              id="dispute-tx-select"
              className="select-input"
              value={selectedTxId}
              onChange={(event) => setSelectedTxId(event.target.value)}
              disabled={disputableTransactions.length === 0 || busy}
            >
              {disputableTransactions.length === 0 ? (
                <option value="">No undisputed transfers available</option>
              ) : (
                disputableTransactions.slice(0, 25).map((tx) => (
                  <option key={tx.id} value={tx.id}>
                    {tx.source_account_name} to {tx.destination_account_name} (
                    {formatCents(tx.amount_cents)}) {tx.reference ? `: ${tx.reference}` : ""}
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="field-group">
            <label className="field-label" htmlFor="dispute-reason-input">
              Dispute Reason
            </label>
            <input
              id="dispute-reason-input"
              type="text"
              className="text-input"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="Enter dispute claim reason"
            />
          </div>

          <button
            type="button"
            className="btn btn-amber"
            disabled={busy || !selectedTxId || reason.trim().length < 3}
            onClick={() => void onOpenDispute(selectedTxId, reason.trim())}
          >
            Open Dispute &amp; Place Escrow Hold
          </button>

          <div className="dispute-list">
            {disputes.length === 0 ? (
              <div className="empty-state">
                No disputes opened yet. Select any transfer above to post a provisional escrow hold.
              </div>
            ) : (
              disputes.map((dispute) => (
                <button
                  key={dispute.id}
                  type="button"
                  className={`dispute-row-btn ${
                    dispute.id === selectedDisputeId ? "selected" : ""
                  }`}
                  onClick={() => setSelectedDisputeId(dispute.id)}
                >
                  <div className="dispute-row-top">
                    <span className="dispute-parties">
                      {dispute.customer_name} vs {dispute.merchant_name}
                    </span>
                    <span className="dispute-amount">{formatCents(dispute.amount_cents)}</span>
                  </div>
                  <div className="dispute-row-bottom">
                    <span className={`badge ${statusBadgeClass(dispute.status)}`}>
                      {formatDisputeStatus(dispute.status)}
                    </span>
                    <span>
                      v{dispute.version} | SLA {formatShortDate(dispute.sla_deadline_at)}
                    </span>
                  </div>
                </button>
              ))
            )}
          </div>
        </div>

        <div>
          {activeDispute ? (
            <>
              <div className="lifecycle-steps">
                <div className={`step-pill ${rank === 1 ? "active" : rank > 1 ? "done" : ""}`}>
                  1. Open Hold
                </div>
                <div className={`step-pill ${rank === 2 ? "active" : rank > 2 ? "done" : ""}`}>
                  2. Evidence Requested
                </div>
                <div className={`step-pill ${rank === 3 ? "active" : rank > 3 ? "done" : ""}`}>
                  3. Under Review
                </div>
                <div className={`step-pill ${rank === 4 ? "done" : ""}`}>4. Resolved</div>
              </div>

              <div className="metric-meta" style={{ marginBottom: 10 }}>
                Dispute ID: <span className="mono">{activeDispute.id.slice(0, 8)}</span> | Reason:{" "}
                {activeDispute.reason} | Version: v{activeDispute.version} | SLA Deadline:{" "}
                {formatShortDate(activeDispute.sla_deadline_at)}
              </div>

              {activeDispute.evidence_summary ? (
                <div className="metric-meta" style={{ marginBottom: 8 }}>
                  Submitted Evidence: {activeDispute.evidence_summary}
                </div>
              ) : null}

              {activeDispute.resolution_note ? (
                <div className="metric-meta text-emerald" style={{ marginBottom: 8 }}>
                  Resolution: {activeDispute.resolution_note}
                </div>
              ) : null}

              {activeDispute.status === "EVIDENCE_REQUESTED" ? (
                <div className="field-group" style={{ marginTop: 10 }}>
                  <label className="field-label" htmlFor="evidence-summary-input">
                    Merchant Evidence Package
                  </label>
                  <input
                    id="evidence-summary-input"
                    type="text"
                    className="text-input"
                    value={evidenceInput}
                    onChange={(event) => setEvidenceInput(event.target.value)}
                  />
                </div>
              ) : null}

              <div className="action-bar">
                {activeDispute.status === "OPEN" ? (
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => void onRequestEvidence(activeDispute)}
                  >
                    Request Merchant Evidence
                  </button>
                ) : null}

                {activeDispute.status === "EVIDENCE_REQUESTED" ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={busy || evidenceInput.trim().length < 3}
                    onClick={() => void onSubmitEvidence(activeDispute, evidenceInput.trim())}
                  >
                    Submit Merchant Evidence
                  </button>
                ) : null}

                {activeDispute.status === "OPEN" ||
                activeDispute.status === "EVIDENCE_REQUESTED" ||
                activeDispute.status === "UNDER_REVIEW" ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-emerald"
                    disabled={busy}
                    onClick={() =>
                      void onResolveDispute(
                        activeDispute,
                        "CUSTOMER_WIN",
                        "Customer claim upheld; escrow funds reversed to customer"
                      )
                    }
                  >
                    Resolve: Customer Win
                  </button>
                ) : null}

                {activeDispute.status === "OPEN" || activeDispute.status === "UNDER_REVIEW" ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-rose"
                    disabled={busy}
                    onClick={() =>
                      void onResolveDispute(
                        activeDispute,
                        "MERCHANT_WIN",
                        "Merchant evidence verified; escrow funds released to merchant"
                      )
                    }
                  >
                    Resolve: Merchant Win
                  </button>
                ) : null}
              </div>

              <div style={{ overflowX: "auto" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Account</th>
                      <th>Direction</th>
                      <th>Amount</th>
                      <th>Balance After</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeDispute.ledger_entries.map((entry) => (
                      <tr key={entry.id}>
                        <td>{formatTxType(entry.tx_type)}</td>
                        <td>{entry.account_name}</td>
                        <td>
                          <span
                            className={`badge ${
                              entry.direction === "DEBIT" ? "badge-amber" : "badge-emerald"
                            }`}
                          >
                            {entry.direction}
                          </span>
                        </td>
                        <td className="mono">{formatCents(entry.amount_cents)}</td>
                        <td className="mono">{formatCents(entry.balance_after_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div
                className="burst-summary-strip"
                style={{ justifyContent: "space-between", marginTop: 10 }}
              >
                <span>
                  Linked Debits:{" "}
                  <strong className="text-amber">{formatCents(entryTotals.debits)}</strong>
                </span>
                <span>
                  Linked Credits:{" "}
                  <strong className="text-emerald">{formatCents(entryTotals.credits)}</strong>
                </span>
                <span className="badge badge-emerald">
                  {entryTotals.debits === entryTotals.credits ? "BALANCED ZERO SUM" : "IMBALANCE"}
                </span>
              </div>
            </>
          ) : (
            <div className="empty-state">
              Select a dispute on the left to inspect its state machine lifecycle and linked double
              entry accounting rows.
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
