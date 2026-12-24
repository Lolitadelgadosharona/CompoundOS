"use client";
import { locale } from "../../lib/i18n";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import ClaudeReview from "../../components/claude-review";

export type Rebalance = {
  as_of: string;
  base_currency: string;
  total_value: string;
  cash_value: string;
  band_points: string;
  status: "IN_RANGE" | "OUT_OF_RANGE";
  rows: {
    symbol: string;
    value: string;
    weight_pct: string;
    target_pct: string | null;
    drift_points: string | null;
    out_of_range: boolean;
    new_money_buy: string;
    sell: string;
    buy: string;
  }[];
  monthly_new_money: string;
  months_of_new_money: number | null;
  warnings: string[];
  policy_findings: string[];
};
type Criteria = {
  min_revenue_musd: string;
  min_annual_growth_pct: string;
  min_quarter_growth_pct: string;
  require_profit: boolean;
};
export type Growth = {
  exploration_limit_pct: string | null;
  screen: {
    created_at: string;
    criteria: Criteria;
    companies_checked: number;
    companies_passed: number;
    fiscal_year: number;
    rows: {
      cik: number;
      symbol: string;
      name: string;
      industry: string | null;
      revenue: string;
      annual_growth_pct: string;
      previous_growth_pct: string;
      quarter_growth_pct: string;
      quarter_end: string;
      net_margin_pct: string | null;
      price_to_sales?: string;
      year_change_pct?: string | null;
      largest_fall_pct?: string;
    }[];
  } | null;
};

