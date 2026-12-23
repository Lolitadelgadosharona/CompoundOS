// The interface is written in English. zh.json holds the Chinese text for each piece,
// and jsx-runtime.ts swaps it in as pages render. zh.test.ts fails when text is missing.
import zh from "./zh.json";

export type Language = "en" | "zh";
export const LANGUAGE_COOKIE = "compoundos_language";
export const toLanguage = (value: string | undefined): Language =>
  value === "en" ? "en" : "zh";

// One owner uses this app, so one current language is enough, also on the server.
let current: Language =
  typeof document !== "undefined" && document.documentElement.lang.startsWith("zh") ? "zh" : "en";
export function setLanguage(language: Language) {
  current = language;
}
export const language = () => current;
export const locale = () => (current === "zh" ? "zh-CN" : "en-US");

const exact = new Map(Object.entries(zh as Record<string, string>).filter(([k]) => !/\{#?\}/.test(k)));
// "{}" stands for anything and "{#}" for a number. The longest fixed text is tried first.
const patterns = Object.entries(zh as Record<string, string>)
  .filter(([k]) => /\{#?\}/.test(k))
  .sort(([a], [b]) => b.replace(/\{#?\}/g, "").length - a.replace(/\{#?\}/g, "").length)
  .map(([k, v]) => ({
    test: new RegExp(
      `^${k
        .split(/(\{#?\})/)
        .map((p) =>
          p === "{}"
            ? "([^]*?)"
            : p === "{#}"
              ? "([\\d.,+−%-]+|\\{\\}|—)"
              : p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
        )
        .join("")}$`,
    ),
    to: v,
  }));

function find(text: string): string | null {
  const hit = exact.get(text) ?? parts(text, /(?<=[^\s.!?][.!?]) (?=[A-Z!])/, "");
  if (hit !== null) return hit;
  for (const { test, to } of patterns) {
    const match = test.exec(text);
    if (!match) continue;
    const values = match.slice(1).map(translateZh);
    // English words left inside would give half a translation.
    if (values.some((v) => /[a-z]{2,} [a-z]{2,} [a-z]{2,}/.test(v))) continue;
    let next = 0;
    return to.replace(/\{(\d*)\}/g, (_, n: string) => values[n ? Number(n) - 1 : next++] ?? "");
  }
  return null;
}

/** Every part must be known; a half-translated list or sentence is worse than English. */
function parts(text: string, split: RegExp, join: string): string | null {
  const pieces = text.split(split);
  if (pieces.length < 2) return null;
  const done = pieces.map((p) => (/[A-Za-z]/.test(p) ? find(p) : p));
  return done.every((p) => p !== null) ? done.join(join) : null;
}

const END: Record<string, string> = { ".": "。", ":": "：" };
const around = (sign: string, text: string | null, end: string) =>
  text === null ? null : sign + text + end;

const known = new Map<string, string>();
function translateZh(text: string): string {
  if (!/[A-Za-z]/.test(text)) return text;
  const cached = known.get(text);
  if (cached !== undefined) return cached;
  const [, before, body, after] = /^(\s*)([^]*?)(\s*)$/.exec(text)!;
  // Signs such as "! " and brackets stay around the words.
  const [, sign, rest, end] = /^([^A-Za-z{“"]*)([^]*?)([.:)]*)$/.exec(body)!;
  const inner =
    find(body) ??
    parts(body, /; /, "；") ??
    parts(body, /, /, "、") ??
    around(sign, find(rest + end), "") ??
    around(sign, find(rest) ?? parts(rest, /(?<=^[^:.]+): /, "："), END[end] ?? end) ??
    // "Name: a sentence."
    around(sign, parts(rest + end, /(?<=^[^:.]+): /, "："), "") ??
    body;
  const out = before + inner + after;
  if (known.size > 5000) known.clear();
  known.set(text, out);
  return out;
}

export const t = (text: string) => (current === "zh" ? translateZh(text) : text);
