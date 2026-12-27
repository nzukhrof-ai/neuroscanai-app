"use client";

import Link from "next/link";

import { activeItem, navItemsFor } from "@/lib/navigation/nav";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

const itemClass =
  "flex items-center gap-2.5 whitespace-nowrap rounded-button text-sm text-nav-text transition-colors " +
  "hover:bg-nav-hover hover:text-text [&_svg]:size-4 [&_svg]:shrink-0 " +
  "aria-[current=page]:bg-nav-active aria-[current=page]:font-medium aria-[current=page]:text-nav-on-active";

/**
 * The main navigation: one line in the top bar ("bar"), or a list with icons in the panel that the
 * menu button opens on narrow screens ("panel").
 */
export function MainNav({
  layout,
  pathname,
  onNavigate,
}: {
  layout: "bar" | "panel";
  pathname: string;
  onNavigate?: () => void;
}) {
  const { user } = useSession();
  const current = activeItem(pathname);
  const bar = layout === "bar";

  return (
    <nav aria-label="Main">
      <ul className={bar ? "flex gap-0.5 rounded-nav border border-nav-border bg-nav p-1" : "grid gap-1"}>
        {navItemsFor(user).map(({ href, label, icon: Icon }) => (
          <li key={href}>
            <Link
              href={href}
              className={cn(itemClass, bar ? "h-10 px-4" : "h-11 px-3.5")}
              aria-current={current?.href === href ? "page" : undefined}
              onClick={onNavigate}
            >
              {bar ? null : <Icon aria-hidden="true" strokeWidth={1.75} />}
              {label}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
