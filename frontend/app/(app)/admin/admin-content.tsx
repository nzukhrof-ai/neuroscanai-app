"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { PageHeader } from "@/components/app-shell/page-header";
import { PlaceholderPage } from "@/components/placeholder-page";
import { canOpenAdmin } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

const PAGES = [
  { href: "/admin", label: "Accounts" },
  { href: "/admin/audit", label: "Audit log" },
] as const;

/**
 * The frame of the admin pages. The menu hides Admin from other roles; someone who types the
 * address gets one line instead. The API refuses them either way.
 */
export function AdminContent({ title, children }: { title: string; children: ReactNode }) {
  const { user } = useSession();
  const pathname = usePathname();
  if (!canOpenAdmin(user)) {
    return <PlaceholderPage title="Admin" text="This page is for administrators." />;
  }
  if (!user?.two_factor_enabled) {
    return (
      <PlaceholderPage
        title="Admin"
        text="Turn on two-factor authentication to use the admin pages."
        action={{ label: "Open Settings", href: "/settings/security" }}
      />
    );
  }
  return (
    <div className="grid grid-cols-1 gap-4">
      <PageHeader title={title} />
      <nav aria-label="Admin pages" className="flex gap-6 border-b border-border text-sm">
        {PAGES.map((page) => {
          const here = pathname === page.href;
          return (
            <Link
              key={page.href}
              href={page.href}
              aria-current={here ? "page" : undefined}
              className={cn(
                "-mb-px border-b-2 pb-2",
                here ? "border-accent font-medium text-text" : "border-transparent text-muted hover:text-text",
              )}
            >
              {page.label}
            </Link>
          );
        })}
      </nav>
      {children}
    </div>
  );
}
