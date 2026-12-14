"use client";

import { PlaceholderPage } from "@/components/placeholder-page";
import { canOpenAdmin } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

// The sidebar hides Admin from other roles; someone who types the address gets this line instead.
// The admin API (M7) refuses them on the server either way.
export function AdminContent() {
  const { user } = useSession();
  if (!canOpenAdmin(user)) {
    return <PlaceholderPage title="Admin" text="This page is for administrators." />;
  }
  return (
    <PlaceholderPage
      title="Admin"
      text="User management and the audit log check arrive in milestone M7."
    />
  );
}
