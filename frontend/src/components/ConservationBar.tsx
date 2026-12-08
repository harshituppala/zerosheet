import { useMemo } from "react";
import type { Account, InvariantsReport } from "../types";
import { formatCents } from "../format";

interface ConservationBarProps {
  invariants: InvariantsReport | null;
  accounts: Account[];
}

export function ConservationBar({ invariants, accounts }: ConservationBarProps) {
  const verified = invariants?.verified ?? true;
  const driftCents = invariants?.drift_cents ?? 0;

  const pools = useMemo(() => {
    let customers = 0;
    let merchants = 0;
    let escrow = 0;
    let clearing = 0;
    let customerCount = 0;
    let merchantCount = 0;

    for (const acct of accounts) {
      if (acct.account_type === "ESCROW" || acct.code.startsWith("escrow:")) {
        escrow += acct.balance_cents;
      } else if (acct.account_type === "LIABILITY" || acct.code.startsWith("clearing:")) {
        clearing += acct.balance_cents;
      } else if (acct.code.startsWith("merchant:")) {
        merchants += acct.balance_cents;
        merchantCount += 1;
      } else {
        customers += acct.balance_cents;
        customerCount += 1;
      }
    }

    const netSum = customers + merchants + escrow + clearing;
    return {
      customers,
      merchants,
      escrow,
      clearing,
      customerCount,
      merchantCount,
      netSum,
    };
  }, [accounts]);

  const netBalanced = pools.netSum === 0;

  return (
    <div className="balance-proof-card" aria-label="Live balance sheet proof and account flow">
      <div className="proof-top-row">
        <span className="proof-eyebrow">Live balance sheet equation</span>
        <span className={`stage-pill ${verified ? "stage-pill-emerald" : "stage-pill-rose"}`}>
          <span className={`status-dot ${verified ? "online" : "error"}`} />
          {verified ? `Balanced · ${formatCents(driftCents)} drift` : `Drift ${formatCents(driftCents)}`}
        </span>
      </div>

      <div className="equation-row">
        <div className="equation-side">
          <span className="equation-label">Total debits</span>
          <span className="equation-value mono">
            {invariants ? formatCents(invariants.total_debits_cents) : "$0.00"}
          </span>
        </div>

        <span className="equation-operator" aria-hidden="true">
          =
        </span>

        <div className="equation-side equation-side-right">
          <span className="equation-label">Total credits</span>
          <span className="equation-value mono">
            {invariants ? formatCents(invariants.total_credits_cents) : "$0.00"}
          </span>
        </div>
      </div>

      <div className="proof-stats-row">
        <span className="proof-stat">
          <strong className="mono">
            {invariants ? invariants.duplicate_blocks.toLocaleString() : "0"}
          </strong>{" "}
          duplicates stopped
        </span>
        <span className="proof-sep" aria-hidden="true">
          ·
        </span>
        <span className="proof-stat">
          <strong className="mono">
            {invariants ? invariants.total_transactions.toLocaleString() : "0"}
          </strong>{" "}
          settled
        </span>
        <span className="proof-sep" aria-hidden="true">
          ·
        </span>
        <span className="proof-stat">
          <strong className="mono">
            {invariants ? invariants.total_entries.toLocaleString() : "0"}
          </strong>{" "}
          entries
        </span>
      </div>

      <div className="pool-flow-section">
        <div className="pool-flow-head">
          <span className="pool-flow-label">Live account pools</span>
          <span className="pool-flow-net mono">
            Net sum{" "}
            <strong className={netBalanced ? "pool-net-ok" : "pool-net-err"}>
              {formatCents(pools.netSum)}
            </strong>
          </span>
        </div>

        <div className="pool-flow-strip" role="list" aria-label="Balance sheet pool flow">
          <div className="pool-node" role="listitem">
            <span className="pool-node-label">Customers</span>
            <span className="pool-node-value mono">{formatCents(pools.customers)}</span>
            <span className="pool-node-sub">{pools.customerCount} asset accts</span>
          </div>

          <span className="pool-connector" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
              <path
                d="M2.5 7H11.5M11.5 7L8.5 4M11.5 7L8.5 10"
                stroke="currentColor"
                strokeWidth="1.25"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>

          <div className="pool-node" role="listitem">
            <span className="pool-node-label">Merchants</span>
            <span className="pool-node-value mono">{formatCents(pools.merchants)}</span>
            <span className="pool-node-sub">{pools.merchantCount} asset accts</span>
          </div>

          <span className="pool-connector" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
              <path
                d="M2.5 7H11.5M11.5 7L8.5 4M11.5 7L8.5 10"
                stroke="currentColor"
                strokeWidth="1.25"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>

          <div className="pool-node pool-node-escrow" role="listitem">
            <span className="pool-node-label">Escrow Hold</span>
            <span className="pool-node-value mono">{formatCents(pools.escrow)}</span>
            <span className="pool-node-sub">Dispute hold</span>
          </div>

          <span className="pool-connector" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
              <path
                d="M2 7H12M4.5 4.5L2 7L4.5 9.5M9.5 4.5L12 7L9.5 9.5"
                stroke="currentColor"
                strokeWidth="1.25"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>

          <div className="pool-node pool-node-clearing" role="listitem">
            <span className="pool-node-label">Clearing Reserve</span>
            <span className="pool-node-value mono">{formatCents(pools.clearing)}</span>
            <span className="pool-node-sub">Liability offset</span>
          </div>
        </div>
      </div>
    </div>
  );
}
