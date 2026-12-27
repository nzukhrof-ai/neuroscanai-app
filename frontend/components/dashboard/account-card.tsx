import { Lock, Mail, Shield, User as UserIcon, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useId, type ReactNode } from "react";

import type { User } from "@/lib/api/auth";
import { roleLabel } from "@/lib/session/access";
import { cn } from "@/lib/utils";

function Box({ icon: Icon, colour, term, children }: { icon: LucideIcon; colour: string; term: string; children: ReactNode }) {
  return (
    <li className="flex min-w-0 items-center gap-2.5 rounded-2xl bg-surface-muted px-2.5 py-3.5 text-13 min-[87.5rem]:flex-col min-[87.5rem]:items-start">
      <span aria-hidden="true" className={cn("flex size-8 shrink-0 items-center justify-center rounded-lg text-on-badge", colour)}>
        <Icon className="size-4" />
      </span>
      <div className="min-w-0">
        <p className="text-muted">{term}</p>
        <p className="mt-0.5 font-medium wrap-anywhere text-text">{children}</p>
      </div>
    </li>
  );
}

export function AccountCard({ user }: { user: User }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-3.5 rounded-lg border border-border bg-surface px-5.5 py-5">
      <h2 id={id} className="text-title font-semibold text-text">
        Account
      </h2>
      <ul className="grid flex-1 gap-3 sm:grid-cols-2 min-[87.5rem]:grid-cols-4">
        <Box icon={Mail} colour="bg-badge-blue" term="Email">
          {user.email}
        </Box>
        <Box icon={UserIcon} colour="bg-badge-green" term="Role">
          {roleLabel(user.role)}
        </Box>
        {/* has_password says nothing about a linked Google account, so only the password is named. */}
        <Box icon={Lock} colour="bg-badge-purple" term="Password">
          {user.has_password ? "Set" : "None, signs in with Google"}
        </Box>
        <Box icon={Shield} colour="bg-badge-brown" term="Two-factor authentication">
          {user.two_factor_enabled ? (
            "On"
          ) : (
            <span className="inline-flex items-center gap-2">
              Off
              <Link href="/settings/security" className="text-accent-text hover:underline">
                Turn on
              </Link>
            </span>
          )}
        </Box>
      </ul>
    </section>
  );
}
