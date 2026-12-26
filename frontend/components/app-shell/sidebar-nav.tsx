"use client";

import Link from "next/link";

import { activeItem, navItemsFor, type NavItem } from "@/lib/navigation/nav";
import { useSession } from "@/lib/session/session-provider";

const itemClass =
  "flex h-9 items-center gap-2.5 rounded-md px-2.5 text-sm text-sidebar-text transition-colors " +
  "hover:bg-sidebar-hover hover:text-sidebar-on-active [&_svg]:size-4 [&_svg]:shrink-0 " +
  "aria-[current=page]:bg-sidebar-active aria-[current=page]:font-medium aria-[current=page]:text-sidebar-on-active";

/** Product name and the main navigation. Used in the sidebar and in the narrow-screen drawer. */
export function SidebarNav({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  const { user } = useSession();
  const items = navItemsFor(user);
  const current = activeItem(pathname);
  const group = (place: NavItem["place"]) => items.filter((item) => item.place === place);

  const renderItem = (item: NavItem) => {
    const Icon = item.icon;
    return (
      <li key={item.href}>
        <Link
          href={item.href}
          className={itemClass}
          aria-current={current?.href === item.href ? "page" : undefined}
          onClick={onNavigate}
        >
          <Icon aria-hidden="true" strokeWidth={1.75} />
          {item.label}
        </Link>
      </li>
    );
  };
  const line = "border-t border-sidebar-border";

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center px-5">
        <Link
          href="/"
          className="text-base font-semibold tracking-tight text-sidebar-on-active"
          onClick={onNavigate}
        >
          NeuroScanAI
        </Link>
      </div>
      <nav aria-label="Main" className="flex flex-1 flex-col overflow-y-auto p-2.5">
        <ul className="grid gap-0.5">{group(undefined).map(renderItem)}</ul>
        {group("apart").length > 0 ? (
          <ul className={`mt-2 grid gap-0.5 pt-2 ${line}`}>{group("apart").map(renderItem)}</ul>
        ) : null}
        {group("bottom").length > 0 ? (
          <ul className={`mt-auto grid gap-0.5 pt-2 ${line}`}>{group("bottom").map(renderItem)}</ul>
        ) : null}
      </nav>
    </div>
  );
}
