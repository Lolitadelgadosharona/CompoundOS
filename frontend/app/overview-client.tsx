"use client";
import { locale } from "../lib/i18n";
import Link from "next/link";
import ClaudeReview from "../components/claude-review";
import { useEffect, useState } from "react";
import type { Progress } from "./goals/goals-client";
import ValueChart from "./goals/value-chart";

export type Overview = {
  base_currency: string;
  status: string;
  total_value: string | null;
  cash_value: string | null;
  cash_pct: string | null;
  holdings: {
    id: string;
    symbol: string;
    name: string | null;
    value: string | null;
    weight_pct: string | null;
    target_pct: string | null;
  }[];
  setup: Record<"goal" | "policy" | "holdings" | "targets" | "daily", boolean>;
};
type Data = { overview: Overview; progress: Progress };

const STEPS: [keyof Overview["setup"], string, string, string][] = [
  ["goal", "Set your goal", "How much you want, and by when.", "/goals"],
  ["policy", "Write down your limits", "For example, the most you want in one holding.", "/policy"],
  ["holdings", "Add accounts, cash and holdings", "So CompoundOS knows what you own.", "/investment"],
  ["targets", "Choose your target mix", "The share you want in each holding.", "/investment"],
  ["daily", "Turn on the daily record", "Records your net worth once a day.", "/automation"],
];
const GOAL = {
  ACHIEVED: "✓ Goal reached",
  ON_TRACK: "✓ On track",
  BEHIND: "! Behind the goal",
  EXPIRED: "! Target date has passed",
};
const SHOWN = 8;

class NoHousehold extends Error {}

async function api<T>(path: string, method = "GET"): Promise<T> {
  const response = await fetch(`/api/wealth/${path}`, {
    method,
    cache: "no-store",
  });
  const result = await response.json().catch(() => ({}));
  if (response.ok) return result as T;
  if (response.status === 404) throw new NoHousehold();
  throw new Error(
    response.status === 401
      ? "Your sign-in has ended. Open /sign-in to sign in again."
      : typeof result.detail === "string"
        ? result.detail
        : `Request failed (${response.status})`,
  );
}
const load = async (): Promise<Data> => {
  const tz = encodeURIComponent(
    Intl.DateTimeFormat().resolvedOptions().timeZone,
  );
  const [overview, progress] = await Promise.all([
    api<Overview>("overview"),
    api<Progress>(`progress?tz=${tz}`),
  ]);
  return { overview, progress };
};
const money = (v: string | number) =>
  Number(v).toLocaleString(locale(), { maximumFractionDigits: 0 });
