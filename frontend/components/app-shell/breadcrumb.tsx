import { ChevronRight } from "lucide-react";
import Link from "next/link";

import { breadcrumbFor } from "@/lib/navigation/nav";

export function Breadcrumb({ pathname }: { pathname: string }) {
  const crumbs = breadcrumbFor(pathname);
  if (crumbs.length === 0) return null;
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex items-center gap-1.5 text-13">
        {crumbs.map((crumb, index) => (
          <li key={crumb.label} className="flex min-w-0 items-center gap-1.5">
            {index > 0 ? (
              <ChevronRight className="size-3.5 shrink-0 text-subtle" aria-hidden="true" />
            ) : null}
            {crumb.href ? (
              <Link href={crumb.href} className="truncate text-muted hover:text-text">
                {crumb.label}
              </Link>
            ) : (
              <span aria-current="page" className="truncate font-medium text-text">
                {crumb.label}
              </span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}
