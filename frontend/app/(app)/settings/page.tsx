import { ChevronRight } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { PageHeader } from "@/components/app-shell/page-header";

export const metadata: Metadata = { title: "Settings" };

const SECTIONS = [
  {
    href: "/settings/profile",
    label: "Profile",
    text: "Your full name.",
  },
  {
    href: "/settings/security",
    label: "Security",
    text: "Two-factor authentication, recovery codes, signing out of all devices.",
  },
  {
    href: "/settings/data",
    label: "Your data",
    text: "Download a copy of your data, or delete your account.",
  },
] as const;

/** The list of settings pages. */
export default function SettingsPage() {
  return (
    <div className="grid max-w-3xl gap-6">
      <PageHeader title="Settings" />
      <ul className="rounded-lg border border-border bg-surface">
        {SECTIONS.map((section) => (
          <li key={section.href} className="border-b border-border last:border-b-0">
            <Link
              href={section.href}
              className="flex items-center justify-between gap-4 px-4 py-3 hover:bg-surface-hover"
            >
              <span className="grid gap-0.5">
                <span className="text-sm font-medium text-text">{section.label}</span>
                <span className="text-13 text-muted">{section.text}</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-muted" aria-hidden="true" />
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
