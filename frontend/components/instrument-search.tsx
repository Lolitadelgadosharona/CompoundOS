"use client";
import { useEffect, useId, useRef, useState } from "react";

import { advice, type Match } from "../lib/advice-api";

const TYPE: Record<string, string> = { STOCK: "Stock", ETF: "Index fund / ETF", FUND: "Fund" };

/** Search as you type. Arrow keys and Enter work; a click outside closes the list. */
export default function InstrumentSearch({ label, onPick }: { label: string; onPick: (m: Match) => void }) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [text, setText] = useState(""),
    [matches, setMatches] = useState<Match[] | null>(null),
    [active, setActive] = useState(0),
    [open, setOpen] = useState(false),
    [error, setError] = useState("");
  // Enter was pressed before the answer came: open the first match when it does.
  const eager = useRef(false);
  const query = text.trim();

  const pick = (m: Match) => {
    eager.current = false;
    setText("");
    setMatches(null);
    setOpen(false);
    onPick(m);
  };

  useEffect(() => {
    if (!query) return;
    const stop = new AbortController();
    const timer = setTimeout(() => {
      advice<{ matches: Match[] }>(`search?q=${encodeURIComponent(query)}`, { signal: stop.signal })
        .then((r) => {
          if (eager.current && r.matches.length) return pick(r.matches[0]);
          eager.current = false;
          setMatches(r.matches);
          setActive(0);
          setError("");
        })
        .catch((e) => {
          if (stop.signal.aborted) return;
          setMatches(null);
          setError(e instanceof Error ? e.message : "Request failed");
        });
    }, 250);
    return () => {
      clearTimeout(timer);
      stop.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new onPick must not search again
  }, [query]);

  useEffect(() => {
    const close = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, []);

  const shown = open && !!query;
  const list = shown && matches?.length ? matches : null;
  return (
    <div className="search" ref={box}>
      <input
        type="search"
        role="combobox"
        aria-label={label}
        placeholder={label}
        aria-expanded={shown}
        aria-controls={id}
        aria-autocomplete="list"
        aria-activedescendant={list ? `${id}-${active}` : undefined}
        autoComplete="off"
        maxLength={60}
        value={text}
        onChange={(e) => {
          eager.current = false;
          // The old list belongs to the old text, and Enter must never open it.
          setMatches(null);
          setError("");
          setText(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          // Enter that only finishes a word in a Chinese input method. Safari marks it with 229.
          if (e.nativeEvent.isComposing || e.keyCode === 229) return;
          if (e.key === "Escape") setOpen(false);
          if (e.key === "Enter") {
            e.preventDefault();
            if (list) pick(list[active]);
            else if (!matches) eager.current = true;
          }
          if (list && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
            e.preventDefault();
            setActive((active + (e.key === "ArrowDown" ? 1 : list.length - 1)) % list.length);
          }
        }}
      />
      {shown && (
        <div className="search-list">
          {list ? (
            <ul id={id} role="listbox" aria-label="Matches">
              {list.map((m, i) => (
                <li
                  key={m.symbol}
                  id={`${id}-${i}`}
                  role="option"
                  aria-selected={i === active}
                  onPointerEnter={() => setActive(i)}
                  onClick={() => pick(m)}
                >
                  <strong translate="no">{m.symbol}</strong> <span translate="no">{m.name}</span>
                  <small>
                    <span>{TYPE[m.type]}</span> · <span>{m.exchange}</span>
                  </small>
                </li>
              ))}
            </ul>
          ) : (
            <p role="status">{error || (matches ? "Nothing found. Try the symbol, the English name or the Chinese name." : "Searching…")}</p>
          )}
        </div>
      )}
    </div>
  );
}
