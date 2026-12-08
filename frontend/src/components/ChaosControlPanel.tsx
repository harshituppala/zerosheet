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

const VOLUME_OPTIONS = [100, 200, 300] as const;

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
  const duplicateActive = duplicatePercent > 0;
  const latencyActive = config.injected_latency_ms > 0;
  const progressPct =
    progress && progress.total > 0
      ? Math.min(100, Math.round((progress.completed / progress.total) * 100))
      : 0;

  return (
    <section
      id="stress-simulator"
      className="panel panel-floating"
      aria-label="Reliability and stress simulator"
    >
      <div className="panel-header">
        <div>
          <h2 className="panel-title">Reliability and stress simulator</h2>
          <p className="panel-subtitle">
            Send a batch of live concurrent payments to test duplicate protection, slow network
            recovery, and fraud detection.
          </p>
        </div>
      </div>

      <div className="sim-grid">
        <div className="sim-cell">
          <div className="sim-toggle-head">
            <div>
              <div className="sim-label">Simulate duplicate retries</div>
              <div className="sim-desc">
                {duplicateActive
                  ? `Replays ${duplicatePercent}% of payments with the same key to verify zero double charges.`
                  : "Replays repeated payment requests with the same key to verify zero double charges."}
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={duplicateActive}
              aria-label="Toggle duplicate payment retries"
              className={`switch ${duplicateActive ? "on" : ""}`}
              onClick={() =>
                void onUpdateConfig({ duplicate_rate: duplicateActive ? 0.0 : 0.35 })
              }
            >
              <span className="switch-knob" />
            </button>
          </div>
          <div className="slider-row">
            <input
              type="range"
              className="range-slider"
              min={0}
              max={50}
              step={5}
              value={duplicatePercent}
              aria-label="Duplicate retry percentage"
              onChange={(event) =>
                void onUpdateConfig({ duplicate_rate: Number(event.target.value) / 100 })
              }
            />
            <span className="slider-readout">{duplicatePercent}%</span>
          </div>
        </div>

        <div className="sim-cell">
          <div className="sim-toggle-head">
            <div>
              <div className="sim-label">Add network delay</div>
              <div className="sim-desc">
                {latencyActive
                  ? `Adds ${config.injected_latency_ms} ms delay per request to measure confirmation tail latency.`
                  : "Injects artificial latency to test how payment times behave under slow connections."}
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={latencyActive}
              aria-label="Toggle artificial network delay"
              className={`switch ${latencyActive ? "on" : ""}`}
              onClick={() =>
                void onUpdateConfig({
                  injected_latency_ms: latencyActive ? 0 : 400,
                })
              }
            >
              <span className="switch-knob" />
            </button>
          </div>
          <div className="slider-row">
            <input
              type="range"
              className="range-slider"
              min={0}
              max={800}
              step={50}
              value={config.injected_latency_ms}
              aria-label="Injected network delay in milliseconds"
              onChange={(event) =>
                void onUpdateConfig({ injected_latency_ms: Number(event.target.value) })
              }
            />
            <span className="slider-readout">{config.injected_latency_ms} ms</span>
          </div>
        </div>

        <div className="sim-cell">
          <div className="sim-toggle-head">
            <div>
              <div className="sim-label">Simulate suspicious spending</div>
              <div className="sim-desc">
                {config.enable_fraud_burst
                  ? "Fires rapid small purchases to trigger real time fraud velocity alerts."
                  : "Triggers rapid small transfers to test real time fraud alerts."}
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={config.enable_fraud_burst}
              aria-label="Toggle suspicious spending simulation"
              className={`switch ${config.enable_fraud_burst ? "on" : ""}`}
              onClick={() =>
                void onUpdateConfig({ enable_fraud_burst: !config.enable_fraud_burst })
              }
            >
              <span className="switch-knob" />
            </button>
          </div>
          <div className="sim-meta-note">
            Checks rapid small purchases, velocity spikes, and repeated amounts.
          </div>
        </div>

        <div className="sim-exec-cell">
          <div className="segmented-wrap">
            <span className="segmented-label">Payments to send</span>
            <div className="segmented" role="group" aria-label="Stress test batch size">
              {VOLUME_OPTIONS.map((opt) => (
                <button
                  key={opt}
                  type="button"
                  className={`segmented-btn ${volume === opt ? "active" : ""}`}
                  onClick={() => setVolume(opt)}
                >
                  {opt}
                </button>
              ))}
            </div>
          </div>

          <button
            type="button"
            className="btn btn-primary btn-full"
            disabled={running}
            onClick={() => void onRunBurst(volume, 24)}
          >
            {running
              ? `Running (${progress?.completed ?? 0}/${progress?.total ?? volume})...`
              : "Run live stress test"}
          </button>
        </div>
      </div>

      {running && progress ? (
        <div
          className="progress-track"
          role="progressbar"
          aria-valuenow={progressPct}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div className="progress-fill" style={{ width: `${progressPct}%` }} />
        </div>
      ) : null}

      {lastSummary ? (
        <div className="sim-summary">
          <span className="sim-summary-label">Last run</span>
          <span className="sim-summary-item">
            <strong>{lastSummary.unique_posted}</strong> posted
          </span>
          <span className="sim-summary-sep" aria-hidden="true">
            ·
          </span>
          <span className="sim-summary-item">
            <strong>{lastSummary.duplicate_blocks}</strong> duplicates stopped
          </span>
          <span className="sim-summary-sep" aria-hidden="true">
            ·
          </span>
          <span className="sim-summary-item">
            <strong>{lastSummary.deadlocks}</strong> deadlocks
          </span>
          <span className="sim-summary-sep" aria-hidden="true">
            ·
          </span>
          <span className="sim-summary-item">
            <strong>{lastSummary.throughput_tps}</strong> tx/s
          </span>
          <span className="sim-summary-sep" aria-hidden="true">
            ·
          </span>
          <span className="sim-summary-item">
            p50 {lastSummary.p50_ms}ms / p95 {lastSummary.p95_ms}ms / p99 {lastSummary.p99_ms}ms
          </span>
          <span className="sim-summary-sep" aria-hidden="true">
            ·
          </span>
          <span
            className={`sim-summary-item ${
              lastSummary.invariants_verified ? "text-emerald" : "text-rose"
            }`}
          >
            {formatCents(lastSummary.drift_cents)} drift
          </span>
        </div>
      ) : null}
    </section>
  );
}
