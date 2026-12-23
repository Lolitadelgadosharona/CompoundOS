"use client";
import { locale } from "../../lib/i18n";
import { useState } from "react";

export type HistoryPoint = {
  date: string;
  status: string;
  total_value: string | null;
};

const WIDTH = 720,
  HEIGHT = 220,
  LEFT = 72,
  RIGHT = 16,
  TOP = 12,
  BOTTOM = 28;
const DAY = 86_400_000;

/** Days without a known value break the line instead of being drawn as zero. */
export default function ValueChart({
  history,
  currency,
}: Readonly<{ history: HistoryPoint[]; currency: string }>) {
  const [active, setActive] = useState<number | null>(null);
  const known = history.flatMap((h) =>
    h.total_value === null
      ? []
      : [{ ...h, time: Date.parse(h.date), value: Number(h.total_value) }],
  );
  if (known.length < 2)
    return <p>The chart appears after net worth is recorded on two days.</p>;
  const first = known[0].time,
    last = known[known.length - 1].time;
  const values = known.map((k) => k.value);
  const spread = Math.max(...values) - Math.min(...values);
  const pad = spread * 0.1 || Math.max(...values) * 0.05 || 1;
  const low = Math.max(0, Math.min(...values) - pad),
    high = Math.max(...values) + pad;
  const x = (time: number) =>
    LEFT + ((time - first) / (last - first)) * (WIDTH - LEFT - RIGHT);
  const y = (value: number) =>
    TOP + (1 - (value - low) / (high - low)) * (HEIGHT - TOP - BOTTOM);
  const unknown = history
    .filter((h) => h.total_value === null)
    .map((h) => Date.parse(h.date));
  const path = known
    .map((k, i) => {
      const broken =
        i === 0 ||
        unknown.some((u) => u > known[i - 1].time && u < k.time) ||
        k.time - known[i - 1].time > 7 * DAY;
      return `${broken ? "M" : "L"}${x(k.time).toFixed(1)},${y(k.value).toFixed(1)}`;
    })
    .join("");
  const shown = active === null ? known[known.length - 1] : known[active];
  const compact = new Intl.NumberFormat(locale(), {
    notation: "compact",
    maximumSignificantDigits: 4,
  });
  const pick = (clientX: number, box: DOMRect) => {
    const at = ((clientX - box.left) / box.width) * WIDTH;
    let best = 0;
    known.forEach((k, i) => {
      if (Math.abs(x(k.time) - at) < Math.abs(x(known[best].time) - at))
        best = i;
    });
    setActive(best);
  };
  return (
    <figure className="goal-chart">
      <figcaption>
        {shown.date}:{" "}
        <strong>
          {shown.value.toLocaleString(locale(), { maximumFractionDigits: 0 })}{" "}
          {currency}
        </strong>
      </figcaption>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={`Net worth in ${currency} from ${known[0].date} to ${known[known.length - 1].date}`}
        onPointerMove={(e) =>
          pick(e.clientX, e.currentTarget.getBoundingClientRect())
        }
        onPointerLeave={() => setActive(null)}
      >
        {[low, (low + high) / 2, high].map((v) => (
          <g key={v}>
            <line x1={LEFT} x2={WIDTH - RIGHT} y1={y(v)} y2={y(v)} />
            <text x={LEFT - 8} y={y(v) + 4} textAnchor="end">
              {compact.format(v)}
            </text>
          </g>
        ))}
        <text x={LEFT} y={HEIGHT - 8}>
          {known[0].date}
        </text>
        <text x={WIDTH - RIGHT} y={HEIGHT - 8} textAnchor="end">
          {known[known.length - 1].date}
        </text>
        <path d={path} />
        {active !== null && (
          <line
            className="goal-crosshair"
            x1={x(shown.time)}
            x2={x(shown.time)}
            y1={TOP}
            y2={HEIGHT - BOTTOM}
          />
        )}
        <circle cx={x(shown.time)} cy={y(shown.value)} r="4.5" />
      </svg>
      <details>
        <summary>Show as table</summary>
        <div className="goal-table">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Net worth ({currency})</th>
                <th>Data</th>
              </tr>
            </thead>
            <tbody>
              {[...history].reverse().map((h) => (
                <tr key={h.date}>
                  <td>{h.date}</td>
                  <td>
                    {h.total_value === null
                      ? "Unknown"
                      : Number(h.total_value).toLocaleString(locale(), {
                          maximumFractionDigits: 0,
                        })}
                  </td>
                  <td>{h.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
