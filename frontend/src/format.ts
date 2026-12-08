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
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatMonthDay(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

export function formatRuleLabel(ruleCode: string): string {
  switch (ruleCode) {
    case "CARD_TESTING_BURST":
      return "Rapid small transfers";
    case "HIGH_VELOCITY_SPIKE":
      return "Unusual transfer spike";
    case "DUPLICATE_AMOUNT_STREAK":
      return "Repeated identical amounts";
    default:
      return ruleCode.replaceAll("_", " ").toLowerCase();
  }
}

export function formatSeverityLabel(severity: string): string {
  switch (severity.toUpperCase()) {
    case "CRITICAL":
      return "Critical";
    case "HIGH":
      return "High";
    case "MEDIUM":
      return "Medium";
    default:
      return severity;
  }
}

export function formatDisputeStatus(status: string): string {
  switch (status) {
    case "OPEN":
      return "Open";
    case "EVIDENCE_REQUESTED":
      return "Proof requested";
    case "UNDER_REVIEW":
      return "Under review";
    case "RESOLVED_CUSTOMER_WIN":
      return "Customer won";
    case "RESOLVED_MERCHANT_WIN":
      return "Merchant won";
    default:
      return status.replaceAll("_", " ");
  }
}

export function formatTxType(txType: string): string {
  switch (txType) {
    case "GENESIS_FUNDING":
      return "Initial funding";
    case "TRANSFER":
      return "Transfer";
    case "DISPUTE_HOLD":
      return "Escrow hold";
    case "DISPUTE_REVERSAL":
      return "Customer refund";
    case "DISPUTE_RELEASE":
      return "Merchant release";
    default:
      return txType.replaceAll("_", " ");
  }
}

export function formatAccountType(accountType: string): string {
  switch (accountType.toUpperCase()) {
    case "CUSTOMER":
      return "Customer";
    case "MERCHANT":
      return "Merchant";
    case "ESCROW":
      return "Escrow";
    case "CLEARING":
      return "Clearing";
    case "SYSTEM":
      return "System";
    default:
      return accountType.charAt(0).toUpperCase() + accountType.slice(1).toLowerCase();
  }
}
