"use client";
import { useEffect, useId, useRef, useState } from "react";

import { advice, type Match } from "../lib/advice-api";

const TYPE: Record<string, string> = { STOCK: "Stock", ETF: "Index fund / ETF", FUND: "Fund" };

/** Search as you type. Arrow keys and Enter work; a click outside closes the list. */
export default function InstrumentSearch({ label, onPick }: { label: string; onPick: (m: Match) => void }) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [text, setText] = useState(""),
    [composing, setComposing] = useState(false),
    [matches, setMatches] = useState<Match[] | null>(null),
    [active, setActive] = useState(0),
    [open, setOpen] = useState(false),
    [error, setError] = useState("");
  const query = text.trim();

  useEffect(() => {
    // Pinyin still being typed is not a search yet.
    if (!query || composing) return;
    const stop = new AbortController();
    const timer = setTimeout(() => {
      advice<{ matches: Match[] }>(`search?q=${encodeURIComponent(query)}`, { signal: stop.signal })
        .then((r) => {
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
  }, [query, composing]);

  useEffect(() => {
    const close = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, []);

  const pick = (m: Match) => {
    setText("");
    setMatches(null);
    setOpen(false);
    onPick(m);
  };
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
          setText(e.target.value);
          setOpen(true);
          if (!e.target.value.trim()) {
            setMatches(null);
            setError("");
          }
        }}
        onFocus={() => setOpen(true)}
        onCompositionStart={() => setComposing(true)}
        onCompositionEnd={() => setComposing(false)}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape") setOpen(false);
          if (e.key === "Enter") {
            e.preventDefault();
            if (list) pick(list[active]);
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
            <p role="status">{error || (matches ? "No stock or fund found" : "Searching…")}</p>
          )}
        </div>
      )}
    </div>
  );
}
