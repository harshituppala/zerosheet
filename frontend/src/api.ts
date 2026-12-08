import type {
  Account,
  ChaosBurstSummary,
  ChaosConfig,
  Dispute,
  DisputeOutcome,
  FraudAlert,
  InvariantsReport,
  TelemetryPoint,
  TransactionSummary,
} from "./types";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const parsed = (await response.json()) as { detail?: string };
      if (parsed.detail) {
        detail = parsed.detail;
      }
    } catch {
      // Fall back to HTTP status text when response body is not JSON.
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export function fetchAccounts(): Promise<Account[]> {
  return requestJson<Account[]>("/api/v1/accounts");
}

export function fetchTransactions(limit = 40): Promise<TransactionSummary[]> {
  return requestJson<TransactionSummary[]>(`/api/v1/transactions?limit=${limit}`);
}

export function fetchInvariants(): Promise<InvariantsReport> {
  return requestJson<InvariantsReport>("/api/v1/ledger/invariants");
}

export function fetchDisputes(): Promise<Dispute[]> {
  return requestJson<Dispute[]>("/api/v1/disputes?limit=50");
}

export function fetchFraudAlerts(): Promise<FraudAlert[]> {
  return requestJson<FraudAlert[]>("/api/v1/fraud/alerts?limit=40");
}

export function fetchChaosConfig(): Promise<ChaosConfig> {
  return requestJson<ChaosConfig>("/api/v1/chaos/config");
}

export function fetchTelemetryHistory(): Promise<{ points: TelemetryPoint[] }> {
  return requestJson<{ points: TelemetryPoint[] }>("/api/v1/telemetry/history");
}

export function updateChaosConfig(patch: Partial<ChaosConfig>): Promise<ChaosConfig> {
  return requestJson<ChaosConfig>("/api/v1/chaos/config", {
    method: "POST",
    body: JSON.stringify(patch),
  });
}

export function runChaosBurst(
  totalTransfers: number,
  concurrency: number
): Promise<ChaosBurstSummary> {
  return requestJson<ChaosBurstSummary>("/api/v1/chaos/burst", {
    method: "POST",
    body: JSON.stringify({
      total_transfers: totalTransfers,
      concurrency,
    }),
  });
}

export function openDispute(
  originalTransactionId: string,
  reason: string
): Promise<Dispute> {
  return requestJson<Dispute>("/api/v1/disputes", {
    method: "POST",
    body: JSON.stringify({
      original_transaction_id: originalTransactionId,
      reason,
    }),
  });
}

export function requestDisputeEvidence(
  disputeId: string,
  expectedVersion: number
): Promise<Dispute> {
  return requestJson<Dispute>(`/api/v1/disputes/${disputeId}/request-evidence`, {
    method: "POST",
    body: JSON.stringify({ expected_version: expectedVersion }),
  });
}

export function submitDisputeEvidence(
  disputeId: string,
  evidenceSummary: string,
  expectedVersion: number
): Promise<Dispute> {
  return requestJson<Dispute>(`/api/v1/disputes/${disputeId}/submit-evidence`, {
    method: "POST",
    body: JSON.stringify({
      evidence_summary: evidenceSummary,
      expected_version: expectedVersion,
    }),
  });
}

export function resolveDispute(
  disputeId: string,
  outcome: DisputeOutcome,
  resolutionNote: string,
  expectedVersion: number
): Promise<Dispute> {
  return requestJson<Dispute>(`/api/v1/disputes/${disputeId}/resolve`, {
    method: "POST",
    body: JSON.stringify({
      outcome,
      resolution_note: resolutionNote,
      expected_version: expectedVersion,
    }),
  });
}

export function buildMetricsWebSocketUrl(): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws/metrics`;
}
