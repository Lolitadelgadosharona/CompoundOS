"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { advice, type DayReview, type Facts, type Kind, type PlanReview, type Review, type ReviewItem, type ReviewView } from "../lib/advice-api";
import { locale } from "../lib/i18n";

const VERDICT = { RECOMMEND: "Recommended", WATCH: "Wait and watch", REJECT: "Not recommended" };
const PLAN = { AGREE: "Claude agrees with this plan", CAUTION: "Claude advises caution", DISAGREE: "Claude disagrees with this plan" };
const OPTION = { A: "Claude prefers option A.", B: "Claude prefers option B.", NONE: "Claude prefers neither option." };
const ROLE = { CORE: "Long-term core", GROWTH: "Growth, higher risk", DEFENSIVE: "Defensive" };
const CONFIDENCE = { LOW: "Low confidence", MEDIUM: "Medium confidence", HIGH: "High confidence" };
const HORIZON = { LONG_TERM: "Could be held for years", TREND: "Depends on the recent trend", NONE: "" };
const SIGNAL = { NEW_UPTREND: "Uptrend just started", NEW_HIGH: "First one-year high in two months", UPTREND: "In an uptrend", NONE: "No uptrend" };
const DAY = { CALM: "Nothing needs you today", LOOK: "Worth a look", ACT: "Needs your decision" };
const SIGN = { RECOMMEND: "✓", WATCH: "–", REJECT: "✕", AGREE: "✓", CAUTION: "!", DISAGREE: "✕", CALM: "✓", LOOK: "–", ACT: "!" };

