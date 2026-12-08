import type { Account } from "../types";
import { formatCents } from "../format";

interface AccountsPanelProps {
  accounts: Account[];
}

export function AccountsPanel({ accounts }: AccountsPanelProps) {
  return (
    <section className="card" aria-label="Account Balances">
      <div className="card-header">
        <div>
          <h2 className="card-title">Live Account Balances</h2>
          <p className="card-subtitle">
            Integer minor unit balances across Atlantic Canadian customers, merchants, escrow, and
            clearing accounts.
          </p>
        </div>
        <span className="badge badge-slate">{accounts.length} ACCOUNTS</span>
      </div>

      <div className="accounts-grid">
        {accounts.map((acct) => (
          <div key={acct.id} className="account-chip">
            <div className="account-chip-top">
              <span className="account-name">{acct.name}</span>
              <span className="badge badge-slate">{acct.account_type}</span>
            </div>
            <div
              className={`account-balance ${
                acct.balance_cents < 0 ? "text-amber" : "text-primary"
              }`}
            >
              {formatCents(acct.balance_cents)}
            </div>
            <div className="account-code">
              {acct.code} | v{acct.version}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
