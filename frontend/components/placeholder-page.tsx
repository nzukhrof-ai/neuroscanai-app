import Link from "next/link";

import { PageHeader } from "@/components/app-shell/page-header";
import { Button } from "@/components/ui/button";

/** A page this account cannot use: one line of text and one action button (DESIGN.md). */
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
      <PageHeader title={title} />
      <p className="mt-2 text-sm text-muted">{text}</p>
      <Button asChild variant="secondary" className="mt-4">
        <Link href={action.href}>{action.label}</Link>
      </Button>
    </div>
  );
}
