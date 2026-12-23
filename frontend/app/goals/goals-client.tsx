"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AlertsPanel, { type Alerts } from "./alerts-panel";
import ValueChart, { type HistoryPoint } from "./value-chart";

type Goal = {
  target_amount: string;
  currency: string;
  target_date: string;
  monthly_contribution: string;
  planning_return_pct: string;
  max_drawdown_pct: string;
};
type Flow = {
  id: string;
  direction: "DEPOSIT" | "WITHDRAWAL";
  amount: string;
  currency: string;
  occurred_at: string;
  note: string;
  imported: boolean;
};
export type Progress = {
  base_currency: string;
  goal: Goal | null;
  latest: {
    as_of: string;
    status: string;
    total_value: string;
    cash_carried_forward: string[];
  } | null;
  last_attempt: { as_of: string; status: string; reasons: string[] } | null;
  tracking: {
    status: "ACHIEVED" | "ON_TRACK" | "BEHIND" | "EXPIRED";
    progress_pct: string;
    months_left: number;
    scenarios: {
      annual_return_pct: string;
      projected_value: string;
      reaches_target: boolean;
    }[];
    required_monthly_contribution: string | null;
    required_annual_return_pct: string | null;
    estimated_date: string | null;
  } | null;
  performance: {
    status: "READY" | "UNAVAILABLE";
    reasons: string[];
    since?: string;
    until?: string;
    net_contributions?: string;
    gain?: string;
    return_pct?: string;
    annualized_return_pct?: string | null;
    current_drawdown_pct?: string;
    max_drawdown_pct?: string;
  };
  drawdown_exceeded: boolean | null;
  history: HistoryPoint[];
  flows: Flow[];
  alerts?: Alerts;
  fosun?: {
    status: string;
    last_sync: string | null;
    positions: number | null;
    error_code: string | null;
  };
};

const STATUS = {
  ACHIEVED: "✓ Goal reached",
  ON_TRACK: "✓ On track, if the assumed return holds",
  BEHIND: "! Behind the goal",
  EXPIRED: "! Target date has passed",
};

async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const response = await fetch(`/api/wealth/${path}`, {
    method,
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401)
      throw new Error("Your sign-in has ended. Open /sign-in to sign in again.");
    const detail = result.detail;
    throw new Error(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail) && detail[0]?.msg
          ? `${detail[0].loc?.at(-1) ?? "Input"}: ${detail[0].msg}`
          : `Request failed (${response.status})`,
    );
  }
  return result as T;
}

const loadProgress = () =>
  api<Progress>(
    `progress?tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone)}`,
  );
const money = (v: string | null | undefined) =>
  v == null
    ? "Unknown"
    : Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
const percent = (v: string | null | undefined) =>
  v == null ? "Unknown" : `${Number(v).toFixed(1)}%`;
const localNow = () => {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
};

function GoalForm({
  goal,
  currency,
  busy,
  save,
}: Readonly<{
  goal: Goal | null;
  currency: string;
  busy: boolean;
  save: (values: Record<string, string>) => void;
}>) {
  return (
    <form
      className="goal-form"
      onSubmit={(e) => {
        e.preventDefault();
        const values = Object.fromEntries(
          new FormData(e.currentTarget),
        ) as Record<string, string>;
        save({ ...values, currency });
      }}
    >
      <label>
        Target amount ({currency})
        <input
          name="target_amount"
          type="number"
          min="1"
          step="0.01"
          required
          defaultValue={goal?.target_amount}
        />
      </label>
      <label>
        Target date
        <input
          name="target_date"
          type="date"
          required
          defaultValue={goal?.target_date}
        />
      </label>
      <label>
        Monthly contribution ({currency})
        <input
          name="monthly_contribution"
          type="number"
          min="0"
          step="0.01"
          required
          defaultValue={goal?.monthly_contribution}
        />
      </label>
      <label>
        Assumed yearly return (%)
        <input
          name="planning_return_pct"
          type="number"
          min="0"
          max="30"
          step="0.01"
          required
          defaultValue={goal?.planning_return_pct}
        />
        <small>Your planning assumption, not a forecast.</small>
      </label>
      <label>
        Largest fall you can accept (%)
        <input
          name="max_drawdown_pct"
          type="number"
          min="0.01"
          max="100"
          step="0.01"
          required
          defaultValue={goal?.max_drawdown_pct}
        />
        <small>Used for a warning only. It does not limit losses.</small>
      </label>
      <button className="primary-button" disabled={busy}>
        {goal ? "Save changes" : "Save goal"}
      </button>
    </form>
  );
}