const signed = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${money(Math.abs(v))}`;
const percent = (v: string) => `${Number(v).toFixed(1)}%`;
const day = (v: string) =>
  new Date(v.length === 10 ? `${v}T12:00:00` : v).toLocaleDateString(locale(), {
    month: "short",
    day: "numeric",
    year: "numeric",
  });

/** Today where the owner is, as YYYY-MM-DD. */
const localDay = () => new Date().toLocaleDateString("sv-SE");

function Setup({ setup }: Readonly<{ setup: Overview["setup"] }>) {
  const next = STEPS.find(([key]) => !setup[key]);
  if (!next) return null;
  const done = STEPS.filter(([key]) => setup[key]).length;
  return (
    <section className="card card-wide">
      <h2>
        Get started{" "}
        <small>
          {done} of {STEPS.length} done
        </small>
      </h2>
      <ol className="steps">
        {STEPS.map(([key, title, detail, href]) => (
          <li key={key} className={setup[key] ? "step-done" : undefined}>
            <span aria-hidden="true">{setup[key] ? "✓" : "○"}</span>
            <div>
              <strong>{title}</strong>
              <small>{setup[key] ? "Done" : detail}</small>
            </div>
            {!setup[key] && (
              <Link
                href={href}
                className={key === next[0] ? "primary-link" : "step-link"}
                aria-label={`Open: ${title}`}
              >
                {key === next[0] ? "Start" : "Open"}
              </Link>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

function Mix({ data }: Readonly<{ data: Overview }>) {
  const cash = {
    id: "cash",
    symbol: "Cash",
    name: null,
    value: data.cash_value,
    weight_pct: data.cash_pct,
    target_pct: null,
  };
  const rows = [
    ...data.holdings.slice(0, SHOWN),
    ...(Number(data.cash_value) ? [cash] : []),
  ];
  const rest = data.holdings.length - SHOWN;
  const targets = rows.some((r) => r.target_pct !== null);
  return (
    <section className="card card-wide">
      <h2>Where your money is</h2>
      {rows.length === 0 ? (
        <p>
          Nothing recorded yet. <Link href="/investment">Add holdings</Link>
        </p>
      ) : (
        <>
          <ul className="mix">
            {rows.map((r) => (
              <li key={r.id}>
                <div className="mix-name">
                  <strong>{r.symbol}</strong>
                  {r.name && r.name !== r.symbol && <small translate="no">{r.name}</small>}
                </div>
                <div className="mix-bar" aria-hidden="true">
                  <span
                    style={{ width: `${Math.min(100, Number(r.weight_pct ?? 0))}%` }}
                  />
                  {r.target_pct !== null && (
                    <i style={{ left: `${Math.min(100, Number(r.target_pct))}%` }} />
                  )}
                </div>
                <div className="mix-figures">
                  <strong>
                    {r.weight_pct === null ? "Unknown" : percent(r.weight_pct)}
                  </strong>
                  {r.target_pct !== null && (
                    <small>target {percent(r.target_pct)}</small>
                  )}
                </div>
                <div className="mix-value">
                  {r.value === null ? "No price" : money(r.value)}
                </div>
              </li>
            ))}
          </ul>
          <p>
            Share of everything you own, values in {data.base_currency}.
            {targets && " The dark line marks your target."}
            {rest > 0 && ` ${rest} smaller holdings are not shown.`}{" "}
            <Link href="/ideas">See how to rebalance</Link>
          </p>
        </>
      )}
    </section>
  );
}

function Attention({ progress }: Readonly<{ progress: Progress }>) {
  const alerts = progress.alerts;
  if (!alerts) return null;
  const waiting = alerts.not_checked.length;
  return (
    <section className="card card-wide">
      <h2>Needs your attention</h2>
      {alerts.active.length > 0 ? (
        <ul className="attention">
          {alerts.active.map((a) => (
            <li key={`${a.kind}:${a.key}`}>! {a.detail}</li>
          ))}
        </ul>
      ) : (
        <p>{waiting ? "Nothing found by the checks that ran." : "✓ Nothing. Every check ran."}</p>
      )}
      {waiting > 0 && (
        <p>
          {waiting} {waiting === 1 ? "check" : "checks"} could not run yet.{" "}
          <Link href="/goals">See why</Link>
        </p>
      )}
    </section>
  );
}

function Figures({ overview, progress }: Readonly<Data>) {
  const { goal, tracking, performance } = progress;
  const currency = overview.base_currency;
  const ready = performance.status === "READY";
  return (
    <>
      <section className="card">
        <h2>Goal</h2>
        {goal && tracking ? (
          <>
            <p className="figure">{percent(tracking.progress_pct)}</p>
            <progress
              max={100}
              value={Math.min(100, Number(tracking.progress_pct))}
              aria-label="Progress to goal"
            />
            <p>
              <strong>{GOAL[tracking.status]}</strong>
              <br />
              {money(goal.target_amount)} {goal.currency} by{" "}
              {day(goal.target_date)}
            </p>
          </>
        ) : (
          <p>
            {goal ? "Record net worth to see progress." : "No goal yet."}{" "}
            <Link href="/goals">{goal ? "Open goal" : "Set a goal"}</Link>
          </p>
        )}
      </section>
      <section className="card">
        <h2>Investment gain</h2>
        {ready ? (
          <>
            <p className="figure">
              {signed(Number(performance.gain))} <small>{currency}</small>
            </p>
            <p>
              {percent(performance.return_pct!)} return since{" "}
              {day(performance.since!)}, without money you added
            </p>
          </>
        ) : (
          <p>Appears after net worth is recorded on two days.</p>
        )}
      </section>
      <section className="card">
        <h2>Fall from the peak</h2>
        {ready ? (
          <>
            <p className="figure">{percent(performance.current_drawdown_pct!)}</p>
            <p>
              {progress.drawdown_exceeded && "! "}
              {goal
                ? `You accept up to ${percent(goal.max_drawdown_pct)}`
                : `Largest so far ${percent(performance.max_drawdown_pct!)}`}
            </p>
          </>
        ) : (
          <p>Appears after net worth is recorded on two days.</p>
        )}
      </section>
      <section className="card">
        <h2>Cash</h2>
        {overview.cash_value !== null ? (
          <>
            <p className="figure">
              {money(overview.cash_value)} <small>{currency}</small>
            </p>
            {overview.cash_pct && (
              <p>{percent(overview.cash_pct)} of everything you own</p>
            )}
          </>
        ) : (
          <p>{overview.setup.holdings ? "Unknown right now." : "Nothing recorded yet."}</p>
        )}
      </section>
    </>
  );
}

export default function OverviewClient() {
  const [data, setData] = useState<Data | null>(null),
    [error, setError] = useState(""),
    [empty, setEmpty] = useState(false),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false);
  const failed = (e: unknown) =>
    e instanceof NoHousehold
      ? setEmpty(true)
      : setError(e instanceof Error ? e.message : "Request failed");
  useEffect(() => {
    load().then(setData).catch(failed);
  }, []);
  const update = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const { status } = await api<{ status: string }>("snapshots", "POST");
      setData(await load());
      setMessage(
        status === "INCOMPLETE"
          ? "Some prices or balances are missing, so today's total is unknown."
          : "Prices updated and net worth recorded.",
      );
    } catch (e) {
      failed(e);
    } finally {
      setBusy(false);
    }
  };
  const { overview, progress } = data ?? {};
  // Now if every part has a price; otherwise the last total that was complete.
  const total = overview?.total_value ?? progress?.latest?.total_value ?? null;
  const live = overview?.total_value != null;
  const known = progress?.history.filter((h) => h.total_value !== null) ?? [];
  const [before, last] = known.slice(-2);
  return (
    <main className="overview">
      {error && (
        <p role="alert" className="notice notice-warning">
          {error}
        </p>
      )}
      {empty && (
        <section className="card">
          <h1>Welcome to CompoundOS</h1>
          <p>Start with your household name and currency.</p>
          <Link className="primary-link" href="/household">
            Create household profile
          </Link>
        </section>
      )}
      {!data && !error && !empty && <p role="status">Loading…</p>}
      {overview && progress && (
        <>
          <header className="hero">
            <div>
              <h1>Net worth</h1>
              <p className="hero-figure">
                {total === null ? "Not known yet" : money(total)}
                {total !== null && <small> {overview.base_currency}</small>}
              </p>
              <p>
                {total === null
                  ? overview.setup.holdings
                    ? "Some prices or balances are missing."
                    : "Add what you own to see your total."
                  : !live
                    ? `Last known on ${day(progress.latest!.as_of)}. Some prices are missing now.`
                    : last
                      ? `${signed(Number(last.total_value) - Number(before.total_value))} from ${day(before.date)} to ${day(last.date)}, including money added or taken out`
                      : "From the latest saved prices"}
                {live &&
                  overview.status === "COST_ESTIMATE" &&
                  ". Some holdings use purchase cost, not market price"}
                {live &&
                  overview.status === "DEGRADED" &&
                  ". Some prices are not verified"}
              </p>
            </div>
            {overview.setup.holdings && (
              <button
                className="primary-button"
                disabled={busy}
                onClick={() => void update()}
              >
                {busy ? "Updating…" : "Update prices"}
              </button>
            )}
          </header>
          {message && (
            <p role="status" className="notice">
              {message}
            </p>
          )}
          <div className="cards">
            <Setup setup={overview.setup} />
            {overview.setup.holdings && (
              <section className="card card-wide">
                <h2>Claude&apos;s daily check</h2>
                <ClaudeReview kind="DAILY" subject={localDay()} auto />
              </section>
            )}
            {(overview.setup.goal || overview.setup.holdings) && (
              <Figures overview={overview} progress={progress} />
            )}
            {overview.setup.holdings && (
              <>
                <Attention progress={progress} />
                <Mix data={overview} />
                <section className="card card-wide">
                  <h2>Net worth over time</h2>
                  <ValueChart
                    history={progress.history}
                    currency={overview.base_currency}
                  />
                </section>
              </>
            )}
          </div>
        </>
      )}
    </main>
  );
}