async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/wealth/${path}`, {
    method: body === undefined ? "GET" : "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok)
    throw new Error(
      response.status === 401
        ? "Your sign-in has ended. Open /sign-in to sign in again."
        : typeof result.detail === "string"
          ? result.detail
          : `Request failed (${response.status})`,
    );
  return result as T;
}
const amount = (v: string) =>
  Number(v).toLocaleString(locale(), { maximumFractionDigits: 0 });
const trade = (v: string) => (Number(v) ? amount(v) : "–");
const percent = (v: string | null | undefined) =>
  v == null ? "Unknown" : `${Number(v).toFixed(1)}%`;
const message = (e: unknown) =>
  e instanceof Error ? e.message : "Request failed";

function RebalancePanel() {
  const [band, setBand] = useState("5"),
    [data, setData] = useState<Rebalance | null>(null),
    [error, setError] = useState("");
  const load = useCallback(
    (value: string) =>
      api<Rebalance>(`rebalance?band=${encodeURIComponent(value)}`)
        .then((d) => {
          setData(d);
          setError("");
        })
        .catch((e) => {
          setData(null);
          setError(message(e));
        }),
    [],
  );
  useEffect(() => {
    void load("5");
  }, [load]);
  const selling = data?.rows.some((r) => Number(r.sell) > 0);
  return (
    <section className="panel">
      <h2>Rebalancing</h2>
      <form
        className="goal-form"
        onSubmit={(e) => {
          e.preventDefault();
          void load(band);
        }}
      >
        <label>
          Allowed distance from target (percentage points)
          <input
            type="number"
            min="1"
            max="25"
            step="0.5"
            required
            value={band}
            onChange={(e) => setBand(e.target.value)}
          />
        </label>
        <button>Check</button>
      </form>
      {error && (
        <div className="notice notice-warning" role="alert">
          <p>Rebalancing cannot be calculated: {error}</p>
          <p>
            It needs a published policy, targets that add up to 100%, and prices
            from the last 24 hours. Set targets in the{" "}
            <Link href="/investment">Investment workspace</Link>.
          </p>
        </div>
      )}
      {data && (
        <>
          <p className="goal-status">
            {data.status === "IN_RANGE"
              ? "✓ Every holding is within range of its target"
              : "! Some holdings are out of range"}
          </p>
          <div className="goal-table goal-table-full">
            <table>
              <thead>
                <tr>
                  <th>Holding</th>
                  <th>Now</th>
                  <th>Target</th>
                  <th>Option A: buy with new money</th>
                  {selling && <th>Option B: sell</th>}
                  {selling && <th>Option B: buy</th>}
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.symbol}>
                    <td>
                      {r.out_of_range && "! "}
                      {r.symbol}
                    </td>
                    <td>{percent(r.weight_pct)}</td>
                    <td>{r.target_pct ? percent(r.target_pct) : "None"}</td>
                    <td>{trade(r.new_money_buy)}</td>
                    {selling && <td>{trade(r.sell)}</td>}
                    {selling && <td>{trade(r.buy)}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p>
            Amounts are in {data.base_currency}. Shares are of total wealth,
            including {amount(data.cash_value)} in cash.
          </p>
          <ul>
            <li>
              <strong>Option A</strong> puts this month&apos;s{" "}
              {amount(data.monthly_new_money)} into holdings below target and
              sells nothing.
              {data.months_of_new_money !== null &&
                ` At that pace it takes about ${data.months_of_new_money} months, if prices do not move.`}
            </li>
            {selling && (
              <li>
                <strong>Option B</strong> sells only what is out of range, down
                to its target, and buys what is below target. It does not count
                taxes, fees, exchange costs or whole-lot rules.
              </li>
            )}
          </ul>
          {[...data.warnings, ...data.policy_findings].length > 0 && (
            <ul className="notice notice-warning" aria-label="Check first">
              {[...new Set([...data.warnings, ...data.policy_findings])].map(
                (w) => (
                  <li key={w}>{w}</li>
                ),
              )}
            </ul>
          )}
          <h3>Claude&apos;s review of this plan</h3>
          <ClaudeReview
            key={data.band_points}
            kind="REBALANCE"
            subject={data.band_points}
          />
        </>
      )}
    </section>
  );
}

function GrowthPanel() {
  const [data, setData] = useState<Growth | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    api<Growth>("growth-screen")
      .then(setData)
      .catch((e) => setError(message(e)));
  }, []);
  const screen = data?.screen;
  const run = async (form: HTMLFormElement) => {
    const values = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const result = await api<Growth["screen"]>("growth-screen", {
        min_revenue_musd: values.get("min_revenue_musd"),
        min_annual_growth_pct: values.get("min_annual_growth_pct"),
        min_quarter_growth_pct: values.get("min_quarter_growth_pct"),
        require_profit: values.get("require_profit") === "on",
      });
      setData((d) => ({
        exploration_limit_pct: d?.exploration_limit_pct ?? null,
        screen: result,
      }));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel">
      <h2>US growth companies to research</h2>
      <p>
        Finds companies whose sales grew quickly in each of the last two years
        and in the latest quarter. This is a list to research, not advice to
        buy; only stocks and funds that Claude has reviewed are recommended, at the
        top of this page. Fast past growth often does not continue, and these shares can fall
        by half or more.
      </p>
      {data && (
        <form
          key={screen?.created_at ?? "default"}
          className="goal-form"
          onSubmit={(e) => {
            e.preventDefault();
            void run(e.currentTarget);
          }}
        >
          <label>
            Smallest yearly sales (million USD)
            <input
              name="min_revenue_musd"
              type="number"
              min="10"
              required
              defaultValue={screen?.criteria.min_revenue_musd ?? "500"}
            />
          </label>
          <label>
            Sales growth in each of 2 years (%)
            <input
              name="min_annual_growth_pct"
              type="number"
              min="0"
              max="500"
              required
              defaultValue={screen?.criteria.min_annual_growth_pct ?? "15"}
            />
          </label>
          <label>
            Sales growth in the latest quarter (%)
            <input
              name="min_quarter_growth_pct"
              type="number"
              min="0"
              max="500"
              required
              defaultValue={screen?.criteria.min_quarter_growth_pct ?? "10"}
            />
          </label>
          <label>
            Must be profitable
            <input
              name="require_profit"
              type="checkbox"
              defaultChecked={screen?.criteria.require_profit ?? true}
            />
          </label>
          <button className="primary-button" disabled={busy}>
            {busy ? "Checking filings…" : "Run screen"}
          </button>
        </form>
      )}
      {error && (
        <p className="notice notice-warning" role="alert">
          {error}
        </p>
      )}
      {screen && (
        <>
          <p>
            {screen.companies_passed} of {screen.companies_checked} companies
            passed on {new Date(screen.created_at).toLocaleDateString(locale())}.
            {screen.rows.length > 0 &&
              ` The first ${screen.rows.length} are shown, ordered by their slowest growth rate of the three.`}
          </p>
          {screen.rows.length > 0 && (
            <div className="goal-table goal-table-full">
              <table>
                <thead>
                  <tr>
                    <th>Company</th>
                    <th>Sales (million USD)</th>
                    <th>Growth, latest year</th>
                    <th>Year before</th>
                    <th>Latest quarter</th>
                    <th>Net margin</th>
                    <th>Price / last year&apos;s sales</th>
                    <th>Share price, 1 year</th>
                    <th>Largest fall, 1 year</th>
                  </tr>
                </thead>
                <tbody>
                  {screen.rows.map((r) => (
                    <tr key={r.cik}>
                      <td>
                        <a
                          href={`https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${r.cik}&type=10-K`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {r.symbol}
                        </a>{" "}
                        <Link
                          href={`/stock?symbol=${encodeURIComponent(r.symbol)}`}
                        >
                          {r.name}
                        </Link>
                        <br />
                        <small>{r.industry}</small>
                      </td>
                      <td>{amount(String(Number(r.revenue) / 1e6))}</td>
                      <td>{percent(r.annual_growth_pct)}</td>
                      <td>{percent(r.previous_growth_pct)}</td>
                      <td>
                        {percent(r.quarter_growth_pct)}
                        <br />
                        <small>to {r.quarter_end}</small>
                      </td>
                      <td>{percent(r.net_margin_pct)}</td>
                      <td>
                        {r.price_to_sales
                          ? Number(r.price_to_sales).toFixed(1)
                          : "Unknown"}
                      </td>
                      <td>{percent(r.year_change_pct)}</td>
                      <td>{percent(r.largest_fall_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p>
            Sales and profit are as reported to the SEC. Growth can come from
            buying other companies. Banks, insurers, property companies and most
            foreign companies are left out. Price / sales is approximate, and
            unknown for companies registered outside the US. A high number means
            a lot of growth is already in the price.
          </p>
        </>
      )}
      {data && (
        <p>
          {data.exploration_limit_pct
            ? `Your policy limits exploratory money to ${percent(data.exploration_limit_pct)} of holdings.`
            : "Your policy sets no limit for exploratory money. Consider setting one before buying single growth companies."}
        </p>
      )}
    </section>
  );
}

export default function IdeasClient() {
  return (
    <main className="shell goals">
      <h1>Recommendations and rebalancing</h1>
      <p>
        CompoundOS finds candidates and calculates; Claude reviews them. You
        decide, and CompoundOS places no orders.
      </p>
      <section className="panel">
        <h2>Daily scan of US stocks</h2>
        <p>
          After each US trading day CompoundOS checks the companies that file
          with the SEC for growth and profit, then looks for a trend that has
          just started or strong long-term growth. Claude studies up to 10 of
          them, and the S&amp;P 500 and Nasdaq-100 funds. You get a
          notification when it recommends a company.
        </p>
        <p>
          Nobody can know in advance which shares will rise. Many trends fail,
          and single companies can fall by half or more. Banks, insurers,
          property companies, companies without profit and most foreign
          companies are left out.
        </p>
        <ClaudeReview kind="SCAN" />
      </section>
      <section className="panel">
        <h2>Recommended stocks and funds</h2>
        <p>
          The candidates are index funds for the US, Hong Kong, mainland China
          and other markets, bonds and gold, large companies outside the US, and
          US companies from your growth screen. Claude checks each one and gives
          its reasons. It can be wrong, and any of them can lose money.
        </p>
        <ClaudeReview kind="RECOMMENDATIONS" />
      </section>
      <RebalancePanel />
      <GrowthPanel />
    </main>
  );
}
