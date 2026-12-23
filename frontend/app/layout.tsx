import type { Metadata } from "next";
import { cookies } from "next/headers";
import type { ReactNode } from "react";

import "./globals.css";
import OwnerNavigation from "../components/owner/navigation";
import SiteNavigation from "../components/site-navigation";
import { LanguageProvider } from "../components/language";
import { LANGUAGE_COOKIE, toLanguage } from "../lib/i18n";
import PreviewNotice from "../components/owner/preview-notice";

export const metadata: Metadata = {
  title: "CompoundOS",
  description: "Your net worth, goal and holdings in one place",
};

export default async function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  const preview = process.env.COMPOUNDOS_PREVIEW_MODE === "true";
  // The preview build has its own English pages.
  const language = preview
    ? "en"
    : toLanguage((await cookies()).get(LANGUAGE_COOKIE)?.value);
  return (
    <html lang={language === "zh" ? "zh-CN" : "en"}>
      <body>
        <LanguageProvider value={language}>
          {preview && <PreviewNotice />}
          {preview ? <OwnerNavigation /> : <SiteNavigation />}
          {children}
        </LanguageProvider>
      </body>
    </html>
  );
}
