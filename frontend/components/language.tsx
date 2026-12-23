"use client";
import { useRouter } from "next/navigation";
import type { ReactNode } from "react";

import { language, LANGUAGE_COOKIE, setLanguage, type Language } from "../lib/i18n";

/** Sets the language before the page below it renders. */
export function LanguageProvider({
  value,
  children,
}: Readonly<{ value: Language; children: ReactNode }>) {
  setLanguage(value);
  return children;
}

export function LanguageSwitch() {
  const router = useRouter();
  const next: Language = language() === "zh" ? "en" : "zh";
  return (
    <button
      type="button"
      className="language-switch"
      translate="no"
      lang={next === "zh" ? "zh-CN" : "en"}
      onClick={() => {
        document.cookie = `${LANGUAGE_COOKIE}=${next}; path=/; max-age=31536000; samesite=lax`;
        // Renders again in the new language and keeps what is typed into forms.
        router.refresh();
      }}
    >
      {next === "zh" ? "中文" : "English"}
    </button>
  );
}
