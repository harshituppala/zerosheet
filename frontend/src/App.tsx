import { useCallback, useEffect, useRef, useState } from "react";
import {
  buildMetricsWebSocketUrl,
  fetchAccounts,
  fetchChaosConfig,
  fetchDisputes,
  fetchFraudAlerts,
  fetchInvariants,
  fetchTelemetryHistory,
  fetchTransactions,
  openDispute,
  requestDisputeEvidence,
  resolveDispute,
  runChaosBurst,
  submitDisputeEvidence,
  updateChaosConfig,
} from "./api";
import { AccountsPanel } from "./components/AccountsPanel";
import { ChaosControlPanel } from "./components/ChaosControlPanel";
import { ConservationBar } from "./components/ConservationBar";
import { DisputeWorkbench } from "./components/DisputeWorkbench";
import { FraudFeed } from "./components/FraudFeed";
import { TelemetryChart } from "./components/TelemetryChart";
import { formatCents } from "./format";
import type {
  Account,
  BurstProgress,
  ChaosBurstSummary,
  ChaosConfig,
  Dispute,
  DisputeOutcome,
  FraudAlert,
  InvariantsReport,
  TelemetryPoint,
  TransactionSummary,
  WebSocketEnvelope,
} from "./types";

export function App() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [transactions, setTransactions] = useState<TransactionSummary[]>([]);
  const [invariants, setInvariants] = useState<InvariantsReport | null>(null);
  const [disputes, setDisputes] = useState<Dispute[]>([]);
  const [fraudAlerts, setFraudAlerts] = useState<FraudAlert[]>([]);
  const [telemetry, setTelemetry] = useState<TelemetryPoint[]>([]);
  const [chaosConfig, setChaosConfig] = useState<ChaosConfig>({
    duplicate_rate: 0.0,
    injected_latency_ms: 0,
    enable_fraud_burst: false,
  });
  const [burstRunning, setBurstRunning] = useState<boolean>(false);
  const [burstProgress, setBurstProgress] = useState<BurstProgress | null>(null);
  const [lastBurstSummary, setLastBurstSummary] = useState<ChaosBurstSummary | null>(null);
  const [disputeBusy, setDisputeBusy] = useState<boolean>(false);
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const reconnectTimer = useRef<number | null>(null);

  const refreshCoreData = useCallback(async () => {
    try {
      const [acctData, txData, invData, dispData, alertData, cfgData, histData] =
        await Promise.all([
          fetchAccounts(),
          fetchTransactions(50),
          fetchInvariants(),
          fetchDisputes(),
          fetchFraudAlerts(),
          fetchChaosConfig(),
          fetchTelemetryHistory(),
        ]);
      setAccounts(acctData);
      setTransactions(txData);
      setInvariants(invData);
      setDisputes(dispData);
      setFraudAlerts(alertData);
      setChaosConfig(cfgData);
      setTelemetry(histData.points);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to load ledger state");
    }
  }, []);

  useEffect(() => {
    void refreshCoreData();
  }, [refreshCoreData]);

  useEffect(() => {
    let activeSocket: WebSocket | null = null;
    let unmounted = false;

    const connect = () => {
      if (unmounted) {
        return;
      }
      const ws = new WebSocket(buildMetricsWebSocketUrl());
      activeSocket = ws;

      ws.onopen = () => {
        setWsConnected(true);
      };

      ws.onmessage = (event) => {
        try {
          const envelope = JSON.parse(String(event.data)) as WebSocketEnvelope;
          switch (envelope.type) {
            case "initial_state":
              setInvariants(envelope.data.invariants);
              setTelemetry(envelope.data.telemetry_history);
              setChaosConfig(envelope.data.chaos_config);
              break;
            case "metrics_tick":
              setTelemetry((prev) => [...prev.slice(-59), envelope.data]);
              break;
            case "invariants_update":
              setInvariants(envelope.data);
              break;
            case "burst_progress":
              setBurstProgress(envelope.data);
              break;
            case "burst_complete":
              setLastBurstSummary(envelope.data);
              setBurstRunning(false);
              setBurstProgress(null);
              void Promise.all([fetchAccounts(), fetchTransactions(50), fetchFraudAlerts()]).then(
                ([acctData, txData, alertData]) => {
                  setAccounts(acctData);
                  setTransactions(txData);
                  setFraudAlerts(alertData);
                }
              );
              break;
            case "chaos_config":
              setChaosConfig(envelope.data);
              break;
            case "fraud_alert":
              setFraudAlerts((prev) => {
                if (prev.some((a) => a.id === envelope.data.id)) {
                  return prev;
                }
                return [envelope.data, ...prev].slice(0, 40);
              });
              break;
            case "dispute_update":
              setDisputes((prev) => {
                const idx = prev.findIndex((d) => d.id === envelope.data.id);
                if (idx === -1) {
                  return [envelope.data, ...prev];
                }
                const next = [...prev];
                next[idx] = envelope.data;
                return next;
              });
              break;
          }
        } catch {
          // Ignore malformed telemetry frames.
        }
      };

      ws.onclose = () => {
        setWsConnected(false);
        if (!unmounted) {
          reconnectTimer.current = window.setTimeout(connect, 2000);
        }
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    connect();

    return () => {
      unmounted = true;
      if (reconnectTimer.current !== null) {
        window.clearTimeout(reconnectTimer.current);
      }
      activeSocket?.close();
    };
  }, []);

  const handleUpdateChaosConfig = async (patch: Partial<ChaosConfig>) => {
    setErrorMessage(null);
    try {
      const updated = await updateChaosConfig(patch);
      setChaosConfig(updated);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to update simulator settings");
    }
  };

  const handleRunBurst = async (totalTransfers: number, concurrency: number) => {
    setErrorMessage(null);
    setBurstRunning(true);
    setBurstProgress({
      completed: 0,
      total: totalTransfers,
      unique_posted: 0,
      duplicate_blocks: 0,
      deadlocks: 0,
    });
    try {
      const summary = await runChaosBurst(totalTransfers, concurrency);
      setLastBurstSummary(summary);
      const [acctData, txData, invData, alertData] = await Promise.all([
        fetchAccounts(),
        fetchTransactions(50),
        fetchInvariants(),
        fetchFraudAlerts(),
      ]);
      setAccounts(acctData);
      setTransactions(txData);
      setInvariants(invData);
      setFraudAlerts(alertData);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Stress test failed");
    } finally {
      setBurstRunning(false);
      setBurstProgress(null);
    }
  };

  const syncAfterDisputeMutation = async (updated: Dispute) => {
    setDisputes((prev) => {
      const idx = prev.findIndex((d) => d.id === updated.id);
      if (idx === -1) {
        return [updated, ...prev];
      }
      const next = [...prev];
      next[idx] = updated;
      return next;
    });
    const [acctData, txData, invData] = await Promise.all([
      fetchAccounts(),
      fetchTransactions(50),
      fetchInvariants(),
    ]);
    setAccounts(acctData);
    setTransactions(txData);
    setInvariants(invData);
  };

  const handleOpenDispute = async (transactionId: string, reason: string) => {
    setErrorMessage(null);
    setDisputeBusy(true);
    try {
      const created = await openDispute(transactionId, reason);
      await syncAfterDisputeMutation(created);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to open dispute");
    } finally {
      setDisputeBusy(false);
    }
  };

  const handleRequestEvidence = async (dispute: Dispute) => {
    setErrorMessage(null);
    setDisputeBusy(true);
    try {
      const updated = await requestDisputeEvidence(dispute.id, dispute.version);
      await syncAfterDisputeMutation(updated);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to request merchant proof");
    } finally {
      setDisputeBusy(false);
    }
  };

  const handleSubmitEvidence = async (dispute: Dispute, summary: string) => {
    setErrorMessage(null);
    setDisputeBusy(true);
    try {
      const updated = await submitDisputeEvidence(dispute.id, summary, dispute.version);
      await syncAfterDisputeMutation(updated);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to submit merchant proof");
    } finally {
      setDisputeBusy(false);
    }
  };

  const handleResolveDispute = async (
    dispute: Dispute,
    outcome: DisputeOutcome,
    note: string
  ) => {
    setErrorMessage(null);
    setDisputeBusy(true);
    try {
      const updated = await resolveDispute(dispute.id, outcome, note, dispute.version);
      await syncAfterDisputeMutation(updated);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to settle dispute");
    } finally {
      setDisputeBusy(false);
    }
  };

  const driftVerified = invariants?.verified ?? true;
  const driftFormatted = invariants ? formatCents(invariants.drift_cents) : "$0.00";

  return (
    <div className="app-shell">
      <div className="editorial-stage">
        <header className="stage-topbar">
          <div className="stage-topbar-inner">
            <div className="brand-row">
              <span className="brand-logo" aria-hidden="true">
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                  <rect
                    x="1.75"
                    y="2.25"
                    width="12.5"
                    height="11.5"
                    rx="1.75"
                    stroke="currentColor"
                    strokeWidth="1.25"
                  />
                  <line
                    x1="8"
                    y1="2.25"
                    x2="8"
                    y2="13.75"
                    stroke="currentColor"
                    strokeWidth="1.25"
                  />
                  <line
                    x1="3.75"
                    y1="6"
                    x2="6.25"
                    y2="6"
                    stroke="currentColor"
                    strokeWidth="1.25"
                    strokeLinecap="round"
                  />
                  <line
                    x1="9.75"
                    y1="6"
                    x2="12.25"
                    y2="6"
                    stroke="currentColor"
                    strokeWidth="1.25"
                    strokeLinecap="round"
                  />
                  <line
                    x1="3.75"
                    y1="9.5"
                    x2="6.25"
                    y2="9.5"
                    stroke="currentColor"
                    strokeWidth="1.25"
                    strokeLinecap="round"
                    opacity="0.6"
                  />
                  <line
                    x1="9.75"
                    y1="9.5"
                    x2="12.25"
                    y2="9.5"
                    stroke="currentColor"
                    strokeWidth="1.25"
                    strokeLinecap="round"
                    opacity="0.6"
                  />
                </svg>
              </span>
              <span className="brand-name">ZeroSheet</span>
              <span className="brand-slash" aria-hidden="true">
                /
              </span>
              <span className="brand-context">Double entry payment ledger</span>
            </div>

            <div className="topbar-actions">
              <span className="stream-indicator">
                <span className={`status-dot ${wsConnected ? "online" : "offline"}`} />
                {wsConnected ? "Live updates" : "Reconnecting"}
              </span>
              <span className={`stage-pill ${driftVerified ? "stage-pill-emerald" : "stage-pill-rose"}`}>
                Drift {driftFormatted} · {driftVerified ? "Balanced" : "Check failed"}
              </span>
              <button
                type="button"
                className="btn-stage-ghost"
                onClick={() => void refreshCoreData()}
              >
                Refresh
              </button>
            </div>
          </div>
        </header>

        <section className="stage-hero" aria-label="ZeroSheet overview and live balance sheet">
          <div className="stage-hero-grid">
            <div className="stage-hero-copy">
              <h1 className="hero-headline">A balance sheet ledger that never loses a cent.</h1>
              <p className="hero-description">
                Just like an accounting balance sheet where every debit must match a credit,
                ZeroSheet requires every dollar moving between customers, merchants, and escrow
                accounts to net out to zero drift. Even when hundreds of payments hit at once or
                duplicate requests retry, it stops double charges, flags suspicious rapid spending
                in real time, and lets reviewers settle disputes step by step.
              </p>
              <nav className="hero-jump-links" aria-label="Interactive walkthrough">
                <a className="hero-jump-link" href="#stress-simulator">
                  <span className="hero-jump-num">1</span>
                  <span>Run a stress test</span>
                </a>
                <a className="hero-jump-link" href="#fraud-alerts">
                  <span className="hero-jump-num">2</span>
                  <span>Watch fraud alerts</span>
                </a>
                <a className="hero-jump-link" href="#dispute-workbench">
                  <span className="hero-jump-num">3</span>
                  <span>Settle a dispute</span>
                </a>
              </nav>
            </div>

            <ConservationBar invariants={invariants} accounts={accounts} />
          </div>
        </section>
      </div>

      <main className="workspace-container">
        {errorMessage ? (
          <div className="error-banner" role="alert">
            <span>{errorMessage}</span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setErrorMessage(null)}
            >
              Dismiss
            </button>
          </div>
        ) : null}

        <ChaosControlPanel
          config={chaosConfig}
          running={burstRunning}
          progress={burstProgress}
          lastSummary={lastBurstSummary}
          onUpdateConfig={handleUpdateChaosConfig}
          onRunBurst={handleRunBurst}
        />

        <div className="observability-grid">
          <TelemetryChart points={telemetry} />
          <FraudFeed alerts={fraudAlerts} />
        </div>

        <DisputeWorkbench
          transactions={transactions}
          disputes={disputes}
          busy={disputeBusy}
          onOpenDispute={handleOpenDispute}
          onRequestEvidence={handleRequestEvidence}
          onSubmitEvidence={handleSubmitEvidence}
          onResolveDispute={handleResolveDispute}
        />

        <AccountsPanel accounts={accounts} />
      </main>
    </div>
  );
}

export default App;
