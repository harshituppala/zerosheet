import type { TelemetryPoint } from "../types";
import { formatTime } from "../format";

interface TelemetryChartProps {
  points: TelemetryPoint[];
}

const CHART_WIDTH = 680;
const CHART_HEIGHT = 210;
const PAD_LEFT = 46;
const PAD_RIGHT = 16;
const PAD_TOP = 16;
const PAD_BOTTOM = 28;

function buildPolyline(
  values: number[],
  maxVal: number,
  plotWidth: number,
  plotHeight: number
): string {
  if (values.length === 0) {
    return "";
  }
  if (values.length === 1) {
    const y = PAD_TOP + plotHeight - (values[0] / maxVal) * plotHeight;
    return `${PAD_LEFT},${y.toFixed(1)} ${(PAD_LEFT + plotWidth).toFixed(1)},${y.toFixed(1)}`;
  }
  const stepX = plotWidth / (values.length - 1);
  return values
    .map((val, idx) => {
      const x = PAD_LEFT + idx * stepX;
      const clamped = Math.max(0, val);
      const y = PAD_TOP + plotHeight - (clamped / maxVal) * plotHeight;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

export function TelemetryChart({ points }: TelemetryChartProps) {
  const latest = points.length > 0 ? points[points.length - 1] : null;
  const plotWidth = CHART_WIDTH - PAD_LEFT - PAD_RIGHT;
  const plotHeight = CHART_HEIGHT - PAD_TOP - PAD_BOTTOM;

  const p50Values = points.map((p) => p.p50_ms);
  const p95Values = points.map((p) => p.p95_ms);
  const p99Values = points.map((p) => p.p99_ms);
  const tpsValues = points.map((p) => p.throughput_tps);

  const maxLatency = Math.max(25, ...p99Values, ...p95Values, ...p50Values) * 1.15;
  const maxTps = Math.max(20, ...tpsValues) * 1.2;

  const yTicks = [0, 0.25, 0.5, 0.75, 1];
  const barWidth =
    points.length > 0 ? Math.max(4, Math.min(12, plotWidth / Math.max(points.length, 10) - 2)) : 6;

  return (
    <section className="card" aria-label="Real Time Latency and Throughput">
      <div className="card-header">
        <div>
          <h2 className="card-title">Real Time Latency &amp; Throughput</h2>
          <p className="card-subtitle">
            Rolling transfer commit percentiles (ms) and throughput bars (tx/s) streamed via
            WebSocket.
          </p>
        </div>
        <div className="chart-legend">
          <span className="legend-item">
            <span className="legend-swatch" style={{ background: "#22d3ee" }} />
            p50
          </span>
          <span className="legend-item">
            <span className="legend-swatch" style={{ background: "#f59e0b" }} />
            p95
          </span>
          <span className="legend-item">
            <span className="legend-swatch" style={{ background: "#f43f5e" }} />
            p99
          </span>
          <span className="legend-item">
            <span className="legend-swatch" style={{ background: "#10b981" }} />
            tx/s
          </span>
        </div>
      </div>

      <div className="chart-readout">
        <div className="mini-stat">
          <div className="mini-stat-label">p50 Latency</div>
          <div className="mini-stat-val text-cyan">{latest ? `${latest.p50_ms} ms` : "0 ms"}</div>
        </div>
        <div className="mini-stat">
          <div className="mini-stat-label">p95 Latency</div>
          <div className="mini-stat-val text-amber">{latest ? `${latest.p95_ms} ms` : "0 ms"}</div>
        </div>
        <div className="mini-stat">
          <div className="mini-stat-label">p99 Latency</div>
          <div className="mini-stat-val text-rose">{latest ? `${latest.p99_ms} ms` : "0 ms"}</div>
        </div>
        <div className="mini-stat">
          <div className="mini-stat-label">Throughput</div>
          <div className="mini-stat-val text-emerald">
            {latest ? `${latest.throughput_tps} tx/s` : "0 tx/s"}
          </div>
        </div>
      </div>

      <div className="svg-chart-wrap">
        <svg
          viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
          width="100%"
          height="215"
          role="img"
          aria-label="Rolling latency percentiles and throughput chart"
        >
          {yTicks.map((ratio) => {
            const y = PAD_TOP + plotHeight - ratio * plotHeight;
            const labelVal = Math.round(maxLatency * ratio);
            return (
              <g key={ratio}>
                <line
                  x1={PAD_LEFT}
                  y1={y}
                  x2={CHART_WIDTH - PAD_RIGHT}
                  y2={y}
                  stroke="#1c2536"
                  strokeDasharray={ratio === 0 ? undefined : "3 3"}
                  strokeWidth={1}
                />
                <text
                  x={PAD_LEFT - 8}
                  y={y + 3}
                  textAnchor="end"
                  fill="#66758f"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {labelVal}ms
                </text>
              </g>
            );
          })}

          {points.map((pt, idx) => {
            const x =
              points.length === 1
                ? PAD_LEFT + plotWidth / 2
                : PAD_LEFT + (idx / (points.length - 1)) * plotWidth;
            const barH = (pt.throughput_tps / maxTps) * (plotHeight * 0.45);
            return (
              <rect
                key={`${pt.timestamp}-${idx}`}
                x={x - barWidth / 2}
                y={PAD_TOP + plotHeight - barH}
                width={barWidth}
                height={Math.max(1, barH)}
                rx={1.5}
                fill="rgba(16, 185, 129, 0.28)"
              />
            );
          })}

          {points.length > 0 ? (
            <>
              <polyline
                fill="none"
                stroke="#f43f5e"
                strokeWidth="2"
                strokeLinejoin="round"
                points={buildPolyline(p99Values, maxLatency, plotWidth, plotHeight)}
              />
              <polyline
                fill="none"
                stroke="#f59e0b"
                strokeWidth="2"
                strokeLinejoin="round"
                points={buildPolyline(p95Values, maxLatency, plotWidth, plotHeight)}
              />
              <polyline
                fill="none"
                stroke="#22d3ee"
                strokeWidth="2.2"
                strokeLinejoin="round"
                points={buildPolyline(p50Values, maxLatency, plotWidth, plotHeight)}
              />
            </>
          ) : null}

          {points.length > 0 ? (
            <>
              <text
                x={PAD_LEFT}
                y={CHART_HEIGHT - 8}
                fill="#66758f"
                fontSize="10"
                fontFamily="JetBrains Mono, monospace"
              >
                {formatTime(points[0].timestamp)}
              </text>
              <text
                x={CHART_WIDTH - PAD_RIGHT}
                y={CHART_HEIGHT - 8}
                textAnchor="end"
                fill="#66758f"
                fontSize="10"
                fontFamily="JetBrains Mono, monospace"
              >
                {formatTime(points[points.length - 1].timestamp)}
              </text>
            </>
          ) : null}
        </svg>
      </div>
    </section>
  );
}
