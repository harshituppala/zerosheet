export function formatCents(cents: number, showSign = false): string {
  const negative = cents < 0;
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100);
  const remainder = abs % 100;
  const formattedDollars = dollars.toLocaleString("en-CA");
  const formattedCents = String(remainder).padStart(2, "0");
  const sign = negative ? "-" : showSign && cents > 0 ? "+" : "";
  return `${sign}$${formattedDollars}.${formattedCents}`;
}

export function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleTimeString("en-CA", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function formatShortDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleDateString("en-CA", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatRuleLabel(ruleCode: string): string {
  switch (ruleCode) {
    case "CARD_TESTING_BURST":
      return "Card Testing Burst";
    case "HIGH_VELOCITY_SPIKE":
      return "High Velocity Spike";
    case "DUPLICATE_AMOUNT_STREAK":
      return "Duplicate Amount Streak";
    default:
      return ruleCode.replaceAll("_", " ");
  }
}

export function formatDisputeStatus(status: string): string {
  switch (status) {
    case "OPEN":
      return "Open";
    case "EVIDENCE_REQUESTED":
      return "Evidence Requested";
    case "UNDER_REVIEW":
      return "Under Review";
    case "RESOLVED_CUSTOMER_WIN":
      return "Resolved: Customer Win";
    case "RESOLVED_MERCHANT_WIN":
      return "Resolved: Merchant Win";
    default:
      return status.replaceAll("_", " ");
  }
}

export function formatTxType(txType: string): string {
  switch (txType) {
    case "GENESIS_FUNDING":
      return "Genesis Funding";
    case "TRANSFER":
      return "Transfer";
    case "DISPUTE_HOLD":
      return "Escrow Hold";
    case "DISPUTE_REVERSAL":
      return "Customer Reversal";
    case "DISPUTE_RELEASE":
      return "Merchant Release";
    default:
      return txType.replaceAll("_", " ");
  }
}