export default function GoalsClient() {
  const [data, setData] = useState<Progress | null>(null),
    [error, setError] = useState(""),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false);
  const reload = useCallback(
    async () => setData(await loadProgress()),
    [],
  );
  useEffect(() => {
    loadProgress()
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, []);
  const act = async (fn: () => Promise<string>) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const done = await fn();
      await reload();
      setMessage(done);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
      return false;
    } finally {
      setBusy(false);
    }
  };
  const goal = data?.goal ?? null,
    tracking = data?.tracking,
    performance = data?.performance,
    currency = data?.base_currency ?? "";
  const attemptFailed =
    data?.last_attempt && data.last_attempt.status !== "COMPLETE";
  return (
    <main className="shell goals">
      <h1>Goal progress</h1>
      <nav>
        <Link href="/">Home</Link> ·{" "}
        <Link href="/ideas">Rebalancing and growth ideas</Link> ·{" "}
        <Link href="/investment">Investment workspace</Link> ·{" "}
        <Link href="/automation">Automation</Link>
      </nav>
      {error && (
        <p role="alert" className="notice notice-warning">
          {error}
        </p>
      )}
      {message && (
        <p role="status" className="notice">
          {message}
        </p>
      )}
      {!data && !error && <p>Loading…</p>}
      {data && (
        <>
          <section className="panel">
            <h2>Where you are</h2>
            {goal && tracking && data.latest ? (
              <>
                <p className="goal-status">{STATUS[tracking.status]}</p>
                <p className="goal-figure">
                  <strong>{money(data.latest.total_value)}</strong> of{" "}
                  {money(goal.target_amount)} {currency} (
                  {percent(tracking.progress_pct)})
                </p>
                <progress
                  max={100}
                  value={Math.min(100, Number(tracking.progress_pct))}
                  aria-label="Progress to goal"
                />
                <p>
                  {tracking.months_left} months left, until {goal.target_date}.
                </p>
              </>
            ) : (
              <p>
                {!goal
                  ? "Set a goal below to start."
                  : goal.currency !== currency
                    ? "The household currency changed. Save the goal again."
                    : "Record net worth to see progress."}
              </p>
            )}
            <button
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  const r = await api<{ status: string }>("snapshots", "POST");
                  return r.status === "INCOMPLETE"
                    ? "Recorded, but some prices or balances are missing, so today's total is unknown."
                    : "Net worth recorded.";
                })
              }
            >
              Update prices and record net worth
            </button>
            {data.latest && (
              <p>
                Last known value:{" "}
                {new Date(data.latest.as_of).toLocaleString("en-US")}.
                {data.latest.status === "COST_ESTIMATE" &&
                  " Some holdings use purchase cost, not market price."}
                {data.latest.status === "DEGRADED" &&
                  " Some prices come from a source that is not verified."}
                {data.latest.cash_carried_forward.length > 0 &&
                  ` Cash in ${[...new Set(data.latest.cash_carried_forward)].join(", ")} has not been confirmed in the last day.`}
              </p>
            )}
            {data.fosun && data.fosun.status !== "NOT_CONNECTED" && (
              <p>
                Fosun:{" "}
                {data.fosun.last_sync
                  ? `${data.fosun.positions} holdings, last read ${new Date(data.fosun.last_sync).toLocaleString("en-US")}.`
                  : "no successful read yet."}
                {data.fosun.status === "SYNC_FAILED" &&
                  ` ! The latest read did not succeed (${data.fosun.error_code}); earlier data is kept.`}
                {data.fosun.status === "UNRESOLVED" &&
                  " ! Some holdings are not supported yet, such as options, so the latest read was not saved."}
              </p>
            )}
            {attemptFailed && data.last_attempt!.reasons.length > 0 && (
              <details>
                <summary>Data problems in the latest record</summary>
                <ul>
                  {[...new Set(data.last_attempt!.reasons)].map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              </details>
            )}
          </section>
          {data.alerts && (
            <AlertsPanel
              alerts={data.alerts}
              busy={busy}
              post={(path, body, done) =>
                void act(async () => {
                  await api(path, "POST", body);
                  return done;
                })
              }
            />
          )}
          {goal && tracking && tracking.months_left > 0 && (
            <section className="panel">
              <h2>What it would take</h2>
              <table>
                <thead>
                  <tr>
                    <th>If the yearly return is</th>
                    <th>Value on {goal.target_date}</th>
                    <th>Reaches goal</th>
                  </tr>
                </thead>
                <tbody>
                  {tracking.scenarios.map((s) => (
                    <tr key={s.annual_return_pct}>
                      <td>{percent(s.annual_return_pct)}</td>
                      <td>
                        {money(s.projected_value)} {currency}
                      </td>
                      <td>{s.reaches_target ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p>
                Arithmetic at a steady return with your monthly contribution.
                Real returns vary and can be negative.
              </p>
              {tracking.status === "BEHIND" && (
                <>
                  <p>
                    At your assumed {percent(goal.planning_return_pct)}, any one
                    of these closes the gap:
                  </p>
                  <ul>
                    <li>
                      Contribute{" "}
                      {money(tracking.required_monthly_contribution)} {currency}{" "}
                      a month instead of {money(goal.monthly_contribution)}.
                    </li>
                    <li>
                      {tracking.estimated_date
                        ? `Move the target date to about ${tracking.estimated_date.slice(0, 7)}.`
                        : "Moving the date alone does not reach this goal."}
                    </li>
                    <li>
                      Lower the target to{" "}
                      {money(tracking.scenarios.at(-1)?.projected_value)}{" "}
                      {currency}.
                    </li>
                  </ul>
                  <p>
                    {tracking.required_annual_return_pct
                      ? `Changing none of them would need ${percent(tracking.required_annual_return_pct)} every year.`
                      : "Changing none of them would need more than 100% every year."}{" "}
                    Taking more risk to catch up can put the goal further away.
                  </p>
                </>
              )}
            </section>
          )}
          <section className="panel">
            <h2>Results so far</h2>
            {performance?.status === "READY" ? (
              <>
                <dl className="goal-stats">
                  <div>
                    <dt>Money you added</dt>
                    <dd>
                      {money(performance.net_contributions)} {currency}
                    </dd>
                  </div>
                  <div>
                    <dt>Investment gain</dt>
                    <dd>
                      {money(performance.gain)} {currency}
                    </dd>
                  </div>
                  <div>
                    <dt>Return</dt>
                    <dd>{percent(performance.return_pct)}</dd>
                  </div>
                  <div>
                    <dt>Now below its peak by</dt>
                    <dd>{percent(performance.current_drawdown_pct)}</dd>
                  </div>
                  <div>
                    <dt>Largest fall</dt>
                    <dd>{percent(performance.max_drawdown_pct)}</dd>
                  </div>
                  {performance.annualized_return_pct && (
                    <div>
                      <dt>Return per year</dt>
                      <dd>{percent(performance.annualized_return_pct)}</dd>
                    </div>
                  )}
                </dl>
                {data.drawdown_exceeded && goal && (
                  <p className="notice notice-warning">
                    ! The current fall is larger than the{" "}
                    {percent(goal.max_drawdown_pct)} you said you can accept.
                  </p>
                )}
                <p>
                  From {performance.since} to{" "}
                  {performance.until}. The return is approximate
                  and leaves out money you added or took out.
                </p>
              </>
            ) : (
              <p>Return is not available yet.</p>
            )}
            {performance?.reasons.map((r) => (
              <p key={r}>{r}</p>
            ))}
            <ValueChart history={data.history} currency={currency} />
          </section>
          <section className="panel">
            <h2>Money in and out</h2>
            <p>
              Record money or existing holdings you add to, or take out of, the
              tracked accounts. Otherwise they look like gains or losses. This
              does not change your cash balance, and buying or selling inside an
              account does not count.
            </p>
            <form
              className="goal-form"
              onSubmit={(e) => {
                e.preventDefault();
                const form = e.currentTarget;
                const values = Object.fromEntries(
                  new FormData(form),
                ) as Record<string, string>;
                void act(async () => {
                  await api("flows", "POST", {
                    ...values,
                    currency,
                    occurred_at: new Date(values.occurred_at).toISOString(),
                  });
                  return "Entry recorded.";
                }).then((ok) => ok && form.reset());
              }}
            >
              <label>
                Type
                <select name="direction">
                  <option value="DEPOSIT">Added</option>
                  <option value="WITHDRAWAL">Taken out</option>
                </select>
              </label>
              <label>
                Amount ({currency})
                <input
                  name="amount"
                  type="number"
                  min="0.01"
                  step="0.01"
                  required
                />
              </label>
              <label>
                When
                <input
                  name="occurred_at"
                  type="datetime-local"
                  required
                  defaultValue={localNow()}
                />
              </label>
              <label>
                Note
                <input name="note" maxLength={500} />
              </label>
              <button disabled={busy}>Record</button>
            </form>
            {data.flows.length > 0 && (
              <div className="goal-table">
                <table>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Type</th>
                      <th>Amount</th>
                      <th>Note</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.flows.map((f) => (
                      <tr key={f.id}>
                        <td>
                          {new Date(f.occurred_at).toLocaleDateString("en-US")}
                        </td>
                        <td>
                          {f.direction === "DEPOSIT" ? "Added" : "Taken out"}
                        </td>
                        <td>
                          {money(f.amount)} {f.currency}
                        </td>
                        <td>{f.note}</td>
                        <td>
                          {!f.imported && (
                            <button
                              disabled={busy}
                              onClick={() =>
                                void act(async () => {
                                  await api(`flows/${f.id}/void`, "POST");
                                  return "Entry cancelled.";
                                })
                              }
                            >
                              Cancel entry
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="panel">
            <h2>{goal ? "Change the goal" : "Set a goal"}</h2>
            <GoalForm
              key={JSON.stringify(goal)}
              goal={goal}
              currency={currency}
              busy={busy}
              save={(values) =>
                void act(async () => {
                  await api("goal", "POST", values);
                  return "Goal saved.";
                })
              }
            />
          </section>
        </>
      )}
    </main>
  );
}
