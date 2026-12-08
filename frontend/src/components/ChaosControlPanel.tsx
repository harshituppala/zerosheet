import { useState } from "react";
import type { BurstProgress, ChaosBurstSummary, ChaosConfig } from "../types";
import { formatCents } from "../format";

interface ChaosControlPanelProps {
  config: ChaosConfig;
  running: boolean;
  progress: BurstProgress | null;
  lastSummary: ChaosBurstSummary | null;
  onUpdateConfig: (patch: Partial<ChaosConfig>) => Promise<void>;
  onRunBurst: (totalTransfers: number, concurrency: number) => Promise<void>;
}

const VOLUME_OPTIONS = [120, 200, 300] as const;

export function ChaosControlPanel({
  config,
  running,
  progress,
  lastSummary,
  onUpdateConfig,
  onRunBurst,
}: ChaosControlPanelProps) {
  const [volume, setVolume] = useState<number>(200);

  const duplicatePercent = Math.round(config.duplicate_rate * 100);
  const progressPct =
    progress && progress.total > 0
      ? Math.min(100, Math.round((progress.completed / progress.total) * 100))
      : 0;

  return (
    <section className="card" aria-label="Chaos Fault Injection Controls">
      <div className="card-header">
        <div>
          <h2 className="card-title">Chaos Fault Injection &amp; Concurrency Burst</h2>
          <p className="card-subtitle">
            Inject duplicate webhook replays, network latency, and card testing bursts against live
            PostgreSQL row locks and idempotency guards.
          </p>
        </div>
        <span className="badge badge-cyan">INTERACTIVE FAULT INJECTION</span>
      </div>

      <div className="chaos-grid">
        <div className={`chaos-control-box ${duplicatePercent > 0 ? "active" : ""}`}>
          <div className="control-top">
            <div>
              <div className="control-label">Inject 35% Duplicate Webhooks</div>
              <div className="control-desc">
                Replays identical Idempotency-Key payloads concurrently during bursts.
              </div>
            </div>
            <button
              type="button"
              className={`toggle-btn ${duplicatePercent > 0 ? "on" : ""}`}
              onClick={() =>
                void onUpdateConfig({ duplicate_rate: duplicatePercent > 0 ? 0.0 : 0.35 })
              }
            >
              {duplicatePercent > 0 ? "ON" : "OFF"}
            </button>
          </div>
          <div className="slider-row">
            <input
              type="range"
              min={0}
              max={50}
              step={5}
              value={duplicatePercent}
              aria-label="Duplicate webhook rate percentage"
              onChange={(event) =>
                void onUpdateConfig({ duplicate_rate: Number(event.target.value) / 100 })
              }
            />
            <span className="slider-value">{duplicatePercent}%</span>
          </div>
        </div>

        <div className={`chaos-control-box ${config.injected_latency_ms > 0 ? "active" : ""}`}>
          <div className="control-top">
            <div>
              <div className="control-label">Inject 400ms Latency &amp; Retries</div>
              <div className="control-desc">
                Adds bounded async jitter to expose tail p95 and p99 latency spikes.
              </div>
            </div>
            <button
              type="button"
              className={`toggle-btn ${config.injected_latency_ms > 0 ? "on" : ""}`}
              onClick={() =>
                void onUpdateConfig({
                  injected_latency_ms: config.injected_latency_ms > 0 ? 0 : 400,
                })
              }
            >
              {config.injected_latency_ms > 0 ? "ON" : "OFF"}
            </button>
          </div>
          <div className="slider-row">
            <input
              type="range"
              min={0}
              max={800}
              step={50}
              value={config.injected_latency_ms}
              aria-label="Injected latency milliseconds"
              onChange={(event) =>
                void onUpdateConfig({ injected_latency_ms: Number(event.target.value) })
              }
            />
            <span className="slider-value">{config.injected_latency_ms}ms</span>
          </div>
        </div>

        <div className={`chaos-control-box ${config.enable_fraud_burst ? "active" : ""}`}>
          <div className="control-top">
            <div>
              <div className="control-label">Trigger Card Testing Fraud Burst</div>
              <div className="control-desc">
                Fires rapid small value transfers from Nadia Patel through the outbox worker.
              </div>
            </div>
            <button
              type="button"
              className={`toggle-btn ${config.enable_fraud_burst ? "on" : ""}`}
              onClick={() =>
                void onUpdateConfig({ enable_fraud_burst: !config.enable_fraud_burst })
              }
            >
              {config.enable_fraud_burst ? "ON" : "OFF"}
            </button>
          </div>
          <div className="metric-meta">
            Rules: Card Testing, High Velocity, Duplicate Amount
          </div>
        </div>

        <div className="burst-action-box">
          <div className="volume-row">
            <span>Burst Volume</span>
            <div className="volume-pills">
              {VOLUME_OPTIONS.map((opt) => (
                <button
                  key={opt}
                  type="button"
                  className={`pill-btn ${volume === opt ? "active" : ""}`}
                  onClick={() => setVolume(opt)}
                >
                  {opt} tx
                </button>
              ))}
            </div>
          </div>

          <button
            type="button"
            className="btn btn-primary"
            disabled={running}
            onClick={() => void onRunBurst(volume, 24)}
          >
            {running
              ? `Running Burst (${progress?.completed ?? 0}/${progress?.total ?? volume})...`
              : "Run Concurrent Stress Burst"}
          </button>
        </div>
      </div>

      {running && progress ? (
        <div className="progress-track" role="progressbar" aria-valuenow={progressPct}>
          <div className="progress-fill" style={{ width: `${progressPct}%` }} />
        </div>
      ) : null}

      {lastSummary ? (
        <div className="burst-summary-strip">
          <div className="burst-stat">
            <span className="burst-stat-key">Posted:</span>
            <span className="burst-stat-val text-emerald">{lastSummary.unique_posted}</span>
          </div>
          <div className="burst-stat">
            <span className="burst-stat-key">Blocked Replays:</span>
            <span className="burst-stat-val text-cyan">{lastSummary.duplicate_blocks}</span>
          </div>
          <div className="burst-stat">
            <span className="burst-stat-key">Deadlocks:</span>
            <span className="burst-stat-val text-emerald">{lastSummary.deadlocks}</span>
          </div>
          <div className="burst-stat">
            <span className="burst-stat-key">Throughput:</span>
            <span className="burst-stat-val">{lastSummary.throughput_tps} tx/s</span>
          </div>
          <div className="burst-stat">
            <span className="burst-stat-key">p50 / p95 / p99:</span>
            <span className="burst-stat-val">
              {lastSummary.p50_ms} / {lastSummary.p95_ms} / {lastSummary.p99_ms} ms
            </span>
          </div>
          <div className="burst-stat">
            <span className="burst-stat-key">Post Burst Drift:</span>
            <span
              className={`burst-stat-val ${
                lastSummary.invariants_verified ? "text-emerald" : "text-rose"
              }`}
            >
              {formatCents(lastSummary.drift_cents)}
            </span>
          </div>
        </div>
      ) : null}
    </section>
  );
}
