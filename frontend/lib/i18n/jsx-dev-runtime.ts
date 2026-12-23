import type { ElementType, Key } from "react";
import { jsxDEV as reactJsxDEV, type JSXSource } from "react/jsx-dev-runtime";

import { translateProps } from "./jsx-runtime";

export { Fragment } from "react/jsx-dev-runtime";
export type { JSX } from "react";

export const jsxDEV = (
  type: ElementType,
  props: Record<string, unknown>,
  key: Key | undefined,
  isStatic: boolean,
  source?: JSXSource,
  self?: unknown,
) => reactJsxDEV(type, translateProps(type, props), key, isStatic, source, self);