/** The newest review of one subject, refreshed while Claude is working. */
function useReview(kind: Kind, subject: string) {
  const [view, setView] = useState<ReviewView | null>(null),
    [error, setError] = useState("");
  const path = `review?kind=${kind}&subject=${encodeURIComponent(subject)}`;
  const load = useCallback(
    () =>
      advice<ReviewView>(path)
        .then((v) => {
          setView(v);
          setError("");
        })
        .catch((e) => setError(e instanceof Error ? e.message : "Request failed")),
    [path],
  );
  const running = view?.latest?.status === "RUNNING";
  useEffect(() => {
    void load();
    if (!running) return;
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [load, running]);
  const start = useCallback(async () => {
    try {
      await advice("review", { body: { kind, subject } });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    }
  }, [kind, subject, load]);
  return { view, error, running, start };
}

const percent = (v: string | null) => (v === null ? "Unknown" : `${Number(v).toFixed(1)}%`);

function Points({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <>
      <h4>{title}</h4>
      <ul translate="no">
        {items.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
    </>
  );
}

function Sources({ items }: { items: ReviewItem["sources"] }) {
  if (!items.length) return <p className="review-meta">Claude named no web page as a source.</p>;
  return (
    <p className="review-meta">
      Sources:{" "}
      {items.map((s, i) => (
        <span key={s.url}>
          {i > 0 && " · "}
          <a href={s.url} target="_blank" rel="noreferrer" translate="no">
            {s.title || s.url}
          </a>
        </span>
      ))}
    </p>
  );
}

function Card({ item, facts, link }: { item: ReviewItem; facts?: Facts; link: boolean }) {
  const name = (
    <>
      <span translate="no">{item.symbol}</span> <span translate="no">{facts?.name}</span>
    </>
  );
  return (
    <article className={`review-card review-${item.verdict.toLowerCase()}`}>
      <h3>{link ? <Link href={`/stock?symbol=${encodeURIComponent(item.symbol)}`}>{name}</Link> : name}</h3>
      <p className="review-tags">
        <strong>
          {SIGN[item.verdict]} {VERDICT[item.verdict]}
        </strong>
        <span>{ROLE[item.role]}</span>
        <span>{CONFIDENCE[item.confidence]}</span>
        {item.horizon && item.horizon !== "NONE" && <span>{HORIZON[item.horizon]}</span>}
      </p>
      {facts?.trend && (
        <p className="review-meta">
          <span>{SIGNAL[facts.trend.signal]}</span> · <span>Change over 6 months</span>{" "}
          {percent(String(facts.trend.six_month_change_pct))} · <span>Below its one-year high</span>{" "}
          {percent(String(facts.trend.below_year_high_pct))}
        </p>
      )}
      {link && facts && (
        <p className="review-meta">
          <span>
            {facts.price_as_of}: {facts.currency} {Number(facts.price).toLocaleString(locale())}
          </span>{" "}
          · <span>Change over 1 year</span> {percent(facts.year_change_pct)} · <span>Largest fall in the year</span>{" "}
          {percent(facts.largest_fall_pct)}
        </p>
      )}
      <Points title="Reasons" items={item.reasons} />
      <Points title="Risks" items={item.risks} />
      {item.change_mind.trim() && <Points title="What would change this view" items={[item.change_mind]} />}
      <Sources items={item.sources} />
    </article>
  );
}

function Picks({ review, single }: { review: Review; single: boolean }) {
  const { reviews, summary } = review.result as { reviews: ReviewItem[]; summary: string };
  const facts = (symbol: string) => review.sent.candidates?.find((c) => c.symbol === symbol);
  if (single) return <Card item={reviews[0]} link={false} />;
  const recommended = reviews.filter((r) => r.verdict === "RECOMMEND");
  const others = reviews.filter((r) => r.verdict !== "RECOMMEND").sort((a, b) => (a.verdict < b.verdict ? 1 : -1));
  const missing = (review.sent.candidates ?? []).filter((c) => !reviews.some((r) => r.symbol === c.symbol));
  return (
    <>
      <p translate="no">{summary}</p>
      {review.sent.scan && (
        <p className="review-meta">
          {review.sent.scan.companies_checked.toLocaleString(locale())} US companies checked,{" "}
          {review.sent.scan.companies_passed.toLocaleString(locale())} passed on growth and profit,{" "}
          {review.sent.scan.new_trends.toLocaleString(locale())} of them with a new trend.
        </p>
      )}
      {review.sent.note && <p className="notice notice-warning">{review.sent.note}</p>}
      {recommended.length ? (
        <div className="review-cards">
          {recommended.map((r) => (
            <Card key={r.symbol} item={r} facts={facts(r.symbol)} link />
          ))}
        </div>
      ) : (
        <p>
          <strong>Claude recommends none of the candidates now.</strong>
        </p>
      )}
      {others.length > 0 && (
        <details>
          <summary>Reviewed but not recommended ({others.length})</summary>
          <div className="goal-table goal-table-full">
            <table>
              <thead>
                <tr>
                  <th>Stock or fund</th>
                  <th>Verdict</th>
                  <th>Reasons</th>
                </tr>
              </thead>
              <tbody>
                {others.map((r) => (
                  <tr key={r.symbol}>
                    <td>
                      <Link href={`/stock?symbol=${encodeURIComponent(r.symbol)}`} translate="no">
                        {r.symbol}
                      </Link>
                      <br />
                      <small translate="no">{facts(r.symbol)?.name}</small>
                    </td>
                    <td>{VERDICT[r.verdict]}</td>
                    <td className="review-text" translate="no">
                      {r.reasons.join(" ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {missing.length > 0 && (
        <p className="review-meta">
          Claude did not review: <span translate="no">{missing.map((c) => c.symbol).join(", ")}</span>
        </p>
      )}
    </>
  );
}

function Plan({ result }: { result: PlanReview }) {
  return (
    <article className={`review-card review-${result.verdict.toLowerCase()}`}>
      <p className="review-tags">
        <strong>
          {SIGN[result.verdict]} {PLAN[result.verdict]}
        </strong>
        <span>{OPTION[result.option]}</span>
        <span>{CONFIDENCE[result.confidence]}</span>
      </p>
      <p translate="no">{result.summary}</p>
      <Points title="Reasons" items={result.reasons} />
      <Points title="Risks" items={result.risks} />
      <Sources items={result.sources} />
    </article>
  );
}

function Day({ result }: { result: DayReview }) {
  return (
    <article className={`review-card review-${result.verdict.toLowerCase()}`}>
      <p className="review-tags">
        <strong>
          {SIGN[result.verdict]} {DAY[result.verdict]}
        </strong>
      </p>
      <p translate="no">{result.summary}</p>
      {result.points.map((p) => (
        <div key={p.title} translate="no">
          <h4>{p.title}</h4>
          <p>{p.detail}</p>
          <p>→ {p.action}</p>
        </div>
      ))}
      <Sources items={result.sources} />
    </article>
  );
}

const SENT: Record<Kind, string> = {
  RECOMMENDATIONS:
    "Sent to Claude: the candidate list with prices and filing figures, your years to the goal, planned return, accepted fall and exploratory limit. No amounts, accounts or holdings.",
  INSTRUMENT:
    "Sent to Claude: this stock or fund with its price facts, your years to the goal, planned return, accepted fall and exploratory limit. No amounts, accounts or holdings.",
  REBALANCE:
    "Sent to Claude: the symbols you hold or target, their shares in percent, the plan and its warnings, and your goal in years and percent. No amounts or account names.",
  SCAN:
    "Sent to Claude: the candidates with prices, trends and filing figures, your years to the goal, planned return, accepted fall and exploratory limit. No amounts, accounts or holdings.",
  DAILY:
    "Sent to Claude: your holdings and cash in percent, their recent price moves, progress to your goal and the alerts. No amounts or account names.",
};
const BUTTON: Record<Kind, string> = {
  RECOMMENDATIONS: "Find candidates and ask Claude",
  INSTRUMENT: "Ask Claude to review it",
  REBALANCE: "Ask Claude to review the plan",
  SCAN: "Scan US companies now",
  DAILY: "Ask Claude to check today",
};

/** With `auto`, Claude starts by itself unless a recent review exists or the last try failed. */
export default function ClaudeReview({ kind, subject = "", auto = false }: { kind: Kind; subject?: string; auto?: boolean }) {
  const { view, error, running, start } = useReview(kind, subject);
  const [sending, setSending] = useState(false);
  const tried = useRef(false);
  const due = auto && !!view?.ready && (!view.review || view.old) && (!view.latest || view.latest.status === "DONE");
  useEffect(() => {
    if (!due || tried.current) return;
    tried.current = true;
    void start();
  }, [due, start]);
  if (!view) return error ? <p role="alert">{error}</p> : <p role="status">Loading…</p>;
  const { review, latest } = view;
  return (
    <div className="claude-review">
      {!review && !running && kind !== "DAILY" && (
        <p className="review-unreviewed">
          <strong>! Not reviewed by Claude, so nothing here is a recommendation.</strong>
        </p>
      )}
      {review && (view.changed || view.old) && (
        <p className="notice notice-warning">
          {view.changed
            ? "The plan has changed since Claude reviewed it. Ask for a new review before acting."
            : "This review is more than 30 days old. Ask for a new one before acting."}
        </p>
      )}
      {review &&
        (kind === "DAILY" ? (
          <Day result={review.result as DayReview} />
        ) : kind === "REBALANCE" ? (
          <Plan result={review.result as PlanReview} />
        ) : (
          <Picks review={review} single={kind === "INSTRUMENT"} />
        ))}
      {review && (
        <p className="review-meta">
          Reviewed on {new Date(review.created_at).toLocaleString(locale())} · <span translate="no">{review.model}</span>
        </p>
      )}
      {latest?.status === "FAILED" && (
        <p className="notice notice-warning" role="alert">
          {latest.error}
        </p>
      )}
      {error && (
        <p className="notice notice-warning" role="alert">
          {error}
        </p>
      )}
      {running ? (
        <p role="status">Claude is reviewing. This takes a few minutes; you can leave this page.</p>
      ) : view.ready ? (
        <>
          <button
            className={review ? "secondary-button" : "primary-button"}
            disabled={sending}
            onClick={() => {
              setSending(true);
              void start().finally(() => setSending(false));
            }}
          >
            {review ? "Ask for a new review" : BUTTON[kind]}
          </button>
          <p className="review-meta">{SENT[kind]} Reviews use your Claude plan, not the paid API.</p>
        </>
      ) : (
        <div className="notice">
          <p>Claude is not connected yet.</p>
          <p>
            Run this command in Terminal and sign in with your Claude account. Reviews use your Claude plan, not the
            paid API.
          </p>
          <code translate="no">claude auth login</code>
        </div>
      )}
    </div>
  );
}
