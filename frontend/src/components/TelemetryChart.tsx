import { useState, type MouseEvent } from "react";
import type { TelemetryPoint } from "../types";
import { formatTime } from "../format";

interface TelemetryChartProps {
  points: TelemetryPoint[];
}

const CHART_WIDTH = 700;
const CHART_HEIGHT = 248;
const PAD_LEFT = 48;
const PAD_RIGHT = 16;
const PAD_TOP = 18;
const PAD_BOTTOM = 28;

function getX(idx: number, total: number, plotWidth: number): number {
  if (total <= 1) {
    return PAD_LEFT + plotWidth / 2;
  }
  return PAD_LEFT + (idx / (total - 1)) * plotWidth;
}

function getY(val: number, maxVal: number, plotHeight: number): number {
  const clamped = Math.max(0, val);
  return PAD_TOP + plotHeight - (clamped / maxVal) * plotHeight;
}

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
    const y = getY(values[0], maxVal, plotHeight);
    return `${PAD_LEFT},${y.toFixed(1)} ${(PAD_LEFT + plotWidth).toFixed(1)},${y.toFixed(1)}`;
  }
  return values
    .map((val, idx) => {
      const x = getX(idx, values.length, plotWidth);
      const y = getY(val, maxVal, plotHeight);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

function buildAreaPolygon(
  values: number[],
  maxVal: number,
  plotWidth: number,
  plotHeight: number
): string {
  if (values.length === 0) {
    return "";
  }
  const baseY = (PAD_TOP + plotHeight).toFixed(1);
  if (values.length === 1) {
    const y = getY(values[0], maxVal, plotHeight).toFixed(1);
    return `${PAD_LEFT},${baseY} ${PAD_LEFT},${y} ${(PAD_LEFT + plotWidth).toFixed(1)},${y} ${(PAD_LEFT + plotWidth).toFixed(1)},${baseY}`;
  }
  const line = buildPolyline(values, maxVal, plotWidth, plotHeight);
  const firstX = PAD_LEFT.toFixed(1);
  const lastX = (PAD_LEFT + plotWidth).toFixed(1);
  return `${firstX},${baseY} ${line} ${lastX},${baseY}`;
}

export function TelemetryChart({ points }: TelemetryChartProps) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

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
    points.length > 0 ? Math.max(4, Math.min(11, plotWidth / Math.max(points.length, 12) - 2)) : 6;

  const handleMouseMove = (event: MouseEvent<SVGSVGElement>) => {
    if (points.length === 0) {
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) {
      return;
    }
    const svgX = ((event.clientX - rect.left) / rect.width) * CHART_WIDTH;
    const clampedX = Math.max(PAD_LEFT, Math.min(PAD_LEFT + plotWidth, svgX));
    if (points.length === 1) {
      setHoveredIdx(0);
      return;
    }
    const ratio = (clampedX - PAD_LEFT) / plotWidth;
    const nearest = Math.round(ratio * (points.length - 1));
    setHoveredIdx(Math.max(0, Math.min(points.length - 1, nearest)));
  };

  const activeIndex = hoveredIdx !== null && hoveredIdx < points.length ? hoveredIdx : null;
  const hoveredPoint = activeIndex !== null ? points[activeIndex] : null;
  const hoveredX =
    activeIndex !== null ? getX(activeIndex, points.length, plotWidth) : 0;
  const tooltipLeftPct = (hoveredX / CHART_WIDTH) * 100;
  const flipTooltipLeft = tooltipLeftPct > 62;

  const displayPoint = hoveredPoint ?? latest;

  return (
    <section className="panel" aria-label="Response time and volume chart">
      <div className="panel-header panel-header-center">
        <div>
          <h2 className="panel-title">Response time and volume</h2>
          <p className="panel-subtitle">Live confirmation times and throughput.</p>
        </div>

        <div className="chart-stats-inline" aria-label="Latest telemetry readings">
          <span className="chart-stat-chip">
            <span className="chart-dot" style={{ background: "#064e3b" }} />
            p50 {displayPoint ? `${displayPoint.p50_ms}ms` : "0ms"}
          </span>
          <span className="chart-stat-chip">
            <span className="chart-dot" style={{ background: "#d97706" }} />
            p95 {displayPoint ? `${displayPoint.p95_ms}ms` : "0ms"}
          </span>
          <span className="chart-stat-chip">
            <span className="chart-dot" style={{ background: "#dc2626" }} />
            p99 {displayPoint ? `${displayPoint.p99_ms}ms` : "0ms"}
          </span>
          <span className="chart-stat-chip">
            <span className="chart-dot" style={{ background: "#a7d7c5" }} />
            {displayPoint ? `${displayPoint.throughput_tps} tx/s` : "0 tx/s"}
          </span>
        </div>
      </div>

      <div className="chart-body">
        <div className="chart-stage">
          <svg
            className="chart-canvas"
            viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
            role="img"
            aria-label="Rolling response time percentiles and payment volume chart"
            onMouseMove={handleMouseMove}
            onMouseLeave={() => setHoveredIdx(null)}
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
                    stroke="#e2ece7"
                    strokeWidth={1}
                  />
                  <text
                    x={PAD_LEFT - 8}
                    y={y + 3}
                    textAnchor="end"
                    fill="#527065"
                    fontSize="10"
                    fontFamily="JetBrains Mono, monospace"
                  >
                    {labelVal}ms
                  </text>
                </g>
              );
            })}

            {points.map((pt, idx) => {
              const x = getX(idx, points.length, plotWidth);
              const barH = (pt.throughput_tps / maxTps) * (plotHeight * 0.45);
              const isHovered = activeIndex === idx;
              return (
                <rect
                  key={`${pt.timestamp}-${idx}`}
                  x={x - barWidth / 2}
                  y={PAD_TOP + plotHeight - barH}
                  width={barWidth}
                  height={Math.max(1, barH)}
                  rx={1.5}
                  fill={isHovered ? "#7ec4a8" : "#d1e7dd"}
                />
              );
            })}

            {points.length > 0 ? (
              <>
                <polygon
                  fill="rgba(5, 150, 105, 0.08)"
                  points={buildAreaPolygon(p50Values, maxLatency, plotWidth, plotHeight)}
                />
                <polyline
                  fill="none"
                  stroke="#dc2626"
                  strokeWidth="1.5"
                  strokeLinejoin="round"
                  points={buildPolyline(p99Values, maxLatency, plotWidth, plotHeight)}
                />
                <polyline
                  fill="none"
                  stroke="#d97706"
                  strokeWidth="1.55"
                  strokeLinejoin="round"
                  points={buildPolyline(p95Values, maxLatency, plotWidth, plotHeight)}
                />
                <polyline
                  fill="none"
                  stroke="#064e3b"
                  strokeWidth="1.95"
                  strokeLinejoin="round"
                  points={buildPolyline(p50Values, maxLatency, plotWidth, plotHeight)}
                />
              </>
            ) : null}

            {hoveredPoint !== null && activeIndex !== null ? (
              <g pointerEvents="none">
                <line
                  x1={hoveredX}
                  y1={PAD_TOP}
                  x2={hoveredX}
                  y2={PAD_TOP + plotHeight}
                  stroke="#064e3b"
                  strokeOpacity="0.32"
                  strokeWidth="1"
                  strokeDasharray="3 3"
                />
                <circle
                  cx={hoveredX}
                  cy={getY(hoveredPoint.p99_ms, maxLatency, plotHeight)}
                  r={4}
                  fill="#dc2626"
                  stroke="#ffffff"
                  strokeWidth={1.5}
                />
                <circle
                  cx={hoveredX}
                  cy={getY(hoveredPoint.p95_ms, maxLatency, plotHeight)}
                  r={4}
                  fill="#d97706"
                  stroke="#ffffff"
                  strokeWidth={1.5}
                />
                <circle
                  cx={hoveredX}
                  cy={getY(hoveredPoint.p50_ms, maxLatency, plotHeight)}
                  r={4.2}
                  fill="#064e3b"
                  stroke="#ffffff"
                  strokeWidth={1.5}
                />
              </g>
            ) : null}

            {points.length > 0 ? (
              <>
                <text
                  x={PAD_LEFT}
                  y={CHART_HEIGHT - 8}
                  fill="#527065"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {formatTime(points[0].timestamp)}
                </text>
                <text
                  x={CHART_WIDTH - PAD_RIGHT}
                  y={CHART_HEIGHT - 8}
                  textAnchor="end"
                  fill="#527065"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {formatTime(points[points.length - 1].timestamp)}
                </text>
              </>
            ) : null}
          </svg>

          {hoveredPoint !== null ? (
            <div
              className={`chart-tooltip ${flipTooltipLeft ? "flip-left" : ""}`}
              style={{ left: `${tooltipLeftPct}%` }}
              role="status"
            >
              <div className="chart-tooltip-time mono">{formatTime(hoveredPoint.timestamp)}</div>
              <div className="chart-tooltip-grid mono">
                <span className="chart-tooltip-key">
                  <span className="chart-dot" style={{ background: "#34d399" }} />
                  p50
                </span>
                <span className="chart-tooltip-val">{hoveredPoint.p50_ms} ms</span>

                <span className="chart-tooltip-key">
                  <span className="chart-dot" style={{ background: "#fbbf24" }} />
                  p95
                </span>
                <span className="chart-tooltip-val">{hoveredPoint.p95_ms} ms</span>

                <span className="chart-tooltip-key">
                  <span className="chart-dot" style={{ background: "#f87171" }} />
                  p99
                </span>
                <span className="chart-tooltip-val">{hoveredPoint.p99_ms} ms</span>

                <span className="chart-tooltip-key">
                  <span className="chart-dot" style={{ background: "#a7f3d0" }} />
                  Volume
                </span>
                <span className="chart-tooltip-val">{hoveredPoint.throughput_tps} tx/s</span>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
