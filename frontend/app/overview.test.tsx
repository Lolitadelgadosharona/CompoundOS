// Synthetic data only.
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import SiteNavigation from "../components/site-navigation";
import type { Progress } from "./goals/goals-client";
import OverviewClient, { type Overview } from "./overview-client";

let path = "/";
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ usePathname: () => path, useRouter: () => ({ refresh }) }));

const overview: Overview = {
  base_currency: "USD",
  status: "COMPLETE",
  total_value: "1200.00",
  cash_value: "200.00",
  cash_pct: "16.67",
  holdings: [
    { id: "a", symbol: "ZZA", name: "Synthetic A", value: "1000.00", weight_pct: "83.33", target_pct: "60.00" },
  ],
  setup: { goal: true, policy: true, holdings: true, targets: true, daily: true },
};
const progress: Progress = {
  base_currency: "USD",
  goal: {
    target_amount: "4800",
    currency: "USD",
    target_date: "2036-01-01",
    monthly_contribution: "10",
    planning_return_pct: "6",
    max_drawdown_pct: "20",
  },
  latest: { as_of: "2026-12-02T00:00:00Z", status: "COMPLETE", total_value: "1100.00", cash_carried_forward: [] },
  last_attempt: null,
  tracking: {
    status: "BEHIND",
    progress_pct: "25.00",
    months_left: 100,
    scenarios: [],
    required_monthly_contribution: null,
    required_annual_return_pct: null,
    estimated_date: null,
  },
  performance: { status: "UNAVAILABLE", reasons: [] },
  drawdown_exceeded: null,
  history: [
    { date: "2026-12-01", status: "COMPLETE", total_value: "1150.00" },
    { date: "2026-12-02", status: "COMPLETE", total_value: "1100.00" },
  ],
  flows: [],
  alerts: {
    active: [{ kind: "concentration", key: "a", detail: "ZZA is above your limit." }],
    not_checked: [],
    accounts: [],
    notifications: { channel: null, enabled: false, quiet_hours: null },
  },
};
function mock(o: Overview | null, p: Progress = progress) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: RequestInfo | URL) =>
      o === null
        ? Response.json({ detail: "Configure household first" }, { status: 404 })
        : Response.json(String(url).includes("overview") ? o : p),
    ),
  );
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  path = "/";
});

it("shows the total, goal, alerts and the mix against targets", async () => {
  mock(overview);
  const { container } = render(<OverviewClient />);
  await screen.findByText("! Behind the goal");
  expect(container.querySelector(".hero-figure")!.textContent).toBe("1,200 USD");
  expect(screen.getByText(/−50 from Dec 1, 2026 to Dec 2, 2026, including money added/)).toBeTruthy();
  expect(screen.getByText("25.0%")).toBeTruthy();
  expect(screen.getByText(/ZZA is above your limit/)).toBeTruthy();
  expect(screen.getByText("83.3%")).toBeTruthy();
  expect(screen.getByText("target 60.0%")).toBeTruthy();
  expect(screen.queryByText(/Get started/)).toBeNull();
});

it("says when the total is an older one", async () => {
  mock({
    ...overview,
    total_value: null,
    cash_value: null,
    cash_pct: null,
    holdings: [{ ...overview.holdings[0], value: null, weight_pct: null }],
  });
  const { container } = render(<OverviewClient />);
  await screen.findByText(/Last known on .* Some prices are missing now/);
  expect(container.querySelector(".hero-figure")!.textContent).toBe("1,100 USD");
  expect(screen.getByText("No price")).toBeTruthy();
});

it("lists the setup steps and points to the first one missing", async () => {
  mock(
    {
      ...overview,
      total_value: null,
      cash_value: null,
      cash_pct: null,
      holdings: [],
      setup: { goal: true, policy: false, holdings: false, targets: false, daily: false },
    },
    { ...progress, latest: null, tracking: null, history: [] },
  );
  render(<OverviewClient />);
  await screen.findByText("1 of 5 done");
  const start = screen.getByText("Start");
  expect(start.getAttribute("href")).toBe("/policy");
  expect(screen.getByText("Not known yet")).toBeTruthy();
});

it("starts with the household profile when there is none", async () => {
  mock(null);
  render(<OverviewClient />);
  const link = await screen.findByText("Create household profile");
  expect(link.getAttribute("href")).toBe("/household");
});

it("marks the current page and hides the menu on the sign-in page", () => {
  path = "/goals";
  const { rerender } = render(<SiteNavigation />);
  expect(screen.getByText("Goal").getAttribute("aria-current")).toBe("page");
  expect(screen.getByText("Overview").getAttribute("aria-current")).toBeNull();
  path = "/sign-in";
  rerender(<SiteNavigation />);
  expect(screen.queryByText("Overview")).toBeNull();
});

it("switches the language and remembers it", () => {
  render(<SiteNavigation />);
  screen.getByText("中文").click();
  expect(document.cookie).toContain("compoundos_language=zh");
  expect(refresh).toHaveBeenCalledOnce();
});
