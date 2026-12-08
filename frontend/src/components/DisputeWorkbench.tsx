import { Fragment, useEffect, useMemo, useState } from "react";
import type { Dispute, DisputeOutcome, TransactionSummary } from "../types";
import {
  formatCents,
  formatDisputeStatus,
  formatMonthDay,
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

const DISPUTE_STEPS = [
  { rank: 1, label: "Hold funds" },
  { rank: 2, label: "Request proof" },
  { rank: 3, label: "Review" },
  { rank: 4, label: "Settled" },
] as const;

function statusTagClass(status: Dispute["status"]): string {
  switch (status) {
    case "OPEN":
      return "tag-amber";
    case "EVIDENCE_REQUESTED":
      return "tag-neutral";
    case "UNDER_REVIEW":
      return "tag-neutral";
    case "RESOLVED_CUSTOMER_WIN":
    case "RESOLVED_MERCHANT_WIN":
      return "tag-emerald";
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
  const diffCents = Math.abs(entryTotals.debits - entryTotals.credits);
  const balanced = diffCents === 0;

  return (
    <section
      id="dispute-workbench"
      className="panel"
      aria-label="Step by step dispute workbench"
    >
      <div className="panel-header panel-header-center">
        <div>
          <h2 className="panel-title">Step by step dispute workbench</h2>
          <p className="panel-subtitle">
            Hold disputed funds in escrow, collect merchant proof, and settle claims while every
            debit and credit stays balanced.
          </p>
        </div>
        <span className="count-pill mono">
          {disputes.length} {disputes.length === 1 ? "case" : "cases"}
        </span>
      </div>

      <div className="workbench-split">
        <div className="workbench-left">
          <div className="open-dispute-form">
            <div className="form-heading">Open dispute</div>

            <div className="field-group">
              <label className="field-label" htmlFor="dispute-tx-select">
                Payment to dispute
              </label>
              <select
                id="dispute-tx-select"
                className="select-input"
                value={selectedTxId}
                onChange={(event) => setSelectedTxId(event.target.value)}
                disabled={disputableTransactions.length === 0 || busy}
              >
                {disputableTransactions.length === 0 ? (
                  <option value="">No eligible payments available</option>
                ) : (
                  disputableTransactions.slice(0, 25).map((tx) => (
                    <option key={tx.id} value={tx.id}>
                      {tx.source_account_name} to {tx.destination_account_name} (
                      {formatCents(tx.amount_cents)})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="dispute-reason-input">
                Reason for claim
              </label>
              <input
                id="dispute-reason-input"
                type="text"
                className="text-input"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                placeholder="Describe why the payment is disputed"
              />
            </div>

            <button
              type="button"
              className="btn btn-primary btn-full"
              disabled={busy || !selectedTxId || reason.trim().length < 3}
              onClick={() => void onOpenDispute(selectedTxId, reason.trim())}
            >
              Place escrow hold
            </button>
          </div>

          <div className="dispute-list">
            {disputes.length === 0 ? (
              <div className="empty-state">
                No disputes opened yet. Pick any payment above to place funds into escrow.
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
                      {dispute.customer_name} / {dispute.merchant_name}
                    </span>
                    <span className="dispute-amount">{formatCents(dispute.amount_cents)}</span>
                  </div>
                  <div className="dispute-row-bottom">
                    <span className={`tag ${statusTagClass(dispute.status)}`}>
                      {formatDisputeStatus(dispute.status)}
                    </span>
                    <span className="dispute-meta-inline">
                      v{dispute.version} · Due {formatMonthDay(dispute.sla_deadline_at)}
                    </span>
                  </div>
                </button>
              ))
            )}
          </div>
        </div>

        <div className="workbench-right">
          {activeDispute ? (
            <>
              <div className="step-track" role="list" aria-label="Dispute progress">
                {DISPUTE_STEPS.map((step, idx) => {
                  const isDone = rank > step.rank || (rank === 4 && step.rank === 4);
                  const isActive = rank === step.rank && rank < 4;
                  const stateClass = isDone ? "done" : isActive ? "active" : "upcoming";
                  return (
                    <Fragment key={step.rank}>
                      <div role="listitem" className={`step-node-item ${stateClass}`}>
                        <span className="step-badge mono">
                          {isDone ? (
                            <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                              <path
                                d="M2.5 6.2L4.9 8.6L9.5 3.6"
                                stroke="currentColor"
                                strokeWidth="1.7"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                              />
                            </svg>
                          ) : (
                            step.rank
                          )}
                        </span>
                        <span className="step-node-label">
                          {step.rank}. {step.label}
                        </span>
                      </div>
                      {idx < DISPUTE_STEPS.length - 1 ? (
                        <span
                          className={`step-connector ${rank > step.rank ? "filled" : ""}`}
                          aria-hidden="true"
                        />
                      ) : null}
                    </Fragment>
                  );
                })}
              </div>

              <div className="meta-strip">
                <div className="meta-item">
                  <span className="meta-key">Dispute ID</span>
                  <span className="meta-val mono nowrap">{activeDispute.id.slice(0, 8)}</span>
                </div>
                <div className="meta-item">
                  <span className="meta-key">Reason</span>
                  <span className="meta-val">{activeDispute.reason}</span>
                </div>
                <div className="meta-item">
                  <span className="meta-key">Version</span>
                  <span className="meta-val mono nowrap">v{activeDispute.version}</span>
                </div>
                <div className="meta-item">
                  <span className="meta-key">Response deadline</span>
                  <span className="meta-val mono nowrap">
                    {formatShortDate(activeDispute.sla_deadline_at)}
                  </span>
                </div>
              </div>

              {activeDispute.evidence_summary ? (
                <div className="callout-note">
                  <strong>Merchant proof:</strong> {activeDispute.evidence_summary}
                </div>
              ) : null}

              {activeDispute.resolution_note ? (
                <div className="callout-note resolved">
                  <strong>Final decision:</strong> {activeDispute.resolution_note}
                </div>
              ) : null}

              {activeDispute.status === "EVIDENCE_REQUESTED" ? (
                <div className="field-group">
                  <label className="field-label" htmlFor="evidence-summary-input">
                    Merchant proof summary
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

              {activeDispute.status !== "RESOLVED_CUSTOMER_WIN" &&
              activeDispute.status !== "RESOLVED_MERCHANT_WIN" ? (
                <div className="action-bar">
                  {activeDispute.status === "OPEN" ? (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={busy}
                      onClick={() => void onRequestEvidence(activeDispute)}
                    >
                      Request merchant proof
                    </button>
                  ) : null}

                  {activeDispute.status === "EVIDENCE_REQUESTED" ? (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={busy || evidenceInput.trim().length < 3}
                      onClick={() => void onSubmitEvidence(activeDispute, evidenceInput.trim())}
                    >
                      Submit merchant proof
                    </button>
                  ) : null}

                  {activeDispute.status === "OPEN" ||
                  activeDispute.status === "EVIDENCE_REQUESTED" ||
                  activeDispute.status === "UNDER_REVIEW" ? (
                    <button
                      type="button"
                      className={`btn btn-sm ${
                        activeDispute.status === "UNDER_REVIEW" ? "btn-primary" : "btn-secondary"
                      }`}
                      disabled={busy}
                      onClick={() =>
                        void onResolveDispute(
                          activeDispute,
                          "CUSTOMER_WIN",
                          "Customer claim upheld; escrow funds refunded to customer"
                        )
                      }
                    >
                      Decide: Customer win
                    </button>
                  ) : null}

                  {activeDispute.status === "OPEN" || activeDispute.status === "UNDER_REVIEW" ? (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={busy}
                      onClick={() =>
                        void onResolveDispute(
                          activeDispute,
                          "MERCHANT_WIN",
                          "Merchant proof verified; escrow funds released to merchant"
                        )
                      }
                    >
                      Decide: Merchant win
                    </button>
                  ) : null}
                </div>
              ) : null}

              <div className="table-frame">
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Stage</th>
                        <th>Account</th>
                        <th>Side</th>
                        <th className="num">Amount</th>
                        <th className="num">Balance after</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeDispute.ledger_entries.map((entry) => (
                        <tr key={entry.id}>
                          <td>{formatTxType(entry.tx_type)}</td>
                          <td>{entry.account_name}</td>
                          <td>
                            <span
                              className={`tag ${
                                entry.direction === "DEBIT" ? "tag-amber" : "tag-emerald"
                              }`}
                            >
                              {entry.direction === "DEBIT" ? "Debit" : "Credit"}
                            </span>
                          </td>
                          <td className="mono num">{formatCents(entry.amount_cents)}</td>
                          <td className="mono num">{formatCents(entry.balance_after_cents)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="table-footer">
                  <span className="table-footer-totals">
                    Total debits {formatCents(entryTotals.debits)} · Total credits{" "}
                    {formatCents(entryTotals.credits)}
                  </span>
                  <span
                    className={`table-footer-status ${balanced ? "text-emerald" : "text-rose"}`}
                  >
                    <span className={`status-dot ${balanced ? "online" : "offline"}`} />
                    {balanced
                      ? "Books balanced · $0.00 difference"
                      : `Imbalance · ${formatCents(diffCents)}`}
                  </span>
                </div>
              </div>
            </>
          ) : (
            <div className="empty-state">
              Select a dispute on the left to review its progress and inspect every linked debit
              and credit entry.
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
