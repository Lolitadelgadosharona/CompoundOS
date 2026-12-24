export type Match = { symbol: string; name: string; exchange: string; type: string };
export type ReviewItem = {
  symbol: string;
  verdict: "RECOMMEND" | "WATCH" | "REJECT";
  role: "CORE" | "GROWTH" | "DEFENSIVE";
  reasons: string[];
  risks: string[];
  change_mind: string;
  confidence: "LOW" | "MEDIUM" | "HIGH";
  sources: { url: string; title: string }[];
  horizon?: "LONG_TERM" | "TREND" | "NONE";
};
export type PlanReview = {
  verdict: "AGREE" | "CAUTION" | "DISAGREE";
  option: "A" | "B" | "NONE";
  reasons: string[];
  risks: string[];
  confidence: "LOW" | "MEDIUM" | "HIGH";
  sources: { url: string; title: string }[];
  summary: string;
};
export type DayReview = {
  verdict: "CALM" | "LOOK" | "ACT";
  summary: string;
  points: { title: string; detail: string; action: string }[];
  sources: { url: string; title: string }[];
};
export type Facts = {
  symbol: string;
  name: string;
  currency: string;
  price: string;
  price_as_of: string;
  year_change_pct: string | null;
  largest_fall_pct: string;
  trend?: {
    signal: "NEW_UPTREND" | "NEW_HIGH" | "UPTREND" | "NONE";
    above_200_day_average_pct: number;
    below_year_high_pct: number;
    six_month_change_pct: number;
  } | null;
};
export type Scan = { companies_listed: number; companies_checked: number; companies_passed: number; prices_found: number; new_trends: number };
export type Kind = "RECOMMENDATIONS" | "INSTRUMENT" | "REBALANCE" | "DAILY" | "SCAN";
type Attempt = { id: string; status: "RUNNING" | "DONE" | "FAILED"; error: string | null; created_at: string };
export type Review = Attempt & {
  sent: { candidates?: Facts[]; note?: string; scan?: Scan };
  result: { reviews: ReviewItem[]; summary: string } | PlanReview | DayReview;
  model: string;
};
export type ReviewView = { ready: boolean; latest: Attempt | null; review: Review | null; changed: boolean; old: boolean };

export async function advice<T>(path: string, options: { body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  const { body, signal } = options;
  const response = await fetch(`/api/advice/${path}`, {
    method: body === undefined ? "GET" : "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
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
