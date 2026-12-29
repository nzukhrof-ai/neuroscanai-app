"use client";

import { X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { authApi } from "@/lib/api/auth";
import { useSession } from "@/lib/session/session-provider";

/**
 * "Turn on two-factor (recommended)" (D250): a suggestion, never a step. The API says who sees it; closing
 * it is stored with the account, so it stays closed in every browser.
 */
export function TwoFactorTip() {
  const { user, client, reload } = useSession();
  const [closed, setClosed] = useState(false);
  if (!user?.suggest_two_factor || closed) return null;

  function close() {
    setClosed(true);
    // If it cannot be saved now, the banner is there again at the next visit.
    authApi(client).dismissTwoFactorTip().then(reload, () => undefined);
  }

  return (
    <section
      aria-label="Two-factor authentication suggestion"
      className="flex items-center gap-3 rounded-lg border border-border bg-surface px-5.5 py-3 text-sm min-[75rem]:col-span-2"
    >
      <p className="min-w-0 flex-1 text-muted">
        <Link href="/settings/security" className="font-medium text-accent-text hover:underline">
          Turn on two-factor (recommended)
        </Link>{" "}
        A code from your phone protects your account if your password is stolen.
      </p>
      <button
        type="button"
        aria-label="Do not show this again"
        title="Do not show this again"
        onClick={close}
        className="shrink-0 rounded-sm p-1 text-muted hover:bg-surface-hover hover:text-text"
      >
        <X className="size-4" aria-hidden="true" />
      </button>
    </section>
  );
}
