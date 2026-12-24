// Synthetic data only.
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import ClaudeReview from "./claude-review";
import InstrumentSearch from "./instrument-search";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const api = (answer: (url: string, init?: RequestInit) => unknown) => {
  const calls = vi.fn(async (url: string, init?: RequestInit) => Response.json(answer(url, init)));
  vi.stubGlobal("fetch", calls);
  return calls;
};
const match = (symbol: string) => ({ symbol, name: `Synthetic ${symbol}`, exchange: "TEST", type: "ETF" });

it("suggests while typing and picks with the keyboard", async () => {
  const user = userEvent.setup();
  const calls = api(() => ({ matches: [match("ZZA"), match("ZZB")] }));
  const pick = vi.fn();
  render(<InstrumentSearch label="Find" onPick={pick} />);
  const box = screen.getByRole("combobox", { name: "Find" });
  await user.type(box, "zz");
  await screen.findByRole("option", { name: /ZZA/ });
  expect(calls).toHaveBeenCalledTimes(1); // one search after a pause, not one per key
  await user.keyboard("{ArrowDown}{Enter}");
  expect(pick).toHaveBeenCalledWith(match("ZZB"));
  expect(screen.queryByRole("listbox")).toBeNull();
});

it("searches pinyin while an input method is still open", async () => {
  const calls = api(() => ({ matches: [match("ZZA")] }));
  const pick = vi.fn();
  render(<InstrumentSearch label="Find" onPick={pick} />);
  const box = screen.getByRole("combobox");
  fireEvent.compositionStart(box);
  fireEvent.change(box, { target: { value: "teng xun" } });
  await screen.findByRole("option", { name: /ZZA/ });
  expect(calls.mock.calls[0][0]).toContain("teng%20xun");
  // The Enter that ends a word in Safari must not open the first match.
  fireEvent.keyDown(box, { key: "Enter", keyCode: 229 });
  expect(pick).not.toHaveBeenCalled();
});

it("opens the first match when Enter came before the answer", async () => {
  api(() => ({ matches: [match("ZZA"), match("ZZB")] }));
  const pick = vi.fn();
  render(<InstrumentSearch label="Find" onPick={pick} />);
  await userEvent.type(screen.getByRole("combobox"), "zz{Enter}");
  await waitFor(() => expect(pick).toHaveBeenCalledWith(match("ZZA")));
});

it("says what to try when nothing is found", async () => {
  api(() => ({ matches: [] }));
  render(<InstrumentSearch label="Find" onPick={() => {}} />);
  await userEvent.type(screen.getByRole("combobox"), "zz{Enter}");
  expect(await screen.findByText(/Nothing found/)).toBeTruthy();
});

it("says when search fails", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ detail: "Search is unavailable now." }, { status: 422 }));
  render(<InstrumentSearch label="Find" onPick={() => {}} />);
  await userEvent.type(screen.getByRole("combobox"), "zz");
  expect(await screen.findByText("Search is unavailable now.")).toBeTruthy();
});

const none = { ready: true, latest: null, review: null, changed: false, old: false };
const item = (symbol: string, verdict: string) => ({
  symbol,
  verdict,
  role: "CORE",
  reasons: [`${symbol} reason`],
  risks: [`${symbol} risk`],
  change_mind: "",
  confidence: "MEDIUM",
  sources: [{ url: "https://example.com/a", title: "Fund page" }],
});
const facts = (symbol: string) => ({
  symbol, name: `Synthetic ${symbol}`, currency: "USD", price: "10.00", price_as_of: "2026-12-01",
  year_change_pct: null, largest_fall_pct: "5.0",
});
const done = {
  id: "1", status: "DONE", error: null, created_at: "2026-12-01T00:00:00Z", model: "claude-test",
  sent: { candidates: [facts("ZZA"), facts("ZZB"), facts("ZZC")] },
  result: { summary: "Overall", reviews: [item("ZZA", "RECOMMEND"), item("ZZB", "REJECT")] },
};

it("calls nothing recommended before a review, and starts one only on request", async () => {
  let started = false;
  const calls = api((_, init) => {
    if (init?.method === "POST") started = true;
    return started ? { ...none, latest: { ...done, status: "RUNNING" } } : none;
  });
  render(<ClaudeReview kind="RECOMMENDATIONS" />);
  expect(await screen.findByText(/Not reviewed by Claude/)).toBeTruthy();
  expect(calls.mock.calls.every(([, init]) => init?.method === "GET")).toBe(true);
  await userEvent.click(screen.getByRole("button", { name: "Find candidates and ask Claude" }));
  expect(await screen.findByText(/Claude is reviewing/)).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
});

