"use client";

import Link from "next/link";

import { activeItem, navItemsFor } from "@/lib/navigation/nav";
import { useSession } from "@/lib/session/session-provider";

const itemClass =
  "flex h-8 items-center gap-2 rounded-md px-2 text-sm text-muted transition-colors " +
  "hover:bg-surface-hover hover:text-text [&_svg]:size-4 [&_svg]:shrink-0 " +
  "aria-[current=page]:bg-surface-muted aria-[current=page]:font-medium aria-[current=page]:text-text";

/** Product name and the main navigation. Used in the sidebar and in the narrow-screen drawer. */
export function SidebarNav({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  const { user } = useSession();
  const items = navItemsFor(user);
  const current = activeItem(pathname);
  const main = items.filter((item) => !item.adminOnly);
  const admin = items.filter((item) => item.adminOnly);

  const renderItem = (item: (typeof items)[number]) => {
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

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-12 shrink-0 items-center border-b border-border px-4">
        <Link href="/" className="text-sm font-semibold tracking-tight text-text" onClick={onNavigate}>
          NeuroScanAI
        </Link>
      </div>
      <nav aria-label="Main" className="flex-1 overflow-y-auto p-2">
        <ul className="grid gap-0.5">{main.map(renderItem)}</ul>
        {admin.length > 0 ? (
          <ul className="mt-2 grid gap-0.5 border-t border-border pt-2">{admin.map(renderItem)}</ul>
        ) : null}
      </nav>
    </div>
  );
}
