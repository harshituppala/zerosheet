export type DisputeStatus =
  | "OPEN"
  | "EVIDENCE_REQUESTED"
  | "UNDER_REVIEW"
  | "RESOLVED_CUSTOMER_WIN"
  | "RESOLVED_MERCHANT_WIN";

export type DisputeOutcome = "CUSTOMER_WIN" | "MERCHANT_WIN";

export interface Account {
  id: string;
  code: string;
  name: string;
  account_type: string;
  currency: string;
  balance_cents: number;
  allow_negative: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface TransactionSummary {
  id: string;
  idempotency_key: string;
  tx_type: string;
  source_account_id: string;
  source_account_name: string;
  destination_account_id: string;
  destination_account_name: string;
  amount_cents: number;
  currency: string;
  reference: string;
  status: string;
  created_at: string;
  dispute_id: string | null;
}

export interface InvariantsReport {
  verified: boolean;
  total_debits_cents: number;
  total_credits_cents: number;
  drift_cents: number;
  sum_account_balances_cents: number;
  unbalanced_transactions: number;
  mismatched_account_balances: number;
  negative_asset_accounts: number;
  duplicate_idempotency_keys: number;
  total_transactions: number;
  total_entries: number;
  unpublished_outbox_events: number;
  duplicate_blocks: number;
}

export interface LinkedLedgerEntry {
  id: string;
  transaction_id: string;
  tx_type: string;
  account_id: string;
  account_name: string;
  direction: "DEBIT" | "CREDIT";
  amount_cents: number;
  currency: string;
  balance_after_cents: number;
  created_at: string;
}

export interface Dispute {
  id: string;
  original_transaction_id: string;
  customer_account_id: string;
  customer_name: string;
  merchant_account_id: string;
  merchant_name: string;
  amount_cents: number;
  currency: string;
  reason: string;
  status: DisputeStatus;
  evidence_summary: string | null;
  resolution_note: string | null;
  hold_transaction_id: string;
  resolution_transaction_id: string | null;
  version: number;
  sla_deadline_at: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
  ledger_entries: LinkedLedgerEntry[];
}

export interface FraudAlert {
  id: string;
  account_id: string;
  account_name: string;
  transaction_id: string;
  rule_code: string;
  severity: "MEDIUM" | "HIGH" | "CRITICAL" | string;
  details: Record<string, string | number | boolean | null>;
  created_at: string;
}

export interface ChaosConfig {
  duplicate_rate: number;
  injected_latency_ms: number;
  enable_fraud_burst: boolean;
}

export interface ChaosBurstSummary {
  total_attempts: number;
  unique_posted: number;
  duplicate_blocks: number;
  failed_count: number;
  deadlocks: number;
  fraud_burst_transfers: number;
  duration_ms: number;
  throughput_tps: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  drift_cents: number;
  invariants_verified: boolean;
  total_duplicate_blocks: number;
}

export interface BurstProgress {
  completed: number;
  total: number;
  unique_posted: number;
  duplicate_blocks: number;
  deadlocks: number;
}

export interface TelemetryPoint {
  timestamp: string;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  throughput_tps: number;
  duplicate_blocks: number;
  sample_count: number;
}

export type WebSocketEnvelope =
  | {
      type: "initial_state";
      data: {
        invariants: InvariantsReport;
        telemetry_history: TelemetryPoint[];
        chaos_config: ChaosConfig;
      };
    }
  | { type: "metrics_tick"; data: TelemetryPoint }
  | { type: "invariants_update"; data: InvariantsReport }
  | { type: "burst_progress"; data: BurstProgress }
  | { type: "burst_complete"; data: ChaosBurstSummary }
  | { type: "chaos_config"; data: ChaosConfig }
  | { type: "fraud_alert"; data: FraudAlert }
  | { type: "dispute_update"; data: Dispute };
