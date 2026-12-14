import type { Metadata } from "next";
import { cookies } from "next/headers";

import "@fontsource-variable/inter/wght.css";
import "./globals.css";

import { StyleNonce } from "@/lib/security/style-nonce";
import { SessionProvider } from "@/lib/session/session-provider";
import { parseTheme, THEME_COOKIE, themeAttribute } from "@/lib/theme";

export const metadata: Metadata = {
  title: { default: "NeuroScanAI", template: "%s - NeuroScanAI" },
  description: "Brain MRI analysis for clinical decision support.",
  robots: { index: false, follow: false },
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Reading the request also makes every page render per request, which the CSP nonce needs (D76).
  const theme = parseTheme((await cookies()).get(THEME_COOKIE)?.value);
  return (
    <html lang="en" data-theme={themeAttribute(theme)}>
      <body className="min-h-dvh bg-page text-text">
        <StyleNonce />
        <SessionProvider>{children}</SessionProvider>
      </body>
    </html>
  );
}
