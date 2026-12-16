import { ChevronRight } from "lucide-react";
import Link from "next/link";

import { breadcrumbFor } from "@/lib/navigation/nav";
import { cn } from "@/lib/utils";

/**
 * Where the page is. Below 768px there is room for the current page's name only, so the pages above
 * it are left out there, and a long email address gives way instead.
 */
export function Breadcrumb({ pathname }: { pathname: string }) {
  const crumbs = breadcrumbFor(pathname);
  if (crumbs.length === 0) return null;
  return (
    <nav aria-label="Breadcrumb" className="shrink-0 md:min-w-0 md:shrink">
      <ol className="flex items-center gap-1.5 text-13">
        {crumbs.map((crumb, index) => (
          <li
            key={crumb.label}
            className={cn("min-w-0 items-center gap-1.5", crumb.href ? "hidden md:flex" : "flex")}
          >
            {index > 0 ? (
              <ChevronRight className="hidden size-3.5 shrink-0 text-subtle md:block" aria-hidden="true" />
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
