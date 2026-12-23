// Synthetic data only.
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import GoalsClient, { type Progress } from "./goals-client";

const base: Progress = {
  base_currency: "USD",
  goal: null,
  latest: null,
  last_attempt: null,
  tracking: null,
  performance: { status: "UNAVAILABLE", reasons: ["Needs two days"] },
  drawdown_exceeded: null,
  history: [],
  flows: [],
};
const behind: Progress = {
  ...base,
  goal: {
    target_amount: "500000.00",
    currency: "USD",
    target_date: "2036-12-01",
    monthly_contribution: "100.00",
    planning_return_pct: "6.00",
    max_drawdown_pct: "20.00",
  },
  latest: {
    as_of: "2026-12-02T00:00:00Z",
    status: "COMPLETE",
    total_value: "100000.00",
    cash_carried_forward: [],
  },
  tracking: {
    status: "BEHIND",
    progress_pct: "20.00",
    months_left: 120,
    scenarios: [
      {
        annual_return_pct: "6.00",
        projected_value: "195000.00",
        reaches_target: false,
      },
    ],
    required_monthly_contribution: "1975.00",
    required_annual_return_pct: "16.50",
    estimated_date: "2050-01-01",
  },
  history: [
    { date: "2026-12-01", status: "COMPLETE", total_value: "99000.00" },
    { date: "2026-12-02", status: "INCOMPLETE", total_value: null },
    { date: "2026-12-03", status: "COMPLETE", total_value: "100000.00" },
  ],
};
function mock(data: Progress, failure?: { status: number; detail: unknown }) {
  const calls = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) =>
    failure && init?.method === "POST"
      ? Response.json({ detail: failure.detail }, { status: failure.status })
      : Response.json(data),
  );
  vi.stubGlobal("fetch", calls);
  return calls;
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("starts with an empty goal form and no invented numbers", async () => {
  mock(base);
  render(<GoalsClient />);
  await screen.findByText("Set a goal below to start.");
  expect(screen.getByText("Return is not available yet.")).toBeTruthy();
  expect(screen.queryByText("What it would take")).toBeNull();
});

it("offers ways to close a gap and warns against more risk", async () => {
  mock(behind);
  const { container } = render(<GoalsClient />);
  await screen.findByText(/Behind the goal/);
  expect(screen.getByText(/Contribute 1,975 USD/)).toBeTruthy();
  expect(screen.getByText(/about 2050-01/)).toBeTruthy();
  expect(screen.getByText(/more risk to catch up/)).toBeTruthy();
  // The unknown day splits the line in two and reads as unknown in the table.
  const path = container.querySelector(".goal-chart path")!.getAttribute("d")!;
  expect(path.match(/M/g)).toHaveLength(2);
  expect(screen.getByText("Unknown")).toBeTruthy();
});

it("sends the goal in the household currency", async () => {
  const calls = mock(base);
  render(<GoalsClient />);
  await userEvent.type(
    await screen.findByLabelText(/Target amount/),
    "500000",
  );
  await userEvent.type(screen.getByLabelText(/Target date/), "2036-12-01");
  await userEvent.type(screen.getByLabelText(/Monthly contribution/), "100");
  await userEvent.type(screen.getByLabelText(/Assumed yearly return/), "6");
  await userEvent.type(screen.getByLabelText(/Largest fall/), "20");
  await userEvent.click(screen.getByRole("button", { name: "Save goal" }));
  await screen.findByText("Goal saved.");
  const post = calls.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(String(post[0])).toBe("/api/wealth/goal");
  expect(JSON.parse(String(post[1]!.body))).toMatchObject({
    target_amount: "500000",
    currency: "USD",
    planning_return_pct: "6",
  });
});

it("says when the latest Fosun read failed and older data is kept", async () => {
  mock({
    ...behind,
    fosun: {
      status: "SYNC_FAILED",
      last_sync: "2026-12-01T00:00:00Z",
      positions: 3,
      error_code: "FOSUN_RATE_LIMITED",
    },
  });
  render(<GoalsClient />);
  expect((await screen.findByText(/Fosun:/)).textContent).toMatch(
    /3 holdings.*FOSUN_RATE_LIMITED.*earlier data is kept/,
  );
});

const alerts: NonNullable<Progress["alerts"]> = {
  active: [
    { kind: "concentration", key: "a", detail: "ZZA is 70.00% of your holdings." },
  ],
  not_checked: [{ kind: "drift", reason: "Choose a purpose for each account below." }],
  accounts: [{ id: "acc", name: "Synthetic", purpose: "OTHER" }],
  notifications: { supported: true, enabled: false, quiet_hours: null },
};

it("lists alerts and the checks that did not run", async () => {
  mock({ ...behind, alerts });
  render(<GoalsClient />);
  expect((await screen.findByLabelText("Active alerts")).textContent).toMatch(
    /Too much in one holding.*70.00%/,
  );
  expect(screen.getByLabelText("Not checked").textContent).toMatch(
    /Choose a purpose/,
  );
  expect(screen.queryByText(/Every check ran/)).toBeNull();
});

it("saves an account purpose and turns on notifications", async () => {
  const calls = mock({ ...behind, alerts });
  render(<GoalsClient />);
  await userEvent.selectOptions(
    await screen.findByLabelText("Synthetic"),
    "CORE",
  );
  await screen.findByText("Account purpose saved.");
  await userEvent.click(
    screen.getByRole("button", { name: "Turn on Mac notifications" }),
  );
  await screen.findByText("Mac notifications are on.");
  const posts = calls.mock.calls.filter(([, init]) => init?.method === "POST");
  expect(posts.map(([url]) => String(url))).toEqual([
    "/api/wealth/accounts/acc/purpose",
    "/api/wealth/notifications",
  ]);
  expect(JSON.parse(String(posts[0][1]?.body))).toEqual({ purpose: "CORE" });
  expect(JSON.parse(String(posts[1][1]?.body)).enabled).toBe(true);
});

it("shows a readable server error", async () => {
  mock(base, {
    status: 422,
    detail: "Add an account with holdings or cash before recording net worth",
  });
  render(<GoalsClient />);
  await userEvent.click(
    await screen.findByRole("button", { name: /record net worth/ }),
  );
  expect((await screen.findByRole("alert")).textContent).toMatch(
    /Add an account/,
  );
});
