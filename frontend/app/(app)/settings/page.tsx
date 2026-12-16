import { ChevronRight } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Settings" };

const SECTIONS = [
  {
    href: "/settings/security",
    label: "Security",
    text: "Two-factor authentication, recovery codes, signing out of all devices.",
  },
  {
    href: "/settings/data",
    label: "Your data",
    text: "Download a copy of your account, scans, results and reports.",
  },
] as const;

/** The list of settings pages. Deleting the account joins "Your data" later (M7). */
export default function SettingsPage() {
  return (
    <div className="grid max-w-3xl gap-6">
      <h1 className="text-xl font-semibold text-text">Settings</h1>
      <ul className="rounded-md border border-border bg-surface">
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
