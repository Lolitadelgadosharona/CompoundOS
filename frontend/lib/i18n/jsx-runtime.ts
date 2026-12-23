// React's own JSX functions, with text translated on the way through (see index.ts).
// tsconfig.json points "jsxImportSource" here. Text inside an element marked
// translate="no", such as what the owner typed, is left alone.
import { Fragment, jsx as reactJsx, jsxs as reactJsxs } from "react/jsx-runtime";
import type { ElementType, Key } from "react";

import { language, t } from "./index";

export { Fragment };
export type { JSX } from "react";

const HOST_TEXT = ["title", "placeholder", "alt", "label"];
type Props = Record<string, unknown>;

const isText = (child: unknown) => typeof child === "string" || typeof child === "number";

/** Neighbouring text is one sentence. It moves into the first place, so elements keep theirs. */
function translateChildren(children: unknown): unknown {
  if (typeof children === "string") return t(children);
  if (!Array.isArray(children)) return children;
  const out = [...children];
  for (let i = 0; i < out.length; i++) {
    if (!isText(out[i])) continue;
    let end = i + 1;
    while (end < out.length && isText(out[end])) end++;
    const text = out.slice(i, end).join("");
    const translated = t(text);
    if (translated !== text) {
      out[i] = translated;
      out.fill("", i + 1, end);
    }
    i = end;
  }
  return out;
}

export function translateProps(type: ElementType, props: Props): Props {
  if (language() === "en" || props.translate === "no") return props;
  const out: Props = { ...props };
  if (typeof out["aria-label"] === "string") out["aria-label"] = t(out["aria-label"]);
  if (typeof type === "string") {
    for (const name of HOST_TEXT) if (typeof out[name] === "string") out[name] = t(out[name]);
    // An option without a value sends its text, which must stay the same in every language.
    if (type === "option" && out.value === undefined) out.value = out.children;
  }
  if (type !== "textarea" && type !== "style" && type !== "script") out.children = translateChildren(out.children);
  return out;
}

export const jsx = (type: ElementType, props: Props, key?: Key) =>
  reactJsx(type, translateProps(type, props), key);
export const jsxs = (type: ElementType, props: Props, key?: Key) =>
  reactJsxs(type, translateProps(type, props), key);
