import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./globals.css";
import OwnerNavigation from "../components/owner/navigation";
import SiteNavigation from "../components/site-navigation";
import PreviewNotice from "../components/owner/preview-notice";

export const metadata: Metadata = {
  title: "CompoundOS",
  description: "Your net worth, goal and holdings in one place",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body>
        {process.env.COMPOUNDOS_PREVIEW_MODE === "true" && <PreviewNotice />}
        {process.env.COMPOUNDOS_PREVIEW_MODE === "true" ? <OwnerNavigation /> : <SiteNavigation />}
        {children}</body>
    </html>
  );
}
