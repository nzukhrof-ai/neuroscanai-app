import { cookies } from "next/headers";

import { AppShell } from "@/components/app-shell/app-shell";
import { RequireSession } from "@/lib/session/guards";
import { parseTheme, THEME_COOKIE } from "@/lib/theme";

// Every page in this group is for signed-in users and sits inside the app frame.
// Sign-in, sign-up and the email-link pages (commit 4) live outside it.
export default async function AppLayout({ children }: LayoutProps<"/">) {
  const theme = parseTheme((await cookies()).get(THEME_COOKIE)?.value);
  return (
    <RequireSession>
      <AppShell initialTheme={theme}>{children}</AppShell>
    </RequireSession>
  );
}
