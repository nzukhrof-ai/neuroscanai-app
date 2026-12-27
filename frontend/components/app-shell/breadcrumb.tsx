import { ChevronRight } from "lucide-react";
import Link from "next/link";

import { breadcrumbFor } from "@/lib/navigation/nav";
import { cn } from "@/lib/utils";

/**
 * Where a nested page is, as a small line above its title. A page of the menu has none: its title
 * says it already. Below 768px there is room for the current page's name only.
 */
export function Breadcrumb({ pathname }: { pathname: string }) {
  const crumbs = breadcrumbFor(pathname);
  if (crumbs.length < 2) return null;
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex items-center gap-1 text-xs">
        {crumbs.map((crumb, index) => (
          <li key={crumb.label} className={cn("min-w-0 items-center gap-1", crumb.href ? "hidden md:flex" : "flex")}>
            {index > 0 ? (
              <ChevronRight className="hidden size-3 shrink-0 text-subtle md:block" aria-hidden="true" />
            ) : null}
            {crumb.href ? (
              <Link href={crumb.href} className="truncate text-accent-text hover:underline">
                {crumb.label}
              </Link>
            ) : (
              <span aria-current="page" className="truncate text-muted">
                {crumb.label}
              </span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}
