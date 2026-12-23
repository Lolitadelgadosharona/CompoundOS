"use client";
import { useEffect, useState } from "react";

import ClaudeReview from "../../components/claude-review";
import { advice, type Facts } from "../../lib/advice-api";
import { locale } from "../../lib/i18n";

type Details = Facts & {
  points: [string, number][];
  filings: {
    industry: string | null;
    revenue: string;
    annual_growth_pct: string;
    quarter_growth_pct: string;
    quarter_end: string;
    net_margin_pct: string;
  } | null;
};
const percent = (v: string | null) => (v === null ? "Unknown" : `${Number(v).toFixed(1)}%`);
const W = 720,
  H = 200;

function PriceChart({ points, currency }: { points: [string, number][]; currency: string }) {
  const [at, setAt] = useState<number | null>(null);
  if (points.length < 2) return null;
  const values = points.map((p) => p[1]);
  const low = Math.min(...values),
    high = Math.max(...values),
    span = high - low || 1;
  const x = (i: number) => (i / (points.length - 1)) * W;
  const y = (v: number) => H - 8 - ((v - low) / span) * (H - 16);
  const show = (v: number) => v.toLocaleString(locale(), { maximumFractionDigits: 2 });
  const [date, value] = points[at ?? points.length - 1];
  return (
    <figure className="price-chart">
      <figcaption>
        {date}: {currency} {show(value)}
      </figcaption>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label="Price over one year"
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          const i = Math.round(((e.clientX - box.left) / box.width) * (points.length - 1));
          setAt(Math.max(0, Math.min(points.length - 1, i)));
        }}
        onPointerLeave={() => setAt(null)}
      >
        <polyline points={points.map((p, i) => `${x(i)},${y(p[1])}`).join(" ")} />
        {at !== null && (
          <>
            <line x1={x(at)} x2={x(at)} y1="0" y2={H} />
            <circle cx={x(at)} cy={y(value)} r="5" />
          </>
        )}
      </svg>
      <p className="review-meta">
        <span>{points[0][0]}</span>
        <span>
          Lowest {show(low)} · Highest {show(high)}
        </span>
        <span>{points[points.length - 1][0]}</span>
      </p>
    </figure>
  );
}

export default function StockClient({ symbol }: { symbol: string }) {
  const [data, setData] = useState<Details | null>(null),
    [error, setError] = useState("");
  useEffect(() => {
    if (!symbol) return;
    advice<Details>(`instrument?symbol=${encodeURIComponent(symbol)}`)
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : "Request failed"));
  }, [symbol]);
  if (!symbol)
    return (
      <main className="shell goals">
        <h1>Stock or fund</h1>
        <p>Type a name or symbol in the search box at the top.</p>
      </main>
    );
  return (
    <main className="shell goals">
      <h1>
        <span translate="no">{data?.symbol ?? symbol}</span> <span translate="no">{data?.name}</span>
      </h1>
      {error && (
        <p className="notice notice-warning" role="alert">
          {error}
        </p>
      )}
      {!data && !error && <p role="status">Loading…</p>}
      {data && (
        <>
          <section className="panel">
            <h2>Price</h2>
            <dl className="stock-facts">
              <div>
                <dt>Price on {data.price_as_of}</dt>
                <dd>
                  {data.currency} {Number(data.price).toLocaleString(locale())}
                </dd>
              </div>
              <div>
                <dt>Change over 1 year</dt>
                <dd>{percent(data.year_change_pct)}</dd>
              </div>
              <div>
                <dt>Largest fall in the year</dt>
                <dd>{percent(data.largest_fall_pct)}</dd>
              </div>
              {data.filings && (
                <>
                  <div>
                    <dt>Sales growth, latest year</dt>
                    <dd>{percent(data.filings.annual_growth_pct)}</dd>
                  </div>
                  <div>
                    <dt>Sales growth, quarter to {data.filings.quarter_end}</dt>
                    <dd>{percent(data.filings.quarter_growth_pct)}</dd>
                  </div>
                  <div>
                    <dt>Net margin</dt>
                    <dd>{percent(data.filings.net_margin_pct)}</dd>
                  </div>
                </>
              )}
            </dl>
            <PriceChart points={data.points} currency={data.currency} />
            <p className="review-meta">
              Prices are delayed. The chart and changes include dividends. Past prices do not show future ones.
            </p>
          </section>
          <section className="panel">
            <h2>Claude&apos;s review</h2>
            <ClaudeReview kind="INSTRUMENT" subject={data.symbol} auto />
          </section>
        </>
      )}
    </main>
  );
}