it("keeps recommendations apart from what Claude turned down", async () => {
  api(() => ({ ...none, latest: done, review: done }));
  render(<ClaudeReview kind="RECOMMENDATIONS" />);
  expect(await screen.findByText("✓ Recommended")).toBeTruthy();
  expect(screen.getAllByRole("article")).toHaveLength(1);
  expect(screen.getByText("ZZA risk")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Fund page" }).getAttribute("href")).toBe("https://example.com/a");
  expect(screen.getByText("Reviewed but not recommended (1)")).toBeTruthy();
  expect(screen.getByText("ZZC")).toBeTruthy(); // never silently dropped
});

it("shows a failure and warns about a changed plan", async () => {
  const plan = {
    ...done,
    result: { verdict: "AGREE", option: "A", reasons: ["fine"], risks: [], confidence: "LOW", sources: [], summary: "ok" },
  };
  api(() => ({ ...none, changed: true, review: plan, latest: { ...done, status: "FAILED", error: "Claude is unavailable." } }));
  render(<ClaudeReview kind="REBALANCE" subject="5" />);
  expect((await screen.findByRole("alert")).textContent).toBe("Claude is unavailable.");
  expect(screen.getByText(/plan has changed/)).toBeTruthy();
  expect(screen.getByText("✓ Claude agrees with this plan")).toBeTruthy();
});

it("explains how to connect Claude and offers no review without it", async () => {
  api(() => ({ ...none, ready: false }));
  render(<ClaudeReview kind="INSTRUMENT" subject="ZZA" />);
  expect(await screen.findByText(/claude auth login/)).toBeTruthy();
  await waitFor(() => expect(screen.queryByRole("button")).toBeNull());
});

it("starts by itself only when that is wanted, and never twice after a failure", async () => {
  const posts = (calls: ReturnType<typeof api>) => calls.mock.calls.filter(([, i]) => i?.method === "POST").length;
  let calls = api(() => none);
  render(<ClaudeReview kind="INSTRUMENT" subject="ZZA" auto />);
  await waitFor(() => expect(posts(calls)).toBe(1));
  await screen.findByRole("button");
  expect(posts(calls)).toBe(1);
  for (const view of [
    { ...none, latest: { ...done, status: "FAILED", error: "x" } },
    { ...none, latest: done, review: done },
    { ...none, ready: false },
  ]) {
    cleanup();
    calls = api(() => view);
    render(<ClaudeReview kind="RECOMMENDATIONS" auto />);
    await screen.findByText(/^x$|^Overall$|not connected/);
    expect(posts(calls)).toBe(0);
  }
});

it("shows the daily check", async () => {
  const day = {
    ...done,
    sent: {},
    result: { verdict: "LOOK", summary: "Quiet day", points: [{ title: "ZZA fell", detail: "Results", action: "Read them" }], sources: [] },
  };
  api(() => ({ ...none, latest: day, review: day }));
  render(<ClaudeReview kind="DAILY" subject="2026-12-01" auto />);
  expect(await screen.findByText("– Worth a look")).toBeTruthy();
  expect(screen.getByText("ZZA fell")).toBeTruthy();
});

it("shows what the market scan checked and why a company stands out", async () => {
  const trend = { signal: "NEW_UPTREND", above_200_day_average_pct: 12, below_year_high_pct: 3, six_month_change_pct: 25 };
  const review = {
    id: "1", status: "DONE", error: null, created_at: "2026-12-23T22:00:00Z", model: "claude-opus-test",
    sent: {
      candidates: [{ symbol: "ZZA", name: "Synthetic", currency: "USD", price: "10", price_as_of: "2026-12-23", year_change_pct: "5", largest_fall_pct: "9", trend }],
      scan: { companies_listed: 6000, companies_checked: 4400, companies_passed: 400, prices_found: 402, new_trends: 30 },
    },
    result: {
      summary: "x",
      reviews: [{ symbol: "ZZA", verdict: "RECOMMEND", role: "GROWTH", horizon: "LONG_TERM", reasons: ["a", "b"], risks: ["c"], change_mind: "", confidence: "LOW", sources: [] }],
    },
  };
  api(() => ({ ready: true, latest: review, review, changed: false, old: false }));
  render(<ClaudeReview kind="SCAN" />);
  expect(await screen.findByText("Uptrend just started")).toBeTruthy();
  expect(screen.getByText("Could be held for years")).toBeTruthy();
  expect(screen.getByText(/4,400 US companies checked, 400 passed/)).toBeTruthy();
  expect(screen.getByText(/25\.0%/)).toBeTruthy();
});
