import { AppShell } from "@/components/app-shell/app-shell";
import { RequireSession } from "@/lib/session/guards";
import { IdleWatch } from "@/lib/session/idle-watch";

// Every page in this group is for signed-in users and sits inside the app frame.
// Sign-in, sign-up and the email-link pages (commit 4) live outside it.
export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <RequireSession>
      <AppShell>{children}</AppShell>
      <IdleWatch />
    </RequireSession>
  );
}
