import Link from "next/link";

import { Button } from "@/components/ui/button";

/**
 * A page that a later milestone builds. DESIGN.md's empty-state rule: one line of text and one
 * action button, no illustration.
 */
export function PlaceholderPage({
  title,
  text,
  action = { label: "Go to dashboard", href: "/" },
}: {
  title: string;
  text: string;
  action?: { label: string; href: string };
}) {
  return (
    <div className="max-w-160">
      <h1 className="text-xl font-semibold text-text">{title}</h1>
      <p className="mt-2 text-sm text-muted">{text}</p>
      <Button asChild variant="secondary" className="mt-4">
        <Link href={action.href}>{action.label}</Link>
      </Button>
    </div>
  );
}
