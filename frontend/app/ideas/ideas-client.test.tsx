// Synthetic data only.
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import IdeasClient, { type Growth, type Rebalance } from "./ideas-client";

const row = {
  value: "0",
  out_of_range: false,
  new_money_buy: "0",
  sell: "0",
  buy: "0",
};
const rebalance: Rebalance = {
  as_of: "2026-12-01T00:00:00Z",
  base_currency: "USD",
  total_value: "1000.00",
  cash_value: "100.00",
  band_points: "5",
  status: "OUT_OF_RANGE",
  rows: [
    { ...row, symbol: "ZZA", weight_pct: "70.00", target_pct: "50.00", drift_points: "20.00", out_of_range: true, sell: "200" },
    { ...row, symbol: "ZZB", weight_pct: "20.00", target_pct: "50.00", drift_points: "-30.00", out_of_range: true, new_money_buy: "50", buy: "200" },
  ],
  monthly_new_money: "50",
  months_of_new_money: 8,
  warnings: ["ZZA would still be 55.56% of holdings, above your 40% limit."],
  policy_findings: [],
};
const growth: Growth = { exploration_limit_pct: "10", screen: null };
const result: NonNullable<Growth["screen"]> = {
  created_at: "2026-12-01T00:00:00Z",
  criteria: {
    min_revenue_musd: "500",
    min_annual_growth_pct: "15",
    min_quarter_growth_pct: "10",
    require_profit: false,
  },
  companies_checked: 4000,
  companies_passed: 1,
  fiscal_year: 2025,
  rows: [
    {
      cik: 1,
      symbol: "ZZG",
      name: "Synthetic Growth",
      industry: "Test",
      revenue: "900000000",
      annual_growth_pct: "30.00",
      previous_growth_pct: "25.00",
      quarter_growth_pct: "28.00",
      quarter_end: "2026-09-30",
      net_margin_pct: "12.00",
    },
  ],
};
function mock(first: Response | Rebalance) {
  const calls = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    if (String(url).includes("rebalance"))
      return first instanceof Response ? first : Response.json(first);
    return Response.json(init?.method === "POST" ? result : growth);
  });
  vi.stubGlobal("fetch", calls);
  return calls;
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows both options and what to check first", async () => {
  mock(rebalance);
  render(<IdeasClient />);
  await screen.findByText(/Some holdings are out of range/);
  expect(screen.getByText(/about 8 months/)).toBeTruthy();
  expect(screen.getByText("Option B: sell")).toBeTruthy();
  expect(screen.getByLabelText("Check first").textContent).toMatch(/40% limit/);
});

it("hides selling when nothing is over its range", async () => {
  mock({
    ...rebalance,
    status: "IN_RANGE",
    months_of_new_money: null,
    warnings: [],
    rows: [{ ...rebalance.rows[1], buy: "0", out_of_range: false }],
  });
  render(<IdeasClient />);
  await screen.findByText(/within range/);
  expect(screen.queryByText("Option B: sell")).toBeNull();
});

it("explains why rebalancing is unavailable", async () => {
  mock(
    Response.json({ detail: "Publish an Investment Policy first" }, { status: 409 }),
  );
  render(<IdeasClient />);
  expect((await screen.findByRole("alert")).textContent).toMatch(
    /Publish an Investment Policy first/,
  );
});

it("runs the screen with the chosen rules and marks unknown figures", async () => {
  const calls = mock(rebalance);
  render(<IdeasClient />);
  await userEvent.click(await screen.findByLabelText("Must be profitable"));
  await userEvent.click(screen.getByRole("button", { name: "Run screen" }));
  await screen.findByText("ZZG");
  const post = calls.mock.calls.find(([, init]) => init?.method === "POST");
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({
    min_revenue_musd: "500",
    min_annual_growth_pct: "15",
    min_quarter_growth_pct: "10",
    require_profit: false,
  });
  expect(screen.getAllByText("Unknown").length).toBe(3);
  expect(screen.getByText(/limits exploratory money to 10.0%/)).toBeTruthy();
});
