/** Only a plain path on this site, so a link cannot send the Owner elsewhere. */
export function safeNext(value: unknown): string {
  return typeof value === "string" && /^\/[a-z][a-z0-9/-]*$/i.test(value)
    ? value
    : "/";
}
