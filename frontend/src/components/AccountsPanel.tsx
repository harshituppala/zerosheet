import { useMemo } from "react";
import type { Account } from "../types";
import { formatCents } from "../format";

interface AccountsPanelProps {
  accounts: Account[];
}

function accountTypeBadge(accountType: string): { label: string; className: string } {
  switch (accountType.toUpperCase()) {
    case "ESCROW":
      return { label: "HOLD", className: "acct-tag acct-tag-hold" };
    case "LIABILITY":
      return { label: "LIABILITY", className: "acct-tag acct-tag-liability" };
    default:
      return { label: "ASSET", className: "acct-tag acct-tag-asset" };
  }
}

export function AccountsPanel({ accounts }: AccountsPanelProps) {
  const totalAssetCents = useMemo(
    () =>
      accounts
        .filter((a) => a.account_type.toUpperCase() === "ASSET" && a.balance_cents > 0)
        .reduce((sum, a) => sum + a.balance_cents, 0),
    [accounts]
  );

  return (
    <section className="panel" aria-label="Account balances">
      <div className="panel-header panel-header-center">
        <div>
          <h2 className="panel-title">Account balances</h2>
          <p className="panel-subtitle">
            Live balances tracked in integer cents across customers, merchants, escrow, and bank
            clearing accounts.
          </p>
        </div>
        <span className="count-pill mono">{accounts.length} accounts</span>
      </div>

      <div className="accounts-grid">
        {accounts.map((acct) => {
          const badge = accountTypeBadge(acct.account_type);
          const typeUpper = acct.account_type.toUpperCase();
          const isAsset = typeUpper === "ASSET";
          const isEscrow = typeUpper === "ESCROW";
          const isLiability = typeUpper === "LIABILITY";

          const sharePct =
            totalAssetCents > 0 && acct.balance_cents > 0
              ? Math.min(100, (acct.balance_cents / totalAssetCents) * 100)
              : 0;

          const barWidth = isLiability
            ? 100
            : isEscrow
              ? acct.balance_cents > 0
                ? Math.max(4, Math.min(100, sharePct * 8))
                : 0
              : Math.max(sharePct > 0 ? 2 : 0, sharePct);

          const shareCaption = isAsset
            ? `${sharePct.toFixed(1)}% share`
            : isEscrow
              ? acct.balance_cents > 0
                ? "Dispute hold"
                : "No active hold"
              : "Reserve offset";

          return (
            <div key={acct.id} className="account-cell">
              <div className="account-top">
                <span className="account-name">{acct.name}</span>
                <span className={badge.className}>{badge.label}</span>
              </div>

              <div
                className={`account-balance ${acct.balance_cents < 0 ? "text-amber" : ""}`}
              >
                {formatCents(acct.balance_cents)}
              </div>

              <div className="account-bar-wrap">
                <div className="account-bar-track" aria-hidden="true">
                  <div
                    className={`account-bar-fill ${
                      isLiability ? "liability" : isEscrow ? "escrow" : "asset"
                    }`}
                    style={{ width: `${barWidth.toFixed(1)}%` }}
                  />
                </div>
                <div className="account-foot-row">
                  <span className="account-code" title={`${acct.code} · v${acct.version}`}>
                    <span className="account-code-slug">{acct.code}</span>
                    <span className="account-code-version">· v{acct.version}</span>
                  </span>
                  <span className="account-share">{shareCaption}</span>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
