"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";

import InstrumentSearch from "./instrument-search";
import { LanguageSwitch } from "./language";

const MAIN = [
  ["Overview", "/"],
  ["Goal", "/goals"],
  ["Holdings", "/investment"],
  ["Ideas", "/ideas"],
  ["Policy", "/policy"],
];
const MORE = [
  ["Household profile", "/household"],
  ["Daily schedules", "/automation"],
  ["Decision journal", "/decisions"],
  ["Risk checks", "/guardian"],
  ["AI committee", "/committee"],
  ["Manual portfolio records", "/portfolio"],
  ["Notification history", "/notifications"],
  ["System health", "/health"],
];

export default function SiteNavigation() {
  const path = usePathname() ?? "/";
  const router = useRouter();
  if (path === "/sign-in") return null;
  const here = (href: string) =>
    path === href || (href !== "/" && path.startsWith(`${href}/`));
  const link = ([label, href]: string[]) => (
    <Link key={href} href={href} aria-current={here(href) ? "page" : undefined}>
      {label}
    </Link>
  );
  return (
    <header className="site-header">
      <nav aria-label="Main">
        <Link href="/" className="site-brand">
          CompoundOS
        </Link>
        <div className="site-links">{MAIN.map(link)}</div>
        <InstrumentSearch
          label="Search stocks and funds"
          onPick={(m) =>
            router.push(`/stock?symbol=${encodeURIComponent(m.symbol)}`)
          }
        />
        {/* A new page closes the menu. */}
        <details key={path} className="site-more">
          <summary aria-current={MORE.some(([, h]) => here(h)) || undefined}>
            More
          </summary>
          <div>{MORE.map(link)}</div>
        </details>
        <LanguageSwitch />
      </nav>
    </header>
  );
}
