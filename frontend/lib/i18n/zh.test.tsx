// Every piece of interface text needs Chinese in zh.json. Synthetic text only.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { extract } from "./extract";
import { setLanguage, t } from "./index";
import zh from "./zh.json";

const ROOT = join(__dirname, "../..");
// Shown the same in both languages, or never shown.
const SAME = new Set(
  ("CompoundOS UTC USD CNY CORE VTI QQQ VXUS SGOV GET POST PUT PATCH DELETE STOCK DEPOSIT WITHDRAWAL BEHIND NFKC " +
    "X-API-Key Content-Type Input AbortError DecisionApiError AutomationApiError AutomationNetworkError " +
    "CommitteeApiError CommitteeNetworkError GuardianApiError GuardianNetworkError HealthError PolicyApiError " +
    "PolicyNetworkError PortfolioApiError PortfolioNetworkError COMPLETE INCOMPLETE IN_RANGE English " +
    "RECOMMENDATIONS INSTRUMENT REBALANCE RECOMMEND RUNNING FAILED Escape Enter ArrowDown ArrowUp DAILY DONE SCAN LONG_TERM TREND NONE NEW_UPTREND NEW_HIGH UPTREND sv-SE").split(" "),
);
const pages = () =>
  [...readdirSync(join(ROOT, "app"), { recursive: true }).map((f) => `app/${f}`),
    "components/site-navigation.tsx", "components/language.tsx",
    "components/instrument-search.tsx", "components/claude-review.tsx",
    ...readdirSync(join(ROOT, "lib")).map((f) => `lib/${f}`)]
    // The owner preview is English only.
    .filter((f) => /\.tsx?$/.test(f) && !/test|governance|owner-|wealth-scenario/.test(f));

afterEach(() => {
  cleanup();
  setLanguage("en");
});

it("has Chinese for all text on the pages", () => {
  setLanguage("zh");
  const missing: string[] = [];
  for (const file of pages())
    for (const text of extract(file, readFileSync(join(ROOT, file), "utf8")))
      if (!SAME.has(text) && !/^(use client|1px |CompoundOS · Sprint)|path=\/|^claude auth login$/.test(text) && !/[\u4e00-\u9fff]/.test(t(text)))
        missing.push(`${file}: ${text}`);
  expect(missing).toEqual([]);
});

it("keeps every value of a sentence", () => {
  for (const [en, cn] of Object.entries(zh as Record<string, string>)) {
    const count = (en.match(/\{#?\}/g) ?? []).length;
    for (const [, n] of cn.matchAll(/\{(\d+)\}/g)) expect(Number(n), en).toBeLessThanOrEqual(count);
    if (!/\{\d/.test(cn) && cn.includes("{}")) expect(cn.match(/\{\}/g)!.length, en).toBe(count);
  }
});

it("translates sentences with values, lists and signs", () => {
  setLanguage("zh");
  expect(t("! ZZA is 53.8% of your holdings, not counting cash. The limit is 40%.")).toBe(
    "! ZZA 占持仓的 53.8%（不计现金），上限是 40%。",
  );
  expect(t("500,000 USD by 2036/12/31")).toBe("2036/12/31 前达到 500,000 USD");
  expect(t("Net worth recorded. Set a goal first.")).toBe("总资产已记录。请先设定目标。");
  expect(t("! You accept up to 1.0%")).toBe("! 你能接受的上限是 1.0%");
  expect(t("! Goal pace.")).toBe("! 目标进度。");
  expect(t("Mix outside its target range: Your investment policy has no target mix.")).toBe(
    "配置偏离目标范围：你的投资规则没有设置资产比例。",
  );
  expect(t("database: Healthy")).toBe("数据库：正常");
  expect(t("No target is set for ZZA, ZZB, so nothing is suggested for them.")).toBe(
    "ZZA, ZZB 没有设置目标比例，所以没有给出操作。",
  );
  expect(t("position ZZA:USD: missing, invalid or stale FX")).toBe("持仓 ZZA:USD：汇率缺失、无效或已过期");
  const unknown = "Recommendation unavailable: some brand new reason";
  expect(t(unknown)).toBe(unknown);
  expect(t("Something new by accident")).toBe("Something new by accident");
  setLanguage("en");
  expect(t("Net worth")).toBe("Net worth");
});

it("translates what is shown but not what is stored or typed", () => {
  setLanguage("zh");
  const view = (count: number) => (
    <main aria-label="Overview">
      {count > 1 && <b>Goal</b>}
      Version {count} published. <i>Cash</i>
      <p translate="no">Cash</p>
      <select defaultValue="Draft">
        <option>Draft</option>
      </select>
    </main>
  );
  const { container, rerender } = render(view(1));
  expect(container.textContent).toBe("第 1 版已发布。 现金Cash草稿");
  expect(screen.getByLabelText("总览")).toBeTruthy();
  expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("Draft");
  const kept = container.querySelector("i");
  rerender(view(2));
  expect(container.textContent).toContain("第 2 版已发布。");
  expect(container.querySelector("i")).toBe(kept);
});

it("translates a label inside another one", () => {
  setLanguage("zh");
  expect(t("Open: Add accounts, cash and holdings")).toBe("打开：添加账户、现金和持仓");
  expect(t("3 holdings")).toBe("3 项持仓");
});
